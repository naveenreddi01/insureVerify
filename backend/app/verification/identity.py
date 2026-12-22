"""Identity validation agent (deterministic).

Compares the identity attributes found on every submitted document with a reference identity
(the customer record, else the claimant on the claim) and with each other:

* names   - exact, re-ordered, initials ("N. Reddy"), spelling variants ("Reddi"), partial
            (missing middle name), or mismatch. Variations are reported, never treated as fraud.
* DOB     - exact, year-only, possible day/month swap, or mismatch.
* numbers - offline format/checksum validation and cross-document consistency.
* missing - identity evidence that a reviewer still needs.

Reads below the OCR confidence floor are reported as UNVERIFIED rather than as mismatches.
Nothing here contacts an issuing authority; results are "format_only" verification.
"""
from __future__ import annotations

import re
from dataclasses import asdict, dataclass, field
from datetime import date
from difflib import SequenceMatcher
from itertools import combinations
from typing import Any

from app.models.enums import IDENTITY_DOCUMENT_TYPES, DocumentType, IdentityStatus, MatchLevel
from app.verification.id_numbers import VALIDATORS, fingerprint

NAME_FIELDS = ("full_name", "insured_name", "patient_name", "claimant_name", "owner_name")
ID_NUMBER_FIELDS = ("aadhaar_number", "pan_number", "driving_license_number", "passport_number", "voter_id_number")
GOV_ID_TYPES = {t.value for t in IDENTITY_DOCUMENT_TYPES} - {DocumentType.CUSTOMER_PHOTO.value}

MATCHING = {MatchLevel.EXACT, MatchLevel.REORDERED}
VARIATIONS = {MatchLevel.INITIALS, MatchLevel.SPELLING_VARIANT, MatchLevel.PARTIAL}

_HONORIFIC = {"mr", "mrs", "ms", "miss", "dr", "shri", "sri", "smt", "kumari", "late", "master", "md", "mohd"}


# ============================================================================ name matching
def name_tokens(name: str) -> list[str]:
    t = re.sub(r"[^a-z\s]", " ", (name or "").lower().replace(".", ". "))
    return [w for w in t.split() if w not in _HONORIFIC]


def phonetic(token: str) -> str:
    """Light normalisation for common transliteration variants in Indian names
    (Reddy/Reddi, Mohammed/Mohammad, Lakshmi/Laxmi, Sheetal/Shital, Vijay/Wijay)."""
    t = token.lower()
    for a, b in (("ksh", "x"), ("ee", "i"), ("oo", "u"), ("ou", "u"), ("th", "t"), ("dh", "d"), ("bh", "b"),
                 ("ph", "f"), ("kh", "k"), ("gh", "g"), ("sh", "s"), ("w", "v"), ("z", "j"), ("q", "k"), ("ck", "k")):
        t = t.replace(a, b)
    t = re.sub(r"(.)\1+", r"\1", t)  # collapse doubled letters
    t = re.sub(r"y$", "i", t)
    # Consonant skeleton + the first vowel: tolerates later vowel shifts (Mohammed/Mohammad) but keeps
    # genuinely different names apart (Kiran/Karan, Ramesh/Rajesh).
    first_vowel = next((c for c in t[1:] if c in "aeiou"), "")
    return t[0] + first_vowel + re.sub(r"[aeiouy]", "", t[1:])


def _token_eq(a: str, b: str) -> str | None:
    """'exact' | 'variant' | None"""
    if a == b:
        return "exact"
    if len(a) > 2 and len(b) > 2 and (phonetic(a) == phonetic(b) or (min(len(a), len(b)) >= 6 and SequenceMatcher(None, a, b).ratio() >= 0.9)):
        return "variant"
    return None


@dataclass
class NameMatch:
    level: MatchLevel
    score: float
    explanation: str


def match_names(a: str, b: str) -> NameMatch:
    ta, tb = name_tokens(a), name_tokens(b)
    if not ta or not tb:
        return NameMatch(MatchLevel.MISSING, 0.0, "Name not available for comparison.")
    if ta == tb:
        return NameMatch(MatchLevel.EXACT, 1.0, "Names are identical.")
    if sorted(ta) == sorted(tb):
        return NameMatch(MatchLevel.REORDERED, 0.97, "Same name parts in a different order.")

    # Greedy alignment: full tokens first (exact, then variants), then initials.
    short, long_ = (ta, tb) if len(ta) <= len(tb) else (tb, ta)
    remaining = list(long_)
    kinds: list[str] = []
    unmatched: list[str] = []
    for tok in sorted(short, key=len, reverse=True):
        hit = None
        if len(tok) == 1:
            hit = next((r for r in remaining if r[0] == tok), None)
            kind = "initial" if hit else None
        else:
            for want in ("exact", "variant"):
                hit = next((r for r in remaining if _token_eq(tok, r) == want), None)
                if hit:
                    kind = want
                    break
            if not hit:  # the longer name may hold the initial ("N" vs "Naveen")
                hit = next((r for r in remaining if len(r) == 1 and r == tok[0]), None)
                kind = "initial" if hit else None
        if hit:
            remaining.remove(hit)
            kinds.append(kind)
        else:
            unmatched.append(tok)

    full_matches = sum(1 for k in kinds if k in ("exact", "variant"))
    if unmatched or full_matches == 0:
        return NameMatch(MatchLevel.MISMATCH, round(len(kinds) / max(len(short), 1) * 0.5, 2),
                         f"Name parts {', '.join(t.title() for t in unmatched) or '(only initials)'} do not appear in the other name.")
    extra = [r for r in remaining if len(r) > 1]
    if "initial" in kinds:
        return NameMatch(MatchLevel.INITIALS, 0.9, "Consistent once initials are expanded (e.g. 'N. Reddy' = 'Naveen Reddy').")
    if "variant" in kinds and not extra:
        return NameMatch(MatchLevel.SPELLING_VARIANT, 0.88, "Same name with a spelling/transliteration variation.")
    if extra:
        return NameMatch(MatchLevel.PARTIAL, 0.8 if len(short) >= 2 else 0.6,
                         f"One name omits {', '.join(t.title() for t in extra)} (e.g. a middle name).")
    return NameMatch(MatchLevel.SPELLING_VARIANT, 0.88, "Same name with minor variation.")


# ============================================================================ DOB matching
def match_dob(reference: str | None, value: str | None, year_only: bool = False) -> tuple[MatchLevel | str, str]:
    if not reference or not value:
        return MatchLevel.MISSING, "Date of birth not available for comparison."
    if year_only:
        return (MatchLevel.PARTIAL, "Only the year of birth is printed; it agrees.") if reference[:4] == str(value)[:4] else \
               (MatchLevel.MISMATCH, f"Year of birth {value} differs from {reference[:4]}.")
    if reference == value:
        return MatchLevel.EXACT, "Dates of birth are identical."
    r, v = date.fromisoformat(reference), date.fromisoformat(value)
    if r.year == v.year and r.day == v.month and r.month == v.day:
        return "possible_format_swap", "Day and month appear swapped (DD/MM vs MM/DD); likely a format or reading issue - confirm."
    return MatchLevel.MISMATCH, f"Date of birth {value} differs from {reference}."


# ============================================================================ engine
@dataclass
class Observation:
    document_id: str
    filename: str
    document_type: str
    field: str
    value: Any
    page: int | None
    confidence: float
    method: str


@dataclass
class IdentityResult:
    status: IdentityStatus
    summary: str
    reference: dict[str, Any]
    name_comparisons: list[dict[str, Any]] = field(default_factory=list)
    dob_comparisons: list[dict[str, Any]] = field(default_factory=list)
    document_numbers: list[dict[str, Any]] = field(default_factory=list)
    missing: list[dict[str, Any]] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        d = asdict(self)
        d["status"] = self.status.value
        return d


def _observations(documents: list[dict], fields: tuple[str, ...]) -> list[Observation]:
    out = []
    for d in documents:
        for f in fields:
            x = (d.get("extracted_fields") or {}).get(f)
            if x and x.get("value") not in (None, ""):
                out.append(Observation(d["id"], d["filename"], d["document_type"], f, x["value"], x.get("page"),
                                       float(x.get("confidence", 0)), x.get("method", "pattern")))
    return out


def _row(o: Observation, level: MatchLevel | str, against: str, against_value: Any, explanation: str, **extra) -> dict:
    return {"document_id": o.document_id, "filename": o.filename, "document_type": o.document_type, "field": o.field,
            "value": o.value, "page": o.page, "confidence": o.confidence, "method": o.method,
            "level": level.value if isinstance(level, MatchLevel) else level,
            "against": against, "against_value": against_value, "explanation": explanation, **extra}


class IdentityVerifier:
    def __init__(self, *, category: str, reference: dict[str, Any], documents: list[dict],
                 policy_holder: str | None = None, known_identifiers: dict | None = None,
                 min_confidence: float = 0.55, today: date | None = None):
        self.category = category
        self.ref = reference  # {"full_name", "date_of_birth" (iso|None), "source"}
        self.docs = [d for d in documents if d.get("status") == "processed"]
        self.policy_holder = policy_holder
        self.known = known_identifiers or {}
        self.min_conf = min_confidence
        self.today = today or date.today()

    # ------------------------------------------------------------------ names
    def _names(self) -> list[dict]:
        rows: list[dict] = []
        obs = _observations(self.docs, NAME_FIELDS)
        ref_name = self.ref.get("full_name")
        for o in obs:
            if o.field == "patient_name" and self.category != "health":
                continue
            m = match_names(ref_name, str(o.value))
            level, why = m.level, m.explanation
            if level == MatchLevel.MISMATCH and o.confidence < self.min_conf:
                level, why = MatchLevel.UNVERIFIED, (f"Read '{o.value}' with low confidence ({o.confidence:.0%}); "
                                                     "compare against the original document.")
            elif level == MatchLevel.MISMATCH and o.field == "patient_name":
                why += " If the patient is a dependant covered by the policy, this can be expected - confirm the relationship."
            rows.append(_row(o, level, self.ref.get("source", "reference"), ref_name, why, score=m.score))

        if self.policy_holder and ref_name:
            m = match_names(ref_name, self.policy_holder)
            rows.append({"document_id": None, "filename": "Policy record", "document_type": "policy_record",
                         "field": "holder_name", "value": self.policy_holder, "page": None, "confidence": 1.0,
                         "method": "system", "level": m.level.value, "against": self.ref.get("source", "reference"),
                         "against_value": ref_name, "explanation": m.explanation, "score": m.score})

        # Document-to-document: the primary name on each document against every other document.
        primary: dict[str, Observation] = {}
        for o in obs:
            if o.field != "patient_name" or self.category == "health":
                primary.setdefault(o.document_id, o)
        for a, b in combinations(primary.values(), 2):
            m = match_names(str(a.value), str(b.value))
            level = m.level
            if level == MatchLevel.MISMATCH and min(a.confidence, b.confidence) < self.min_conf:
                level = MatchLevel.UNVERIFIED
            rows.append(_row(a, level, f"document:{b.document_id}", b.value, m.explanation, score=m.score,
                             against_filename=b.filename, against_page=b.page, pairwise=True))
        return rows

    # ------------------------------------------------------------------ DOB
    def _dobs(self) -> list[dict]:
        rows = []
        obs = _observations(self.docs, ("date_of_birth", "year_of_birth"))
        ref = self.ref.get("date_of_birth")
        anchor = ref or next((o.value for o in obs if o.field == "date_of_birth" and o.confidence >= self.min_conf), None)
        source = self.ref.get("source", "reference") if ref else "first confident document"
        for o in obs:
            level, why = match_dob(anchor, str(o.value), year_only=o.field == "year_of_birth")
            if level in (MatchLevel.MISMATCH, "possible_format_swap") and o.confidence < self.min_conf:
                level, why = MatchLevel.UNVERIFIED, f"Low-confidence read ({o.confidence:.0%}); verify against the original."
            rows.append(_row(o, level, source, anchor, why))
        return rows

    # ------------------------------------------------------------------ numbers
    def _numbers(self) -> list[dict]:
        rows: list[dict] = []
        by_kind: dict[str, list[tuple[Observation, str]]] = {}
        for o in _observations(self.docs, ID_NUMBER_FIELDS):
            doc = next(d for d in self.docs if d["id"] == o.document_id)
            raw_field = doc["extracted_fields"][o.field]
            if o.field == "aadhaar_number":
                valid = raw_field.get("checksum_valid")
                fp = raw_field.get("fingerprint")
                checks = [{"check": "verhoeff_checksum", "passed": valid,
                           "detail": "Masked number - checksum not evaluable" if valid is None else "Verhoeff check digit"}]
                masked = o.value
            else:
                res = VALIDATORS[o.field](str(o.value), self.ref.get("full_name"))
                valid, checks, masked = res.valid, res.checks, res.value_masked
                fp = fingerprint(o.field, str(o.value))
            if valid is False and o.confidence < self.min_conf:
                level, why = MatchLevel.UNVERIFIED, "Number failed format checks but was read with low confidence - re-check the original."
            elif valid is False:
                level, why = MatchLevel.MISMATCH, "Number is not well-formed (format/checksum failed). This may be a misprint or misread; confirm with the original."
            elif valid is None:
                level, why = MatchLevel.UNVERIFIED, "Could not be validated offline."
            else:
                level, why = MatchLevel.EXACT, "Well-formed (format check only - not verified with the issuing authority)."
            row = {"document_id": o.document_id, "filename": o.filename, "document_type": o.document_type,
                   "field": o.field, "value": masked, "page": o.page, "confidence": o.confidence,
                   "level": level.value, "checks": checks, "explanation": why, "verification_level": "format_only"}
            if (known := self.known.get(o.field)) and fp and known.get("sha256"):
                row["matches_customer_record"] = known["sha256"] == fp
                if not row["matches_customer_record"]:
                    row["level"], row["explanation"] = MatchLevel.MISMATCH.value, "Differs from the number on the customer record."
            rows.append(row)
            if fp:
                by_kind.setdefault(o.field, []).append((o, fp))
        for kind, items in by_kind.items():
            if len({fp for _, fp in items}) > 1 and all(o.confidence >= self.min_conf for o, _ in items):
                rows.append({"document_id": None, "filename": ", ".join(o.filename for o, _ in items), "document_type": "multiple",
                             "field": kind, "value": None, "page": None, "confidence": min(o.confidence for o, _ in items),
                             "level": MatchLevel.MISMATCH.value, "checks": [], "verification_level": "format_only",
                             "explanation": f"Different {kind.replace('_', ' ')}s appear on different documents.",
                             "documents": [{"document_id": o.document_id, "page": o.page} for o, _ in items]})
        # Identity-document validity (expiry)
        for o in _observations([d for d in self.docs if d["document_type"] in GOV_ID_TYPES], ("expiry_date",)):
            expired = date.fromisoformat(str(o.value)) < self.today
            rows.append({"document_id": o.document_id, "filename": o.filename, "document_type": o.document_type,
                         "field": "expiry_date", "value": o.value, "page": o.page, "confidence": o.confidence,
                         "level": (MatchLevel.MISMATCH if expired else MatchLevel.EXACT).value, "checks": [],
                         "verification_level": "format_only",
                         "explanation": "Identity document has expired." if expired else "Identity document is within its validity period."})
        return rows

    # ------------------------------------------------------------------ missing
    def _missing(self) -> list[dict]:
        out = []
        gov = [d for d in self.docs if d["document_type"] in GOV_ID_TYPES or d.get("detected_type") in GOV_ID_TYPES]
        if not gov:
            out.append({"item": "government_photo_id", "required": True,
                        "detail": "No government identity document (Aadhaar, PAN, passport, driving licence or voter ID) has been processed."})
        else:
            gov_obs = _observations(gov, NAME_FIELDS)
            if not any(o.confidence >= self.min_conf for o in gov_obs):
                out.append({"item": "name_on_id", "required": True, "detail": "No legible name was read from the identity document(s)."})
            if not _observations(gov, ("date_of_birth", "year_of_birth")) and not self.ref.get("date_of_birth"):
                out.append({"item": "date_of_birth", "required": True,
                            "detail": "Date of birth not found on identity documents or the customer record (needed for age eligibility)."})
        if self.category == "vehicle" and not _observations(self.docs, ("driving_license_number",)):
            out.append({"item": "driving_licence_number", "required": True, "detail": "Driving licence number not found."})
        if self.category == "travel" and not _observations(self.docs, ("passport_number",)):
            out.append({"item": "passport_number", "required": True, "detail": "Passport number not found."})
        if not _observations(self.docs, ("address",)):
            out.append({"item": "address", "required": False, "detail": "No address was read from any document."})
        if not self.ref.get("full_name"):
            out.append({"item": "reference_identity", "required": True, "detail": "No customer record or claimant name to compare against."})
        return out

    # ------------------------------------------------------------------ run
    def run(self) -> IdentityResult:
        names, dobs, numbers, missing = self._names(), self._dobs(), self._numbers(), self._missing()
        # Status and counts use comparisons against the reference; pairwise document rows are evidence only.
        all_rows = [r for r in names if not r.get("pairwise")] + dobs + numbers
        levels = [r["level"] for r in all_rows]
        mismatches = [r for r in all_rows if r["level"] in (MatchLevel.MISMATCH.value, "possible_format_swap")]
        variations = [r for r in all_rows if r["level"] in {v.value for v in VARIATIONS} | {MatchLevel.UNVERIFIED.value}]

        if any(m["required"] for m in missing):
            status = IdentityStatus.INSUFFICIENT
        elif mismatches:
            status = IdentityStatus.MISMATCH
        elif variations:
            status = IdentityStatus.VERIFIED_WITH_VARIATIONS
        else:
            status = IdentityStatus.VERIFIED

        matched = sum(1 for lv in levels if lv in {m.value for m in MATCHING})
        summary = (f"{matched} identity attributes agree, {len(variations)} show acceptable variations or could not be "
                   f"read reliably, {len(mismatches)} need review, {sum(1 for m in missing if m['required'])} required "
                   "item(s) missing. Document numbers are checked for format only, not with the issuing authority.")
        return IdentityResult(status, summary, self.ref, names, dobs, numbers, missing)
