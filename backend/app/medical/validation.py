"""Deterministic reference-range validation of extracted medical test results.

Each result is compared with the reference interval *printed on the submitted report* (as captured
by ``app.medical.extraction``), never with a universal clinical threshold. Decimal arithmetic is
used throughout; inclusive and exclusive bounds are respected exactly as extracted.

Outcomes:
* PASS                                  the value satisfies the printed interval;
* FAIL / BELOW_REFERENCE_RANGE          the value is below the lower limit;
* FAIL / ABOVE_REFERENCE_RANGE          the value is above the upper limit;
* UNABLE_TO_VALIDATE                    missing or unreadable value, missing interval, low extraction
                                        confidence, incompatible units, or a result that cannot be compared
                                        safely (bounds, qualitative mismatches).

A FAIL is a statement about a laboratory value against the laboratory's own interval. It is not
a diagnosis and not an insurance decision.
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from decimal import Decimal

from app.medical.extraction import NUM, normalize_unit, to_decimal
from app.models.enums import TestFailureType, TestValidationStatus

PASS, FAIL, UNABLE = TestValidationStatus.PASS, TestValidationStatus.FAIL, TestValidationStatus.UNABLE_TO_VALIDATE
BELOW, ABOVE = TestFailureType.BELOW_REFERENCE_RANGE, TestFailureType.ABOVE_REFERENCE_RANGE

# Machine-readable cause, stored next to the human-readable reason (used for filters and summaries).
WITHIN_RANGE = "WITHIN_RANGE"
QUALITATIVE_MATCH = "QUALITATIVE_MATCH"
RANGE_RESULT_WITHIN = "RANGE_RESULT_WITHIN"
BELOW_RANGE = "BELOW_RANGE"
ABOVE_RANGE = "ABOVE_RANGE"
MISSING_VALUE = "MISSING_VALUE"
MISSING_REFERENCE = "MISSING_REFERENCE"
LOW_CONFIDENCE = "LOW_CONFIDENCE"
UNIT_MISMATCH = "UNIT_MISMATCH"
NON_NUMERIC = "NON_NUMERIC"
QUALITATIVE_REVIEW = "QUALITATIVE_REVIEW"
UNREADABLE_VALUE = "UNREADABLE_VALUE"
UNUSABLE_REFERENCE = "UNUSABLE_REFERENCE"

REASONS = {
    WITHIN_RANGE: "Current value is within the supplied reference interval.",
    MISSING_VALUE: "Current test value is missing from the submitted report.",
    MISSING_REFERENCE: "No reference interval is printed for this test on the submitted report.",
    UNREADABLE_VALUE: ("The printed value could not be read reliably (possible OCR error); it was not corrected "
                       "or guessed and must be checked against the original report."),
}

# Qualitative wording treated as equivalent. Only exact synonyms; anything else goes to review.
_QUAL_GROUPS = [
    {"negative", "nil", "absent", "not detected", "none seen"},
    {"non reactive", "nonreactive"},
    {"normal"},
    {"clear"},
]


@dataclass(frozen=True)
class ValidationInput:
    test_name: str
    value: Decimal | None
    value_text: str | None
    unit: str | None
    result_type: str  # numeric | qualitative | range | bound | missing | unreadable
    reference_text: str | None
    reference_min: Decimal | None
    reference_max: Decimal | None
    reference_min_inclusive: bool = True
    reference_max_inclusive: bool = True
    reference_unit: str | None = None
    confidence: float = 1.0


@dataclass(frozen=True)
class ValidationOutcome:
    status: TestValidationStatus
    failure_type: TestFailureType | None
    code: str
    reason: str

    @property
    def needs_review(self) -> bool:
        return self.status != PASS


def _fmt(v: Decimal) -> str:
    """Plain notation without the storage scale (1.200000 -> 1.2, 200 -> 200)."""
    return format(v.normalize(), "f")


def _with_unit(v: Decimal, unit: str | None) -> str:
    return f"{_fmt(v)} {unit}" if unit else _fmt(v)


def _norm_qual(text: str | None) -> str:
    return re.sub(r"[\s\-]+", " ", (text or "").strip().lower())


def _qual_equivalent(a: str, b: str) -> bool:
    a, b = _norm_qual(a), _norm_qual(b)
    if not a or not b:
        return False
    return a == b or any(a in g and b in g for g in _QUAL_GROUPS)


def units_compatible(value_unit: str | None, reference_unit: str | None) -> bool:
    """Spelling-only comparison (mg/dl = mg/dL). A missing unit on either side is not a conflict."""
    if not value_unit or not reference_unit:
        return True
    return normalize_unit(value_unit) == normalize_unit(reference_unit)


def _check(v: Decimal, r: ValidationInput, unit: str | None, shown: str | None = None) -> ValidationOutcome:
    """``shown`` is the value as printed on the report (used in the reason); limits are printed normalised."""
    lo, hi = r.reference_min, r.reference_max
    cur = f"{shown} {unit}" if shown and unit else (shown or _with_unit(v, unit))
    if lo is not None and (v < lo or (v == lo and not r.reference_min_inclusive)):
        if v == lo:
            reason = (f"Current value {cur} equals the exclusive lower reference limit of "
                      f"{_with_unit(lo, unit)}; the report requires a value above it.")
        else:
            reason = f"Current value {cur} is below the lower reference limit of {_with_unit(lo, unit)}."
        return ValidationOutcome(FAIL, BELOW, BELOW_RANGE, reason)
    if hi is not None and (v > hi or (v == hi and not r.reference_max_inclusive)):
        if v == hi:
            reason = (f"Current value {cur} equals the exclusive upper reference limit of "
                      f"{_with_unit(hi, unit)}; the report requires a value below it.")
        else:
            reason = f"Current value {cur} exceeds the upper reference limit of {_with_unit(hi, unit)}."
        return ValidationOutcome(FAIL, ABOVE, ABOVE_RANGE, reason)
    return ValidationOutcome(PASS, None, WITHIN_RANGE, REASONS[WITHIN_RANGE])


def validate(r: ValidationInput, min_confidence: float) -> ValidationOutcome:
    """Validate one result. Order matters: missing data and doubtful reads are never compared."""
    has_numeric_ref = r.reference_min is not None or r.reference_max is not None

    if r.result_type == "unreadable":
        return ValidationOutcome(UNABLE, None, UNREADABLE_VALUE, REASONS[UNREADABLE_VALUE])

    if r.result_type == "missing" or (r.value is None and not (r.value_text or "").strip()):
        return ValidationOutcome(UNABLE, None, MISSING_VALUE, REASONS[MISSING_VALUE])

    if r.confidence < min_confidence:
        return ValidationOutcome(UNABLE, None, LOW_CONFIDENCE,
                                 f"Extraction confidence {r.confidence:.2f} is below the minimum of {min_confidence:.2f}; "
                                 "the value must be checked against the original report.")

    if r.result_type == "qualitative":
        if not r.reference_text:
            return ValidationOutcome(UNABLE, None, MISSING_REFERENCE, REASONS[MISSING_REFERENCE])
        if _qual_equivalent(r.value_text or "", r.reference_text):
            return ValidationOutcome(PASS, None, QUALITATIVE_MATCH,
                                     f"Qualitative result '{r.value_text}' matches the expected result '{r.reference_text}'.")
        return ValidationOutcome(UNABLE, None, QUALITATIVE_REVIEW,
                                 f"Qualitative result '{r.value_text}' differs from the expected result "
                                 f"'{r.reference_text}'; qualitative results are not scored as numeric failures "
                                 "and require review.")

    if not has_numeric_ref:
        if (r.reference_text or "").strip():
            return ValidationOutcome(UNABLE, None, UNUSABLE_REFERENCE,
                                     f"The printed reference '{r.reference_text.strip()}' could not be interpreted as a "
                                     "numeric interval; the value was not compared.")
        return ValidationOutcome(UNABLE, None, MISSING_REFERENCE, REASONS[MISSING_REFERENCE])

    if not units_compatible(r.unit, r.reference_unit):
        return ValidationOutcome(UNABLE, None, UNIT_MISMATCH,
                                 f"The result unit ({r.unit}) differs from the reference interval unit ({r.reference_unit}); "
                                 "no unit conversion is configured, so the values cannot be compared.")
    unit = r.unit or r.reference_unit

    if r.result_type == "range":
        m = re.fullmatch(rf"\s*(?P<a>{NUM})\s*[-–]\s*(?P<b>{NUM})\s*", r.value_text or "")
        a, b = (to_decimal(m.group("a")), to_decimal(m.group("b"))) if m else (None, None)
        if a is None or b is None or a > b:
            return ValidationOutcome(UNABLE, None, NON_NUMERIC,
                                     f"The result '{r.value_text}' cannot be read as a numeric range.")
        low, high = _check(a, r, unit), _check(b, r, unit)
        if low.status == PASS and high.status == PASS:
            return ValidationOutcome(PASS, None, RANGE_RESULT_WITHIN,
                                     f"The reported range {r.value_text} lies entirely within the supplied reference interval.")
        return ValidationOutcome(UNABLE, None, NON_NUMERIC,
                                 f"The result is reported as a range ({r.value_text}) that is not entirely within the "
                                 "reference interval; a single value is needed to classify it.")

    if r.result_type == "bound" or r.value is None:
        return ValidationOutcome(UNABLE, None, NON_NUMERIC,
                                 f"The result '{r.value_text}' is not an exact numeric value and cannot be compared safely.")

    printed = (r.value_text or "").strip()
    return _check(r.value, r, unit, printed if to_decimal(printed) == r.value else None)
