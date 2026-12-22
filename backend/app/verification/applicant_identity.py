"""Applicant identity verification (deterministic, no LLM, no external service).

Compares the identity the applicant registered (customer record and application) with what is
printed on the submitted identity documents, medical examination reports and laboratory reports.
Insurer medical packs bundle all of these in one PDF, so identity fields are read **per page** with
the existing field extractor and each page is attributed to its source by its classified type.

Matching reuses the claims identity verifier (``app.verification.identity``): names tolerate
initials, re-ordering and spelling variants; dates of birth detect day/month swaps; identity
numbers are checked offline for format and compared by fingerprint only.

Outcomes (``ApplicantIdentityOutcome``):
* MATCH                   every compared attribute agrees;
* PARTIAL_MATCH           agrees with acceptable variations, or some reads were low-confidence;
* MISMATCH                a confident, genuine discrepancy (for human review, never a rejection);
* MANUAL_REVIEW_REQUIRED  ambiguous evidence: day/month swap, printed age or address differences,
                          malformed identity number, documents disagreeing without a registered value;
* UNABLE_TO_VERIFY        required identity evidence is missing or unreadable.

A read below the OCR confidence floor is never a mismatch. Values are kept as extracted (with the
raw snippet); identity numbers appear masked only. Nothing is verified with an issuing authority.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import date
from typing import Any

from app.document_processing.field_extraction import extract_fields
from app.models.enums import ApplicantIdentityOutcome as O
from app.models.enums import DocumentType, MatchLevel
from app.verification.id_numbers import VALIDATORS, fingerprint
from app.verification.identity import GOV_ID_TYPES, match_dob, match_names

VERSION = "applicant-identity/1"

REGISTRATION, APPLICATION = "registration", "application"
IDENTITY_DOCUMENT, MEDICAL_REPORT, LAB_REPORT = "identity_document", "medical_report", "lab_report"
DOCUMENT_SOURCES = (IDENTITY_DOCUMENT, MEDICAL_REPORT, LAB_REPORT)
SOURCE_LABEL = {REGISTRATION: "Applicant registration", APPLICATION: "Insurance application",
                IDENTITY_DOCUMENT: "Identity document", MEDICAL_REPORT: "Medical report", LAB_REPORT: "Laboratory report"}
_MEDICAL_TYPES = {DocumentType.MEDICAL_EXAMINATION_REPORT.value, DocumentType.ECG_REPORT.value,
                  DocumentType.MEDICAL_REPORT.value, DocumentType.DISCHARGE_SUMMARY.value}

# Person-name labels in order of preference on one page (the person examined / insured first).
_NAME_FIELDS = ("insured_name", "patient_name", "full_name")
_NUMBER_FIELDS = ("aadhaar_number", "pan_number", "driving_license_number", "passport_number", "voter_id_number")
FIELDS = ("name", "date_of_birth", "gender", "age", "address", "id_number")
FIELD_LABEL = {"name": "Name", "date_of_birth": "Date of birth", "gender": "Gender", "age": "Age",
               "address": "Address", "id_number": "Identity number"}

_MATCH_LEVEL = {MatchLevel.EXACT: O.MATCH, MatchLevel.REORDERED: O.MATCH, MatchLevel.INITIALS: O.PARTIAL_MATCH,
                MatchLevel.SPELLING_VARIANT: O.PARTIAL_MATCH, MatchLevel.PARTIAL: O.PARTIAL_MATCH,
                MatchLevel.MISMATCH: O.MISMATCH, MatchLevel.UNVERIFIED: O.UNABLE_TO_VERIFY}


def source_of(page_type: str | None) -> str | None:
    if page_type in GOV_ID_TYPES:
        return IDENTITY_DOCUMENT
    if page_type == DocumentType.LAB_REPORT.value:
        return LAB_REPORT
    if page_type in _MEDICAL_TYPES:
        return MEDICAL_REPORT
    return None


# ============================================================================ evidence
_NAME_LABEL_SEPARATOR = re.compile(r"name\s*(?:of\s+[a-z ]+?)?\s*[:\-–]|assured\s*[:\-–]|patient\s*[:\-–]", re.IGNORECASE)


def plausible_name(f: dict[str, Any]) -> bool:
    """A labelled person name ("Patient Name : X Y"), not a sentence that happens to contain the label."""
    value, raw = str(f.get("value") or ""), str(f.get("raw") or "")
    words = value.split()
    return (bool(_NAME_LABEL_SEPARATOR.search(raw)) and 1 <= len(words) <= 6
            and not re.search(r"[\d/@]", value))


@dataclass
class PageEvidence:
    document_id: str
    filename: str
    page: int
    source: str
    page_type: str | None
    confidence: float
    fields: dict[str, dict[str, Any]]


@dataclass
class Evidence:
    pages: list[PageEvidence] = field(default_factory=list)
    unreadable: list[dict[str, Any]] = field(default_factory=list)  # {document_id, filename, page, source}


def collect_evidence(documents: list[dict[str, Any]]) -> Evidence:
    """documents: processed documents as dicts with id, filename, document_type, detected_type,
    page_texts, page_meta, ocr_confidence. Pages are attributed by their classified type, falling
    back to the document's detected / declared type."""
    ev = Evidence()
    for d in documents:
        meta = {m.get("page"): m for m in (d.get("page_meta") or [])}
        pages = d.get("page_texts") or []
        doc_type = d.get("detected_type") or d.get("document_type")
        for pno, text in enumerate(pages, start=1):
            m = meta.get(pno, {})
            ptype = m.get("detected_type") or doc_type
            if not (text or "").strip():
                # an unreadable page counts as identity evidence only when the document was declared or
                # classified as an identity document; otherwise its type is unknown
                src = source_of(d.get("detected_type") or d.get("document_type"))
                if src:
                    ev.unreadable.append({"document_id": d["id"], "filename": d["filename"], "page": pno, "source": src})
                continue
            src = source_of(ptype)
            if src is None:
                continue
            conf = float(m.get("confidence", d.get("ocr_confidence") or 0.0) or 0.0)
            fields = extract_fields(text, conf, pages=[text])
            for name_field in _NAME_FIELDS:
                if name_field in fields and not plausible_name(fields[name_field]):
                    del fields[name_field]  # e.g. "... the patient name is ..." in printed terms and conditions
            for f in fields.values():
                f["page"] = pno
            ev.pages.append(PageEvidence(d["id"], d["filename"], pno, src, ptype, conf, fields))
    return ev


# ============================================================================ helpers
def age_on(dob: date, on: date) -> int:
    return on.year - dob.year - ((on.month, on.day) < (dob.month, dob.day))


def _addr_tokens(s: str | None) -> set[str]:
    return {t for t in re.split(r"[^a-z0-9]+", (s or "").lower()) if len(t) > 1}


def _row(p: PageEvidence | None, label: str, value: Any, result: O | None, reason: str, *, raw: str | None = None,
         confidence: float | None = None, against: Any = None, source: str | None = None, **extra) -> dict[str, Any]:
    return {"source": source or (p.source if p else REGISTRATION), "document_id": p.document_id if p else None,
            "filename": p.filename if p else None, "page": p.page if p else None, "label": label, "value": value,
            "raw": raw, "confidence": confidence, "against": against,
            "result": result.value if result else None, "reason": reason, **extra}


def combine(results: list[str | None]) -> O:
    """Field-level result from the scored rows of one attribute."""
    rs = [O(r) for r in results if r]
    if not rs:
        return O.UNABLE_TO_VERIFY
    if O.MISMATCH in rs:
        return O.MISMATCH
    if O.MANUAL_REVIEW_REQUIRED in rs:
        return O.MANUAL_REVIEW_REQUIRED
    if all(r == O.UNABLE_TO_VERIFY for r in rs):
        return O.UNABLE_TO_VERIFY
    if O.PARTIAL_MATCH in rs or O.UNABLE_TO_VERIFY in rs:
        return O.PARTIAL_MATCH
    return O.MATCH


# ============================================================================ verifier
@dataclass
class Registration:
    full_name: str
    date_of_birth: date | None = None
    gender: str | None = None  # male | female | other; None when undisclosed
    address: str | None = None
    identifiers: dict[str, dict[str, Any]] = field(default_factory=dict)  # {kind: {masked, sha256}}
    declared_age: int | None = None
    policy_holder: str | None = None
    customer_number: str | None = None
    application_reference: str | None = None


@dataclass
class ApplicantIdentityResult:
    outcome: O
    reason: str
    summary: str
    reference: dict[str, Any]
    fields: list[dict[str, Any]]
    discrepancies: list[dict[str, Any]]
    missing: list[dict[str, Any]]
    rows: dict[str, list[dict[str, Any]]]


class ApplicantIdentityVerifier:
    def __init__(self, registration: Registration, evidence: Evidence, *, min_confidence: float = 0.55,
                 today: date | None = None):
        self.reg = registration
        self.ev = evidence
        self.min_conf = min_confidence
        self.today = today or date.today()

    def _low(self, f: dict[str, Any]) -> bool:
        return float(f.get("confidence") or 0.0) < self.min_conf

    # ------------------------------------------------------------------ name
    def _names(self) -> list[dict]:
        rows = []
        ref = self.reg.full_name
        for p in self.ev.pages:
            label = next((n for n in _NAME_FIELDS if n in p.fields), None)
            if label is None:
                continue
            f = p.fields[label]
            m = match_names(ref, str(f["value"]))
            result, why = _MATCH_LEVEL.get(m.level, O.UNABLE_TO_VERIFY), m.explanation
            if result == O.MISMATCH and self._low(f):
                result, why = O.UNABLE_TO_VERIFY, (f"Read '{f['value']}' with low OCR confidence ({f['confidence']:.0%}); "
                                                   "not treated as a mismatch - compare it with the original page.")
            elif result == O.MISMATCH:
                why = f"'{f['value']}' does not match the registered name '{ref}'. {why}"
            rows.append(_row(p, label, f["value"], result, why, raw=f.get("raw"), confidence=f["confidence"],
                             against=ref, match_level=m.level.value, score=m.score))
        if self.reg.policy_holder:
            m = match_names(ref, self.reg.policy_holder)
            rows.append(_row(None, "policy_holder", self.reg.policy_holder, _MATCH_LEVEL.get(m.level, O.UNABLE_TO_VERIFY),
                             f"Policy holder on the linked policy: {m.explanation}", confidence=1.0, against=ref,
                             source=APPLICATION, match_level=m.level.value, score=m.score))
        return rows

    # ------------------------------------------------------------------ DOB
    def _dob_anchor(self) -> tuple[date | None, str]:
        if self.reg.date_of_birth:
            return self.reg.date_of_birth, "registered date of birth"
        for src in (IDENTITY_DOCUMENT, MEDICAL_REPORT, LAB_REPORT):
            for p in self.ev.pages:
                f = p.fields.get("date_of_birth")
                if p.source == src and f and not self._low(f):
                    return date.fromisoformat(f["value"]), f"date of birth on {SOURCE_LABEL[src].lower()} {p.filename} page {p.page}"
        return None, ""

    def _dobs(self, anchor: date | None, anchor_src: str) -> list[dict]:
        rows = []
        for p in self.ev.pages:
            for label in ("date_of_birth", "year_of_birth"):
                f = p.fields.get(label)
                if not f:
                    continue
                if anchor is None:
                    rows.append(_row(p, label, f["value"], O.UNABLE_TO_VERIFY,
                                     "No registered or confidently read date of birth to compare with.",
                                     raw=f.get("raw"), confidence=f["confidence"]))
                    continue
                level, why = match_dob(anchor.isoformat(), str(f["value"]), year_only=label == "year_of_birth")
                result = {MatchLevel.EXACT: O.MATCH, MatchLevel.PARTIAL: O.PARTIAL_MATCH, MatchLevel.MISMATCH: O.MISMATCH,
                          "possible_format_swap": O.MANUAL_REVIEW_REQUIRED}.get(level, O.UNABLE_TO_VERIFY)
                if result in (O.MISMATCH, O.MANUAL_REVIEW_REQUIRED) and self._low(f):
                    result, why = O.UNABLE_TO_VERIFY, (f"Read with low OCR confidence ({f['confidence']:.0%}); not treated as "
                                                       "a discrepancy - compare it with the original page.")
                rows.append(_row(p, label, f["value"], result, f"{why} (compared with the {anchor_src}).", raw=f.get("raw"),
                                 confidence=f["confidence"], against=anchor.isoformat()))
        return rows

    # ------------------------------------------------------------------ age
    def _ages(self, anchor: date | None) -> list[dict]:
        rows = []
        expected = age_on(anchor, self.today) if anchor else None

        def judge(value: int, low: bool) -> tuple[O, str]:
            if expected is None:
                return O.UNABLE_TO_VERIFY, "No date of birth to compare the age with."
            if abs(value - expected) <= 1:  # the report date is usually unknown: allow one year
                return O.MATCH, f"Age {value} is consistent with the date of birth (age {expected} today)."
            if low:
                return O.UNABLE_TO_VERIFY, f"Age {value} read with low OCR confidence; not treated as a discrepancy."
            return O.MANUAL_REVIEW_REQUIRED, (f"Age {value} differs from age {expected} implied by the date of birth. Printed "
                                              "ages can be approximate or out of date - confirm.")

        if self.reg.declared_age is not None:
            result, why = judge(self.reg.declared_age, False)
            rows.append(_row(None, "declared_age", self.reg.declared_age, result, why, confidence=1.0, against=expected,
                             source=APPLICATION))
        for p in self.ev.pages:
            if f := p.fields.get("age"):
                result, why = judge(int(f["value"]), self._low(f))
                rows.append(_row(p, "age", f["value"], result, why, raw=f.get("raw"), confidence=f["confidence"],
                                 against=expected))
        return rows

    # ------------------------------------------------------------------ gender
    def _genders(self) -> list[dict]:
        rows, ref = [], self.reg.gender
        obs = [(p, p.fields["gender"]) for p in self.ev.pages if "gender" in p.fields]
        first = next(((p, f) for p, f in obs if not self._low(f)), None)
        for p, f in obs:
            v = f["value"]
            if ref:
                ok = v == ref
                result, why = (O.MATCH, "Gender agrees with the registration.") if ok else \
                    (O.MISMATCH, f"Gender '{v}' differs from the registered gender '{ref}'.")
            elif first:
                ok = v == first[1]["value"]
                result, why = (O.MATCH, "Gender agrees across documents (none registered).") if ok else \
                    (O.MANUAL_REVIEW_REQUIRED, f"Gender '{v}' differs from '{first[1]['value']}' on {first[0].filename} "
                                               f"page {first[0].page}; no gender is registered.")
            else:
                result, why = O.UNABLE_TO_VERIFY, "No registered gender and no confident read to compare with."
            if result in (O.MISMATCH, O.MANUAL_REVIEW_REQUIRED) and self._low(f):
                result, why = O.UNABLE_TO_VERIFY, f"Read with low OCR confidence ({f['confidence']:.0%}); not treated as a discrepancy."
            rows.append(_row(p, "gender", v, result, why, raw=f.get("raw"), confidence=f["confidence"],
                             against=ref or (first[1]["value"] if first else None)))
        return rows

    # ------------------------------------------------------------------ address
    def _addresses(self) -> list[dict]:
        rows = []
        ref = _addr_tokens(self.reg.address)
        for p in self.ev.pages:
            f = p.fields.get("address")
            if not f:
                continue
            if not ref:
                rows.append(_row(p, "address", f["value"], None, "No address is registered; shown for the reviewer only.",
                                 raw=f.get("raw"), confidence=f["confidence"]))
                continue
            tokens = _addr_tokens(f["value"])
            overlap = len(tokens & ref) / max(1, min(len(tokens), len(ref)))
            if overlap >= 0.8:
                result, why = O.MATCH, "Address agrees with the registered address."
            elif overlap >= 0.5:
                result, why = O.PARTIAL_MATCH, "Address partly agrees with the registered address."
            elif self._low(f):
                result, why = O.UNABLE_TO_VERIFY, "Address read with low OCR confidence; not treated as a discrepancy."
            else:
                result, why = O.MANUAL_REVIEW_REQUIRED, ("Address differs from the registered address. Addresses change "
                                                         "legitimately - confirm with the applicant.")
            rows.append(_row(p, "address", f["value"], result, why, raw=f.get("raw"), confidence=f["confidence"],
                             against=self.reg.address, overlap=round(overlap, 2)))
        return rows

    # ------------------------------------------------------------------ identity numbers
    def _numbers(self) -> list[dict]:
        rows: list[dict] = []
        seen: dict[str, list[tuple[PageEvidence, str, dict]]] = {}
        for p in self.ev.pages:
            if p.source != IDENTITY_DOCUMENT:
                continue
            for kind in _NUMBER_FIELDS:
                f = p.fields.get(kind)
                if not f:
                    continue
                if kind == "aadhaar_number":
                    masked, valid, fp = f["value"], f.get("checksum_valid"), f.get("fingerprint")
                else:
                    res = VALIDATORS[kind](str(f["value"]), self.reg.full_name)
                    masked, valid, fp = res.value_masked, res.valid, fingerprint(kind, str(f["value"]))
                known = (self.reg.identifiers or {}).get(kind)
                if known and fp and known.get("sha256"):
                    if known["sha256"] == fp:
                        result, why = O.MATCH, "Matches the number on the applicant registration (format check only)."
                    elif self._low(f):
                        result, why = O.UNABLE_TO_VERIFY, "Differs from the registration but was read with low OCR confidence."
                    else:
                        result, why = O.MISMATCH, "Differs from the number on the applicant registration."
                elif valid is False:
                    result, why = (O.UNABLE_TO_VERIFY if self._low(f) else O.MANUAL_REVIEW_REQUIRED), \
                        "Number is not well-formed (format/checksum failed); it may be misprinted or misread - check the original."
                else:
                    result, why = None, ("Well-formed (format check only, not verified with the issuing authority); no "
                                         "registered number to compare with." if valid else
                                         "Masked number: cannot be checked offline; no registered number to compare with.")
                rows.append(_row(p, kind, masked, result, why, raw=masked, confidence=f["confidence"],
                                 verification_level="format_only"))
                if fp:
                    seen.setdefault(kind, []).append((p, fp, f))
        for kind, items in seen.items():
            if len({fp for _, fp, _ in items}) > 1 and all(not self._low(f) for _, _, f in items):
                rows.append({"source": IDENTITY_DOCUMENT, "document_id": None, "filename": ", ".join(p.filename for p, _, _ in items),
                             "page": None, "label": kind, "value": None, "raw": None, "confidence": None, "against": None,
                             "result": O.MISMATCH.value, "verification_level": "format_only",
                             "reason": f"Different {kind.replace('_', ' ')}s appear on different identity documents.",
                             "documents": [{"document_id": p.document_id, "page": p.page} for p, _, _ in items]})
        return rows

    # ------------------------------------------------------------------ missing evidence
    def _missing(self, names: list[dict], anchor: date | None) -> list[dict]:
        out = []
        id_pages = [p for p in self.ev.pages if p.source == IDENTITY_DOCUMENT]
        unreadable_id = [u for u in self.ev.unreadable if u["source"] == IDENTITY_DOCUMENT]
        if not id_pages:
            detail = ("An identity document was submitted but has no readable text (scanned image); it needs OCR or a "
                      "manual check." if unreadable_id else
                      "No identity document (Aadhaar, PAN, passport, driving licence or voter ID) has been submitted.")
            out.append({"item": "identity_document", "required": True, "detail": detail,
                        "pages": [{"document_id": u["document_id"], "page": u["page"]} for u in unreadable_id]})
        elif not any(r["source"] == IDENTITY_DOCUMENT and r["result"] in (O.MATCH.value, O.PARTIAL_MATCH.value, O.MISMATCH.value)
                     for r in names):
            out.append({"item": "name_on_identity_document", "required": True,
                        "detail": "No legible name was read from the identity document(s)."})
        medical_pages = [p for p in self.ev.pages if p.source in (MEDICAL_REPORT, LAB_REPORT)]
        if medical_pages and not any(r["source"] in (MEDICAL_REPORT, LAB_REPORT) and r["result"] != O.UNABLE_TO_VERIFY.value
                                     for r in names):
            out.append({"item": "name_on_medical_report", "required": True,
                        "detail": ("No legible applicant name was found on the medical or laboratory reports, so they "
                                   "cannot be linked to the applicant.")})
        if not medical_pages:
            out.append({"item": "medical_report", "required": False,
                        "detail": "No medical or laboratory report page was readable; identity was checked on other documents only."})
        if anchor is None:
            out.append({"item": "date_of_birth", "required": True,
                        "detail": "No date of birth is registered or confidently printed on any document."})
        if not any(p.fields.get("gender") for p in self.ev.pages) and not self.reg.gender:
            out.append({"item": "gender", "required": False, "detail": "Gender is neither registered nor printed."})
        return out

    # ------------------------------------------------------------------ run
    def run(self) -> ApplicantIdentityResult:
        anchor, anchor_src = self._dob_anchor()
        rows = {"name": self._names(), "date_of_birth": self._dobs(anchor, anchor_src), "gender": self._genders(),
                "age": self._ages(anchor), "address": self._addresses(), "id_number": self._numbers()}
        missing = self._missing(rows["name"], anchor)

        reg_values = {"name": self.reg.full_name, "date_of_birth": self.reg.date_of_birth.isoformat() if self.reg.date_of_birth else None,
                      "gender": self.reg.gender, "age": age_on(self.reg.date_of_birth, self.today) if self.reg.date_of_birth else None,
                      "address": self.reg.address,
                      "id_number": ", ".join(v.get("masked", "") for v in (self.reg.identifiers or {}).values()) or None}
        fields = []
        for name in FIELDS:
            scored = [r["result"] for r in rows[name] if r["result"]]
            result = combine(scored) if scored else None
            if result is None:
                reason = ("Not printed on any submitted document." if not rows[name] else
                          "Shown for information; not scored.")
            else:
                worst = next((r for r in rows[name] if r["result"] == result.value), None)
                reason = worst["reason"] if worst and result != O.MATCH else (
                    f"Agrees on {sum(1 for s in scored if s == O.MATCH.value)} source(s).")
            fields.append({"field": name, "label": FIELD_LABEL[name], "registration": reg_values[name],
                           "result": result.value if result else None, "reason": reason,
                           "sources": {s: [r for r in rows[name] if r["source"] == s] for s in (APPLICATION, *DOCUMENT_SOURCES)}})

        all_rows = [r for rs in rows.values() for r in rs if r["result"]]
        discrepancies = [{**r, "field": f} for f, rs in rows.items() for r in rs
                         if r["result"] in (O.MISMATCH.value, O.MANUAL_REVIEW_REQUIRED.value, O.UNABLE_TO_VERIFY.value)]
        required_missing = [m for m in missing if m["required"]]
        results = {O(r["result"]) for r in all_rows}
        name_confirmed = any(r["result"] in (O.MATCH.value, O.PARTIAL_MATCH.value) and r["source"] in DOCUMENT_SOURCES
                             for r in rows["name"])

        def first(o: O) -> dict:
            return next(d for d in discrepancies if d["result"] == o.value)

        def where(d: dict) -> str:
            if d.get("filename") and d.get("page"):
                return f"{SOURCE_LABEL[d['source']]} {d['filename']}, page {d['page']}"
            return SOURCE_LABEL.get(d["source"], d["source"])

        if O.MISMATCH in results:
            outcome = O.MISMATCH
            d = first(O.MISMATCH)
            reason = f"{FIELD_LABEL[d['field']]} on {where(d)}: {d['reason']}"
        elif O.MANUAL_REVIEW_REQUIRED in results:
            outcome = O.MANUAL_REVIEW_REQUIRED
            d = first(O.MANUAL_REVIEW_REQUIRED)
            reason = f"{FIELD_LABEL[d['field']]} on {where(d)}: {d['reason']}"
        elif required_missing:
            outcome, reason = O.UNABLE_TO_VERIFY, required_missing[0]["detail"]
        elif not name_confirmed:
            outcome, reason = O.UNABLE_TO_VERIFY, "The applicant's name could not be confirmed on any submitted document."
        elif O.PARTIAL_MATCH in results or O.UNABLE_TO_VERIFY in results:
            outcome = O.PARTIAL_MATCH
            d = next((r for r in all_rows if r["result"] in (O.PARTIAL_MATCH.value, O.UNABLE_TO_VERIFY.value)))
            reason = (f"Identity agrees with variations or uncertain reads. For example, {FIELD_LABEL.get(_field_of(rows, d), 'an attribute')} "
                      f"on {where(d)}: {d['reason']}")
        else:
            outcome, reason = O.MATCH, "Every compared identity attribute agrees with the applicant registration."

        counts = {o.value: sum(1 for r in all_rows if r["result"] == o.value) for o in O}
        summary = (f"{counts['MATCH']} attribute(s) agree, {counts['PARTIAL_MATCH']} with variations, "
                   f"{counts['MISMATCH']} mismatch(es), {counts['MANUAL_REVIEW_REQUIRED']} need review, "
                   f"{counts['UNABLE_TO_VERIFY']} could not be verified; {len(required_missing)} required item(s) missing. "
                   "Automated comparison only: identity numbers are checked for format, not with the issuing authority.")
        reference = {"full_name": self.reg.full_name, "date_of_birth": reg_values["date_of_birth"], "gender": self.reg.gender,
                     "address": self.reg.address, "declared_age": self.reg.declared_age,
                     "identifiers": {k: v.get("masked") for k, v in (self.reg.identifiers or {}).items()},
                     "customer_number": self.reg.customer_number, "application_reference": self.reg.application_reference,
                     "source": "applicant registration", "min_confidence": self.min_conf, "verifier": VERSION}
        return ApplicantIdentityResult(outcome, reason, summary, reference, fields, discrepancies, missing, rows)


def _field_of(rows: dict[str, list[dict]], row: dict) -> str | None:
    return next((f for f, rs in rows.items() if any(r is row for r in rs)), None)
