"""Medical data-quality checks (deterministic, no LLM).

Identifies medical evidence that cannot be relied on as read, so that a person checks it against the
original before anyone uses it:

* documents: no medical document, no readable result, pages without text, pages read with low OCR
  confidence, reports whose printed page numbering shows pages that are not present;
* results: unreadable or low-confidence values, missing values, incompatible units, missing or
  uninterpretable reference intervals, results that cannot be compared automatically;
* requirements: tests that the product's *configured* requirement list asks for and that are absent.
  Without a configured list nothing is reported as missing - requirements are never assumed.

Every issue keeps its source document and page and is routed to manual review. Nothing here corrects
a value, infers a missing one, diagnoses anything, or makes an eligibility decision.
"""
from __future__ import annotations

import re
from collections import Counter
from dataclasses import dataclass, field
from typing import Any

from app.medical import validation as v
from app.medical.extraction import KNOWN_TESTS
from app.models.enums import DataQualityIssueType as T
from app.models.enums import DataQualityStatus, Severity

SEVERITY: dict[T, Severity] = {
    T.NO_MEDICAL_DOCUMENT: Severity.HIGH,
    T.NO_RESULTS_EXTRACTED: Severity.MEDIUM,
    T.UNREADABLE_PAGE: Severity.MEDIUM,
    T.LOW_OCR_CONFIDENCE_PAGE: Severity.MEDIUM,
    T.INCOMPLETE_REPORT: Severity.MEDIUM,
    T.REQUIRED_TEST_MISSING: Severity.MEDIUM,
    T.UNREADABLE_VALUE: Severity.HIGH,
    T.LOW_CONFIDENCE_VALUE: Severity.MEDIUM,
    T.MISSING_VALUE: Severity.MEDIUM,
    T.INCOMPATIBLE_UNIT: Severity.MEDIUM,
    T.MISSING_REFERENCE: Severity.LOW,
    T.NON_NUMERIC_RESULT: Severity.LOW,
    T.QUALITATIVE_REVIEW: Severity.LOW,
}
# Validation cause -> data-quality issue. PASS and FAIL outcomes are not data-quality issues.
_FROM_VALIDATION: dict[str, T] = {
    v.UNREADABLE_VALUE: T.UNREADABLE_VALUE,
    v.LOW_CONFIDENCE: T.LOW_CONFIDENCE_VALUE,
    v.MISSING_VALUE: T.MISSING_VALUE,
    v.UNIT_MISMATCH: T.INCOMPATIBLE_UNIT,
    v.MISSING_REFERENCE: T.MISSING_REFERENCE,
    v.UNUSABLE_REFERENCE: T.MISSING_REFERENCE,
    v.NON_NUMERIC: T.NON_NUMERIC_RESULT,
    v.QUALITATIVE_REVIEW: T.QUALITATIVE_REVIEW,
}
_NO_VALUE = {"missing", "unreadable"}
# "Page 2 of 4", "Page No. 2 / 4", "Page: 2 of 4"
_PAGE_NO = re.compile(r"\bpage\s*(?:no\.?\s*)?:?\s*(\d{1,3})\s*(?:of|/)\s*(\d{1,3})\b", re.IGNORECASE)
ECG_REQUIREMENT = "ecg"


@dataclass(frozen=True)
class PageInfo:
    page: int
    text: str
    source: str | None = None  # text_layer | ocr | azure | none
    confidence: float | None = None


@dataclass
class DocumentInfo:
    id: str
    filename: str
    medical: bool  # recognised as (or containing) a medical report
    pages: list[PageInfo] = field(default_factory=list)
    unreadable_pages: list[int] = field(default_factory=list)
    non_medical_pages: list[int] = field(default_factory=list)
    tests_found: int = 0
    ecg_entries: int = 0


@dataclass(frozen=True)
class ResultInfo:
    key: str  # the result's dedupe key (stable within an assessment)
    test_code: str
    test_name: str
    result_type: str
    validation_code: str | None
    document_id: str | None = None
    page: int | None = None
    value_text: str | None = None
    unit: str | None = None
    reference_unit: str | None = None
    reference_text: str | None = None
    confidence: float = 1.0
    id: str | None = None


@dataclass
class Issue:
    issue_type: T
    message: str
    document_id: str | None = None
    page: int | None = None
    test_result_id: str | None = None
    test_code: str | None = None
    test_name: str | None = None
    details: dict[str, Any] = field(default_factory=dict)
    scope: str = "-"  # distinguishes issues of the same type on the same page

    @property
    def severity(self) -> Severity:
        return SEVERITY[self.issue_type]

    @property
    def dedupe_key(self) -> str:
        return f"{self.issue_type.value}:{self.document_id or '-'}:{self.page or '-'}:{self.scope}"[:200]


@dataclass
class QualityReport:
    status: DataQualityStatus
    issues: list[Issue]
    requirements: dict[str, Any]

    @property
    def by_severity(self) -> dict[str, int]:
        return dict(Counter(i.severity.value for i in self.issues))

    @property
    def by_type(self) -> dict[str, int]:
        return dict(Counter(i.issue_type.value for i in self.issues))


def requirement_name(code: str) -> str:
    if code == ECG_REQUIREMENT:
        return "ECG"
    return KNOWN_TESTS[code][0] if code in KNOWN_TESTS else code


def _pct(x: float) -> str:
    return f"{x:.0%}"


# ---------------------------------------------------------------- documents
def _document_issues(d: DocumentInfo, min_confidence: float) -> list[Issue]:
    out: list[Issue] = []
    for p in d.unreadable_pages:
        out.append(Issue(T.UNREADABLE_PAGE, document_id=d.id, page=p,
                         message=(f"Page {p} of {d.filename} has no readable text (for example a scanned form or a photograph). "
                                  "Any medical information on it was not extracted; it needs OCR or a manual check.")))
    skip = set(d.unreadable_pages) | set(d.non_medical_pages)
    for p in d.pages:
        if p.page in skip or p.source in (None, "none", "text_layer") or p.confidence is None:
            continue
        if p.confidence < min_confidence:
            out.append(Issue(T.LOW_OCR_CONFIDENCE_PAGE, document_id=d.id, page=p.page,
                             details={"confidence": round(p.confidence, 3), "threshold": min_confidence},
                             message=(f"Page {p.page} of {d.filename} was read by OCR with low confidence "
                                      f"({_pct(p.confidence)}; minimum {_pct(min_confidence)}). Values from this page must "
                                      "be checked against the original.")))

    # Printed page numbering: "Page 1 of 3" and "Page 3 of 3" without "Page 2 of 3" means a page is
    # missing from the submission. Sequences are grouped by their printed total, so several reports
    # bundled into one PDF are checked independently.
    seen: dict[int, set[int]] = {}
    for p in d.pages:
        if p.page in skip:
            continue
        if m := _PAGE_NO.search(p.text or ""):
            x, total = int(m.group(1)), int(m.group(2))
            if 1 <= x <= total <= 300:
                seen.setdefault(total, set()).add(x)
    for total, numbers in sorted(seen.items()):
        missing = sorted(set(range(1, total + 1)) - numbers)
        if total < 2 or not missing:
            continue
        msg = (f"{d.filename}: the report's page numbering shows {total} pages, but page "
               f"{', '.join(str(n) for n in missing)} of {total} was not found in the readable text.")
        if d.unreadable_pages:
            msg += f" {len(d.unreadable_pages)} page(s) of this file had no readable text and may be the missing page(s)."
        else:
            msg += " The submitted report appears to be incomplete."
        out.append(Issue(T.INCOMPLETE_REPORT, document_id=d.id, scope=f"of{total}", message=msg,
                         details={"printed_total": total, "pages_found": sorted(numbers), "missing_page_numbers": missing}))

    if d.tests_found == 0 and d.ecg_entries == 0:
        out.append(Issue(T.NO_RESULTS_EXTRACTED, document_id=d.id,
                         message=f"No test result or ECG finding could be read from {d.filename}."))
    return out


# ---------------------------------------------------------------- results
def _result_message(t: T, r: ResultInfo) -> str:
    name = r.test_name
    where = f"page {r.page}" if r.page else "the original document"
    if t == T.UNREADABLE_VALUE:
        return (f"{name}: the printed value '{r.value_text}' could not be read reliably (possible OCR error). "
                f"It was not corrected or guessed; check it on {where}.")
    if t == T.LOW_CONFIDENCE_VALUE:
        return f"{name}: the value was extracted with low confidence ({_pct(r.confidence)}); confirm it on {where}."
    if t == T.MISSING_VALUE:
        return f"{name}: the test is listed on the report but no result value is printed."
    if t == T.INCOMPATIBLE_UNIT:
        return (f"{name}: the result unit ({r.unit}) differs from the reference interval unit ({r.reference_unit}); "
                "the value was not converted or compared.")
    if t == T.MISSING_REFERENCE:
        if r.validation_code == v.UNUSABLE_REFERENCE:
            return f"{name}: the printed reference '{r.reference_text}' could not be interpreted as a numeric interval."
        return f"{name}: no reference interval is printed, so the value could not be validated."
    if t == T.NON_NUMERIC_RESULT:
        return f"{name}: the result '{r.value_text}' is not a single exact number and could not be compared automatically."
    return f"{name}: the qualitative result '{r.value_text}' differs from the printed expected result and needs review."


def _result_issues(results: list[ResultInfo]) -> list[Issue]:
    out = []
    for r in results:
        t = _FROM_VALIDATION.get(r.validation_code or "")
        if t is None:
            continue
        details: dict[str, Any] = {"validation_code": r.validation_code}
        if t == T.LOW_CONFIDENCE_VALUE:
            details["confidence"] = round(r.confidence, 3)
        out.append(Issue(t, _result_message(t, r), document_id=r.document_id, page=r.page, test_result_id=r.id,
                         test_code=r.test_code, test_name=r.test_name, scope=r.key, details=details))
    return out


# ---------------------------------------------------------------- configured requirements
def _requirements(results: list[ResultInfo], ecg_entries: int, required: list[str] | None,
                  version: int | None, source: str | None) -> tuple[dict[str, Any], list[Issue]]:
    if required is None:
        return {"configured": False,
                "message": ("No required medical test list is configured for this product, so missing tests "
                            "cannot be determined.")}, []
    present, without_value, missing = [], [], []
    for code in required:
        if code == ECG_REQUIREMENT:
            (present if ecg_entries else missing).append(code)
            continue
        rows = [r for r in results if r.test_code == code]
        if not rows:
            missing.append(code)
        elif all(r.result_type in _NO_VALUE for r in rows):
            without_value.append(code)  # the row itself already carries a MISSING/UNREADABLE_VALUE issue
        else:
            present.append(code)
    issues = [Issue(T.REQUIRED_TEST_MISSING, scope=code, test_code=code, test_name=requirement_name(code),
                    details={"requirements_version": version},
                    message=(f"{requirement_name(code)} is required by the product's configured medical requirements "
                             f"(version {version}) but is not present in the submitted documents."))
              for code in missing]
    return {"configured": True, "version": version, "source": source, "required": list(required),
            "present": present, "present_without_value": without_value, "missing": missing}, issues


# ---------------------------------------------------------------- report
def assess(documents: list[DocumentInfo], results: list[ResultInfo], *, min_confidence: float,
           required_tests: list[str] | None = None, requirements_version: int | None = None,
           requirements_source: str | None = None) -> QualityReport:
    issues: list[Issue] = []
    medical = [d for d in documents if d.medical]
    if not medical:
        issues.append(Issue(T.NO_MEDICAL_DOCUMENT,
                            message=("None of the processed documents was recognised as a medical report, so no "
                                     "medical information could be read.")))
    for d in medical:
        issues.extend(_document_issues(d, min_confidence))
    issues.extend(_result_issues(results))
    ecg_entries = sum(d.ecg_entries for d in medical)
    requirements, req_issues = _requirements(results, ecg_entries, required_tests, requirements_version, requirements_source)
    issues.extend(req_issues)

    usable = [r for r in results if r.result_type not in _NO_VALUE]
    if not medical or (not usable and not ecg_entries):
        status = DataQualityStatus.INSUFFICIENT_DATA
    elif any(i.severity in (Severity.MEDIUM, Severity.HIGH) for i in issues):
        status = DataQualityStatus.MANUAL_REVIEW_REQUIRED
    else:
        status = DataQualityStatus.ACCEPTABLE
    return QualityReport(status, issues, requirements)
