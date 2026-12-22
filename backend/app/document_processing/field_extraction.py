"""Deterministic field extraction from OCR text (label: value patterns).

Every extracted field carries the raw snippet and a confidence so reviewers can see *why* a
value was read and so low-quality reads are not mistaken for genuine discrepancies. An LLM
extraction agent may later fill fields that the patterns miss (see app.agents.extraction).
"""
from __future__ import annotations

import re
from datetime import date, datetime
from decimal import Decimal, InvalidOperation
from typing import Any

DATE_FORMATS = ["%d/%m/%Y", "%d-%m-%Y", "%d.%m.%Y", "%Y-%m-%d", "%d/%m/%y", "%d-%m-%y",
                "%d %b %Y", "%d %B %Y", "%b %d, %Y", "%B %d, %Y", "%d-%b-%Y", "%d %b, %Y"]

_DATE_RE = r"(\d{1,2}[/.\-]\d{1,2}[/.\-]\d{2,4}|\d{4}-\d{2}-\d{2}|\d{1,2}[\s\-][A-Za-z]{3,9}[\s\-,]+\d{4}|[A-Za-z]{3,9}\s\d{1,2},\s\d{4})"
_AMOUNT_RE = r"(?:rs\.?|inr|₹|\$|usd|eur|€)?\s*([0-9][0-9,]*(?:\.\d{1,2})?)"
_TEXT_RE = r"([^\n]{2,120})"

# field -> (value kind, [label regexes])
FIELD_PATTERNS: dict[str, tuple[str, list[str]]] = {
    "policy_number": ("id", [r"policy\s*(?:no\.?|number|#)", r"certificate\s*no\.?"]),
    "insured_name": ("text", [r"(?:name\s+of\s+(?:the\s+)?insured|insured\s*name|policy\s*holder|proposer\s*name)",
                              # medical examination forms: "Name of the Life to be Assured", "Life Assured's Name"
                              r"name\s+of\s+(?:the\s+)?life\s+(?:to\s+be\s+)?assured", r"life\s+(?:to\s+be\s+)?assured(?:'s)?\s*name"]),
    "patient_name": ("text", [r"patient(?:'s)?\s*name", r"name\s+of\s+(?:the\s+)?patient"]),
    "deceased_name": ("text", [r"name\s+of\s+(?:the\s+)?deceased", r"deceased\s*name"]),
    "claimant_name": ("text", [r"claimant(?:'s)?\s*name", r"name\s+of\s+(?:the\s+)?claimant"]),
    # Generic "Name:" line (ID cards, letters). Requires a separator so "Name of the Insured" is not captured.
    "full_name": ("text", [r"^\s*(?:full\s+)?name(?=\s*[:\-–])"]),
    "owner_name": ("text", [r"owner(?:'s)?\s*name", r"^\s*owner(?=\s*[:\-–])", r"registered\s+owner"]),
    "date_of_birth": ("date", [r"date\s+of\s+birth", r"\bd\.?o\.?b\.?(?=\s*[:\-–/])", r"birth\s*date"]),
    "year_of_birth": ("year", [r"year\s+of\s+birth", r"\byob\b"]),
    "gender": ("gender", [r"\b(?:gender|sex)(?=\s*[:\-–])"]),
    "age": ("age", [r"\bage(?:\s*\(\s*(?:years|yrs)\s*\))?(?=\s*[:\-–])"]),
    "address": ("text", [r"(?<!property\s)(?<!premises\s)(?<!risk\s)\baddress(?=\s*[:\-–])"]),
    "issue_date": ("date", [r"date\s+of\s+issue", r"issue\s*date", r"issued\s+on"]),
    "expiry_date": ("date", [r"date\s+of\s+expiry", r"expiry\s*date", r"expires\s+on", r"valid\s*(?:till|upto|until)"]),
    "garage_name": ("text", [r"(?:garage|workshop)\s*name", r"name\s+of\s+(?:the\s+)?(?:garage|workshop)"]),
    "claim_amount": ("amount", [r"claim(?:ed)?\s*amount", r"amount\s+claimed"]),
    "voter_id_number": ("id", [r"epic\s*(?:no\.?|number)", r"voter\s*id\s*(?:no\.?|number)?"]),
    "hospital_name": ("text", [r"hospital\s*name", r"name\s+of\s+(?:the\s+)?hospital"]),
    "diagnosis": ("text", [r"(?:final\s+)?diagnosis", r"provisional\s+diagnosis"]),
    "admission_date": ("date", [r"date\s+of\s+admission", r"admission\s*date", r"\bdoa\b"]),
    "discharge_date": ("date", [r"date\s+of\s+discharge", r"discharge\s*date", r"\bdod\b(?!.*death)"]),
    "date_of_death": ("date", [r"date\s+of\s+death"]),
    "cause_of_death": ("text", [r"cause\s+of\s+death"]),
    "incident_date": ("date", [r"date\s+of\s+(?:accident|incident|loss|occurrence)", r"(?:accident|incident|loss)\s*date"]),
    "document_date": ("date", [r"(?:bill|invoice|report)\s*date", r"^\s*date(?=\s*[:\-–])"]),
    "bill_number": ("id", [r"(?:bill|invoice|receipt)\s*(?:no\.?|number|#)"]),
    "total_amount": ("amount", [r"(?:grand\s+total|net\s+payable|total\s+(?:bill\s+)?amount|amount\s+payable|net\s+amount|\btotal)"]),
    "vehicle_registration": ("id", [r"(?:registration|reg\.?|vehicle)\s*(?:no\.?|number|mark)"]),
    "chassis_number": ("id", [r"chassis\s*(?:no\.?|number)"]),
    "fir_number": ("id", [r"fir\s*(?:no\.?|number)"]),
    "driving_license_number": ("id", [r"(?:dl|licen[cs]e)\s*(?:no\.?|number)"]),
    "license_valid_till": ("date", [r"valid\s*(?:till|upto|until)", r"validity"]),
    "passport_number": ("id", [r"passport\s*(?:no\.?|number)"]),
    "pnr": ("id", [r"\bpnr\b(?:\s*(?:no\.?|number))?", r"booking\s*ref(?:erence)?"]),
    "flight_number": ("id", [r"flight\s*(?:no\.?|number)?"]),
    "travel_date": ("date", [r"(?:travel|departure|journey)\s*date", r"date\s+of\s+(?:travel|departure|journey)"]),
    "property_address": ("text", [r"(?:property|risk|insured\s+premises)\s*address", r"location\s+of\s+(?:risk|loss)"]),
    "assessed_loss": ("amount", [r"assessed\s+loss", r"net\s+loss\s+assessed"]),
}

_VEHICLE_REG = re.compile(r"\b([A-Z]{2}[\s\-]?\d{1,2}[\s\-]?[A-Z]{1,3}[\s\-]?\d{3,4})\b")


def parse_date(raw: str) -> date | None:
    raw = re.sub(r"\s+", " ", raw.strip().rstrip(".,"))
    for fmt in DATE_FORMATS:
        try:
            d = datetime.strptime(raw, fmt).date()
            if 1900 < d.year < 2100:
                return d
        except ValueError:
            continue
    return None


def parse_amount(raw: str) -> Decimal | None:
    try:
        v = Decimal(raw.replace(",", ""))
        return v if v > 0 else None
    except (InvalidOperation, ValueError):
        return None


def normalize_id(raw: str) -> str:
    return re.sub(r"[\s\-/.]", "", raw).upper()


def _value_regex(kind: str) -> str:
    return {"date": _DATE_RE, "amount": _AMOUNT_RE, "id": r"([A-Za-z0-9][A-Za-z0-9\-/ ]{2,30}[A-Za-z0-9])",
            "text": _TEXT_RE, "year": r"((?:19|20)\d{2})\b",
            "gender": r"(male|female|transgender|other|m|f)\b", "age": r"(\d{1,3})\s*(?:years?|yrs?|y)?\b"}[kind]


PERSON_NAME_FIELDS = ("full_name", "insured_name", "patient_name", "deceased_name", "claimant_name", "owner_name")

_AADHAAR_RE = re.compile(r"(?<!\d)([2-9]\d{3}[ \-]?\d{4}[ \-]?\d{4}|[Xx*]{4}[ \-]?[Xx*]{4}[ \-]?\d{4})(?!\d)")
_PAN_RE = re.compile(r"\b([A-Z]{5}[0-9]{4}[A-Z])\b")


def _parse(kind: str, raw: str) -> Any:
    if kind == "date":
        d = parse_date(raw)
        return d.isoformat() if d else None
    if kind == "amount":
        a = parse_amount(raw)
        return str(a) if a is not None else None
    if kind == "year":
        return raw if 1900 < int(raw) < 2100 else None
    if kind == "gender":
        return normalize_gender(raw)
    if kind == "age":
        return int(raw) if 0 < int(raw) < 125 else None
    if kind == "id":
        return normalize_id(raw.split("  ")[0])
    value = re.split(r"\s{2,}|\t|\|", raw)[0].strip(" :.-")
    return value if len(value) >= 2 else None


def extract_fields(text: str, ocr_confidence: float = 1.0, key_values: dict[str, str] | None = None,
                   pages: list[str] | None = None) -> dict[str, dict[str, Any]]:
    """Return {field: {value, raw, confidence, method, page}}. Values are JSON-serialisable.

    ``page`` is 1-based and refers to the page of the source document the value was read from
    (None when the source - e.g. an Azure key/value pair - carries no page).
    """
    page_texts = list(enumerate(pages if pages else [text], start=1))
    out: dict[str, dict[str, Any]] = {}

    for fname, (kind, labels) in FIELD_PATTERNS.items():
        for label in labels:
            rx = re.compile(rf"{label}\s*[:\-–]?\s*{_value_regex(kind)}", re.IGNORECASE | re.MULTILINE)
            hits = [(pno, m) for pno, ptxt in page_texts for m in rx.finditer(ptxt)]
            # For totals the *last* match is usually the grand total; otherwise the first.
            for pno, m in (reversed(hits) if kind == "amount" else hits):
                value = _parse(kind, m.group(1).strip())
                if value is None:
                    continue
                out[fname] = {"value": value, "raw": m.group(0)[:160], "confidence": round(0.85 * ocr_confidence, 3),
                              "method": "pattern", "page": pno}
                break
            if fname in out:
                break

    # Azure DI key/value pairs fill gaps (they're already structurally paired).
    for k, v in (key_values or {}).items():
        for fname, (kind, labels) in FIELD_PATTERNS.items():
            if fname in out or not any(re.fullmatch(rf"\s*{lab}\s*", k, re.IGNORECASE) for lab in labels):
                continue
            raw = re.sub(r"[^\d.,]", "", v) if kind == "amount" else v
            if (parsed := _parse(kind, raw)) is not None:
                out[fname] = {"value": parsed, "raw": f"{k}: {v}"[:160], "confidence": round(0.9 * ocr_confidence, 3),
                              "method": "key_value", "page": None}

    for pno, ptxt in page_texts:
        if "vehicle_registration" not in out and (m := _VEHICLE_REG.search(ptxt.upper())):
            out["vehicle_registration"] = {"value": normalize_id(m.group(1)), "raw": m.group(0),
                                           "confidence": round(0.6 * ocr_confidence, 3), "method": "pattern", "page": pno}
        if "aadhaar_number" not in out and (m := _AADHAAR_RE.search(ptxt)):
            out["aadhaar_number"] = _aadhaar_field(m.group(1), ocr_confidence, pno)
        if "pan_number" not in out and (m := _PAN_RE.search(ptxt.upper())):
            out["pan_number"] = {"value": m.group(1), "raw": m.group(0), "confidence": round(0.8 * ocr_confidence, 3),
                                 "method": "pattern", "page": pno}

    # Combined "Age/Sex: 35 / M" or "Age/Gender: 35 Yrs/Male" (common on lab reports).
    if "age" not in out or "gender" not in out:
        for pno, ptxt in page_texts:
            if m := _AGE_SEX_RE.search(ptxt):
                conf = round(0.8 * ocr_confidence, 3)
                out.setdefault("age", {"value": int(m.group(1)), "raw": m.group(0), "confidence": conf, "method": "pattern", "page": pno})
                out.setdefault("gender", {"value": normalize_gender(m.group(2)), "raw": m.group(0), "confidence": conf,
                                          "method": "pattern", "page": pno})
                break

    # Person names: Title-case and trim honorifics so comparisons are fair.
    for f in PERSON_NAME_FIELDS:
        if f in out:
            out[f]["value"] = normalize_person_name(out[f]["value"])
    return out


def _aadhaar_field(raw: str, ocr_confidence: float, page: int) -> dict[str, Any]:
    """Aadhaar numbers are never stored in clear: keep the masked form, a fingerprint for
    cross-document comparison, and the offline checksum result."""
    from app.verification.id_numbers import digits, fingerprint, validate_aadhaar

    check = validate_aadhaar(raw)
    full = len(digits(raw)) == 12
    return {"value": check.value_masked, "raw": check.value_masked, "confidence": round(0.8 * ocr_confidence, 3),
            "method": "pattern", "page": page, "masked": True,
            "fingerprint": fingerprint("aadhaar", digits(raw)) if full else None,
            "checksum_valid": check.valid}


_AGE_SEX_RE = re.compile(r"age\s*/\s*(?:sex|gender)\s*[:\-–]?\s*(\d{1,3})\s*(?:years?|yrs?|y)?"
                         r"(?:\s*\d{1,2}\s*m(?:onths?)?)?(?:\s*\d{1,2}\s*d(?:ays?)?)?\s*/\s*(male|female|m|f)\b",
                         re.IGNORECASE)


def normalize_gender(raw: str) -> str:
    r = raw.strip().lower()
    return {"m": "male", "male": "male", "f": "female", "female": "female"}.get(r, "other")


_HONORIFICS = re.compile(r"^(mr|mrs|ms|miss|dr|shri|smt|late|master)\.?\s+", re.IGNORECASE)


def normalize_person_name(name: str) -> str:
    name = re.sub(r"\s+", " ", name).strip(" ,.:")
    while _HONORIFICS.match(name):
        name = _HONORIFICS.sub("", name, count=1)
    name = re.split(r"\s+(?:age|sex|gender|s/o|d/o|w/o|uhid|ip\s*no)\b", name, flags=re.IGNORECASE)[0]
    return name.title().strip()
