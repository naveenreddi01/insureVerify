"""Phase 4 - medical data quality: OCR confidence, unreadable values and pages, incompatible units,
incomplete reports, missing (required) results, source references and routing to manual review.

Uses only synthetic data: ``synthetic_medical_combined.pdf`` and ``synthetic_lab_report_incomplete.pdf``
from ``sample_documents/generate.py``, plus in-memory inputs for the pure checks.
"""
from __future__ import annotations

import sys
import uuid

import pytest

from app.database.session import SessionLocal
from app.medical import data_quality as dq
from app.medical import validation as v
from app.medical.extraction import parse_cells, to_decimal
from app.medical.validation import ValidationInput, validate
from app.models import InsuranceProduct, User
from app.models.enums import DataQualityIssueType as T
from app.models.enums import DataQualityStatus as S
from app.models.enums import InsuranceCategory, Severity, UserRole
from tests.conftest import SAMPLES, as_user

UW = as_user("underwriter@test.dev")
ANALYST = as_user("analyst@test.dev")
MIN = 0.6


def _doc(pages: list[str] | None = None, *, meta: list[tuple[str, float]] | None = None, medical: bool = True,
         unreadable: list[int] | None = None, tests: int = 3, ecg: int = 0, doc_id: str = "d1") -> dq.DocumentInfo:
    pages = pages or ["Serum Creatinine 0.9"]
    meta = meta or [("text_layer", 1.0)] * len(pages)
    return dq.DocumentInfo(doc_id, "report.pdf", medical,
                           [dq.PageInfo(i, t, s, c) for i, (t, (s, c)) in enumerate(zip(pages, meta), start=1)],
                           unreadable_pages=unreadable or [], tests_found=tests, ecg_entries=ecg)


def _res(code: str = "creatinine", vcode: str | None = v.WITHIN_RANGE, rtype: str = "numeric", **kw) -> dq.ResultInfo:
    return dq.ResultInfo(key=f"d1:1:{code}:1", test_code=code, test_name=kw.pop("name", code.title()), result_type=rtype,
                         validation_code=vcode, document_id="d1", page=kw.pop("page", 1), **kw)


def _types(report: dq.QualityReport) -> list[T]:
    return [i.issue_type for i in report.issues]


# ---------------------------------------------------------------- OCR confidence and unreadable pages
def test_low_ocr_confidence_page_is_flagged_with_page_and_threshold():
    r = dq.assess([_doc(["text one", "text two"], meta=[("ocr", 0.42), ("ocr", 0.91)])], [_res()], min_confidence=MIN)
    issue = next(i for i in r.issues if i.issue_type == T.LOW_OCR_CONFIDENCE_PAGE)
    assert (issue.document_id, issue.page, issue.severity) == ("d1", 1, Severity.MEDIUM)
    assert issue.details == {"confidence": 0.42, "threshold": MIN}
    assert "42%" in issue.message and "60%" in issue.message
    assert _types(r).count(T.LOW_OCR_CONFIDENCE_PAGE) == 1
    assert r.status == S.MANUAL_REVIEW_REQUIRED


def test_text_layer_pages_are_not_flagged_for_ocr_confidence():
    r = dq.assess([_doc(["a", "b"], meta=[("text_layer", 1.0), ("text_layer", 1.0)])], [_res()], min_confidence=MIN)
    assert T.LOW_OCR_CONFIDENCE_PAGE not in _types(r)
    assert r.status == S.ACCEPTABLE


def test_unreadable_page_is_reported_with_source():
    r = dq.assess([_doc(["", "Serum Creatinine 0.9"], unreadable=[1])], [_res(page=2)], min_confidence=MIN)
    issue = next(i for i in r.issues if i.issue_type == T.UNREADABLE_PAGE)
    assert (issue.document_id, issue.page) == ("d1", 1)
    assert "not extracted" in issue.message
    assert r.status == S.MANUAL_REVIEW_REQUIRED


# ---------------------------------------------------------------- unreadable values (never corrected)
@pytest.mark.parametrize("cell", ["1O.4", "0.9?", "12.3.4", "l.2", "4.S"])
def test_unreadable_value_is_kept_as_printed(cell):
    t = parse_cells(f"Serum Creatinine    {cell}    mg/dl    0.2 - 1.2")
    assert t is not None and t.result_type == "unreadable"
    assert t.value is None and t.value_text == cell  # never corrected or guessed
    assert (t.reference_min, t.reference_max) == (to_decimal("0.2"), to_decimal("1.2"))
    out = validate(ValidationInput(t.test_name, t.value, t.value_text, t.unit, t.result_type, t.reference_text,
                                   t.reference_min, t.reference_max), MIN)
    assert (out.status.value, out.code) == ("UNABLE_TO_VALIDATE", v.UNREADABLE_VALUE)


@pytest.mark.parametrize("cell,expected", [("1,50,000", "150000"), ("1,234.5", "1234.5"), ("0.94", "0.94")])
def test_grouped_and_plain_numbers_are_read_not_flagged(cell, expected):
    t = parse_cells(f"Platelet Count    {cell}    /cumm    1,50,000 - 4,50,000")
    assert t.result_type == "numeric" and t.value == to_decimal(expected)
    assert (t.reference_min, t.reference_max) == (150000, 450000)


def test_garbled_cells_without_a_recognisable_test_row_are_ignored():
    assert parse_cells("Some Unknown Test    3.l") is None  # no unit/interval and not a known test


def test_unusable_printed_reference_is_not_called_missing():
    out = validate(ValidationInput("X", to_decimal("5"), "5", "mg/dl", "numeric", "See note 3", None, None), MIN)
    assert out.code == v.UNUSABLE_REFERENCE and "See note 3" in out.reason


# ---------------------------------------------------------------- result-level issues
@pytest.mark.parametrize("vcode,itype,severity", [
    (v.UNREADABLE_VALUE, T.UNREADABLE_VALUE, Severity.HIGH),
    (v.LOW_CONFIDENCE, T.LOW_CONFIDENCE_VALUE, Severity.MEDIUM),
    (v.MISSING_VALUE, T.MISSING_VALUE, Severity.MEDIUM),
    (v.UNIT_MISMATCH, T.INCOMPATIBLE_UNIT, Severity.MEDIUM),
    (v.MISSING_REFERENCE, T.MISSING_REFERENCE, Severity.LOW),
    (v.UNUSABLE_REFERENCE, T.MISSING_REFERENCE, Severity.LOW),
    (v.NON_NUMERIC, T.NON_NUMERIC_RESULT, Severity.LOW),
    (v.QUALITATIVE_REVIEW, T.QUALITATIVE_REVIEW, Severity.LOW),
])
def test_uncertain_results_become_issues_with_source(vcode, itype, severity):
    r = dq.assess([_doc()], [_res(vcode=vcode, value_text="x", unit="mmol/L", reference_unit="mg/dl", page=3)],
                  min_confidence=MIN)
    [issue] = r.issues
    assert (issue.issue_type, issue.severity, issue.document_id, issue.page) == (itype, severity, "d1", 3)
    assert issue.details["validation_code"] == vcode


@pytest.mark.parametrize("vcode", [v.WITHIN_RANGE, v.BELOW_RANGE, v.ABOVE_RANGE, v.QUALITATIVE_MATCH])
def test_pass_and_fail_results_are_not_data_quality_issues(vcode):
    assert dq.assess([_doc()], [_res(vcode=vcode)], min_confidence=MIN).issues == []


def test_incompatible_unit_message_names_both_units():
    r = dq.assess([_doc()], [_res(vcode=v.UNIT_MISMATCH, unit="mmol/L", reference_unit="mg/dl")], min_confidence=MIN)
    assert "mmol/L" in r.issues[0].message and "mg/dl" in r.issues[0].message and "not converted" in r.issues[0].message


# ---------------------------------------------------------------- incomplete reports
def test_page_numbering_gap_marks_report_incomplete():
    r = dq.assess([_doc(["Page 1 of 3", "Page 3 of 3"])], [_res()], min_confidence=MIN)
    issue = next(i for i in r.issues if i.issue_type == T.INCOMPLETE_REPORT)
    assert issue.details["missing_page_numbers"] == [2] and issue.details["printed_total"] == 3
    assert "page 2 of 3" in issue.message


def test_unreadable_pages_are_mentioned_as_possible_missing_pages():
    r = dq.assess([_doc(["Page 1 of 2", ""], unreadable=[2])], [_res()], min_confidence=MIN)
    issue = next(i for i in r.issues if i.issue_type == T.INCOMPLETE_REPORT)
    assert "may be the missing page" in issue.message


@pytest.mark.parametrize("pages", [["Page 1 of 2", "Page 2 of 2"], ["Page 1 of 2", "Page 2 of 2", "Page 1 of 1"],
                                   ["Page No. 1 / 1"], ["no numbering at all"]])
def test_complete_or_unnumbered_reports_are_not_flagged(pages):
    r = dq.assess([_doc(pages)], [_res()], min_confidence=MIN)
    assert T.INCOMPLETE_REPORT not in _types(r)


def test_medical_document_without_any_result():
    r = dq.assess([_doc(["Some readable text"], tests=0)], [], min_confidence=MIN)
    assert T.NO_RESULTS_EXTRACTED in _types(r)
    assert r.status == S.INSUFFICIENT_DATA


def test_no_medical_document_is_insufficient_data():
    r = dq.assess([_doc(medical=False)], [], min_confidence=MIN)
    assert _types(r) == [T.NO_MEDICAL_DOCUMENT] and r.status == S.INSUFFICIENT_DATA


def test_only_missing_values_is_insufficient_data():
    r = dq.assess([_doc()], [_res(vcode=v.MISSING_VALUE, rtype="missing")], min_confidence=MIN)
    assert r.status == S.INSUFFICIENT_DATA


def test_low_severity_issues_alone_are_acceptable():
    r = dq.assess([_doc()], [_res(), _res("bmi", vcode=v.MISSING_REFERENCE)], min_confidence=MIN)
    assert r.status == S.ACCEPTABLE and _types(r) == [T.MISSING_REFERENCE]


# ---------------------------------------------------------------- missing test results (configured only)
def test_missing_tests_are_not_assumed_without_configuration():
    r = dq.assess([_doc()], [_res()], min_confidence=MIN, required_tests=None)
    assert r.requirements["configured"] is False
    assert T.REQUIRED_TEST_MISSING not in _types(r)


def test_configured_required_tests_are_checked():
    results = [_res(), _res("hba1c", vcode=v.MISSING_VALUE, rtype="missing")]
    r = dq.assess([_doc(ecg=0)], results, min_confidence=MIN, required_tests=["creatinine", "hba1c", "hdl", "ecg"],
                  requirements_version=2, requirements_source="Synthetic test manual")
    req = r.requirements
    assert req | {} == {"configured": True, "version": 2, "source": "Synthetic test manual",
                        "required": ["creatinine", "hba1c", "hdl", "ecg"], "present": ["creatinine"],
                        "present_without_value": ["hba1c"], "missing": ["hdl", "ecg"]}
    missing = [i for i in r.issues if i.issue_type == T.REQUIRED_TEST_MISSING]
    assert [i.test_code for i in missing] == ["hdl", "ecg"]
    assert "HDL Cholesterol" in missing[0].message and "version 2" in missing[0].message
    assert r.status == S.MANUAL_REVIEW_REQUIRED


def test_issue_keys_are_unique():
    results = [_res("a", vcode=v.MISSING_VALUE), _res("b", vcode=v.MISSING_VALUE), _res("c", vcode=v.UNIT_MISMATCH)]
    r = dq.assess([_doc(["Page 1 of 3", ""], meta=[("ocr", 0.3), ("none", 0.0)], unreadable=[2])], results,
                  min_confidence=MIN, required_tests=["x", "y"], requirements_version=1)
    keys = [i.dedupe_key for i in r.issues]
    assert len(keys) == len(set(keys))


# ---------------------------------------------------------------- API, synthetic PDFs
def _pdf(tmp_path_factory, name: str) -> bytes:
    sys.path.insert(0, str(SAMPLES))
    import generate  # type: ignore

    pages = None if name == "combined" else generate.INCOMPLETE_LAB_PAGES
    return generate.build_medical(tmp_path_factory.mktemp("dq") / f"{name}.pdf", pages).read_bytes()


@pytest.fixture(scope="module")
def combined_pdf(tmp_path_factory) -> bytes:
    return _pdf(tmp_path_factory, "combined")


@pytest.fixture(scope="module")
def incomplete_pdf(tmp_path_factory) -> bytes:
    return _pdf(tmp_path_factory, "incomplete")


def _assess(client, data: bytes, *, product: str = "TERM-LIFE-DEMO", document_type: str | None = None,
            filename: str = "report.pdf") -> dict:
    app = client.post("/api/v1/applicants", headers=UW, json={
        "customer": {"full_name": f"Dq {uuid.uuid4().hex[:6]}"}, "product_code": product}).json()
    form = {"application_id": app["id"]} | ({"document_type": document_type} if document_type else {})
    up = client.post("/api/v1/medical/documents/upload", headers=UW, data=form,
                     files=[("files", (filename, data, "application/pdf"))])
    assert up.status_code == 201, up.text
    r = client.post("/api/v1/medical/assessments", headers=UW, json={"application_id": app["id"]})
    assert r.status_code == 201, r.text
    return r.json()


def _issues(client, aid: str, **params) -> list[dict]:
    r = client.get(f"/api/v1/medical/assessments/{aid}/data-quality/issues", headers=UW,
                   params={"page_size": 500, **params})
    assert r.status_code == 200, r.text
    return r.json()["items"]


def test_incomplete_synthetic_lab_report_end_to_end(client, incomplete_pdf):
    a = _assess(client, incomplete_pdf, document_type="lab_report", filename="lab.pdf")
    assert a["stages"]["data_quality"]["status"] == "completed"
    assert a["data_quality_status"] == "MANUAL_REVIEW_REQUIRED"
    issues = _issues(client, a["id"])
    by_type = {i["issue_type"]: i for i in issues}
    assert set(by_type) == {"UNREADABLE_VALUE", "MISSING_VALUE", "INCOMPLETE_REPORT"}
    assert issues[0]["issue_type"] == "UNREADABLE_VALUE" and issues[0]["severity"] == "high"  # most severe first
    assert by_type["INCOMPLETE_REPORT"]["details"]["missing_page_numbers"] == [2]
    assert (by_type["UNREADABLE_VALUE"]["page"], by_type["UNREADABLE_VALUE"]["test_code"]) == (1, "creatinine")
    assert (by_type["MISSING_VALUE"]["page"], by_type["MISSING_VALUE"]["test_code"]) == (2, "hba1c")
    assert all(i["document_id"] and i["review_status"] == "pending" for i in issues)

    rows = {r["test_code"]: r for r in client.get(f"/api/v1/medical/assessments/{a['id']}/test-results", headers=UW)
            .json()["items"]}
    cr = rows["creatinine"]
    assert (cr["value_text"], cr["value"], cr["result_type"]) == ("1O.4", None, "unreadable")
    assert (cr["validation_status"], cr["validation_code"], cr["review_status"]) == ("UNABLE_TO_VALIDATE", "UNREADABLE_VALUE", "pending")
    assert by_type["UNREADABLE_VALUE"]["test_result_id"] == cr["id"]
    assert rows["platelet_count"]["validation_status"] == "PASS"


def test_combined_synthetic_pack_issues_keep_sources(client, combined_pdf):
    a = _assess(client, combined_pdf)
    issues = _issues(client, a["id"])
    types = [i["issue_type"] for i in issues]
    assert types.count("UNREADABLE_PAGE") == 1 and types.count("INCOMPATIBLE_UNIT") == 1 and types.count("MISSING_VALUE") == 1
    assert "INCOMPLETE_REPORT" not in types and "UNREADABLE_VALUE" not in types
    page1 = next(i for i in issues if i["issue_type"] == "UNREADABLE_PAGE")
    assert page1["page"] == 1
    unit = next(i for i in issues if i["issue_type"] == "INCOMPATIBLE_UNIT")
    assert (unit["test_code"], unit["page"]) == ("fasting_blood_sugar", 5)
    # every UNABLE_TO_VALIDATE result has exactly one data-quality issue pointing at it
    unable = client.get(f"/api/v1/medical/assessments/{a['id']}/test-results", headers=UW,
                        params={"status": "UNABLE_TO_VALIDATE", "page_size": 500}).json()["items"]
    assert sorted(r["id"] for r in unable) == sorted(i["test_result_id"] for i in issues if i["test_result_id"])
    assert all(i["document_id"] for i in issues)

    s = client.get(f"/api/v1/medical/assessments/{a['id']}/data-quality", headers=UW).json()
    assert s["status"] == "MANUAL_REVIEW_REQUIRED" and s["total_issues"] == len(issues) == s["pending_review"]
    assert s["high"] + s["medium"] + s["low"] == len(issues)
    assert s["requirements"]["configured"] is False
    assert s["min_ocr_confidence"] == 0.6
    assert a["data_quality"]["total_issues"] == len(issues)


def test_issue_filters(client, combined_pdf):
    a = _assess(client, combined_pdf)
    low = _issues(client, a["id"], severity="low")
    assert low and all(i["severity"] == "low" for i in low)
    assert [i["issue_type"] for i in _issues(client, a["id"], type="UNREADABLE_PAGE")] == ["UNREADABLE_PAGE"]
    assert all(i["page"] == 5 for i in _issues(client, a["id"], document_page=5))


def test_rerun_does_not_duplicate_and_keeps_reviewed_issues(client, combined_pdf):
    from app.models import ClaimDocument, MedicalAssessment, MedicalDataQualityIssue
    from app.models.enums import ReviewStatus
    from app.services.medical import MedicalService

    a = _assess(client, combined_pdf)
    before = _issues(client, a["id"])
    again = client.post("/api/v1/medical/assessments", headers=UW, json={"application_id": a["application_id"]})
    assert again.status_code == 200 and again.json()["id"] == a["id"]

    db = SessionLocal()
    try:
        reviewed = db.get(MedicalDataQualityIssue, uuid.UUID(before[0]["id"]))
        reviewed.review_status = ReviewStatus.CONFIRMED
        db.commit()
        assessment = db.get(MedicalAssessment, uuid.UUID(a["id"]))
        docs = db.query(ClaimDocument).filter(ClaimDocument.application_id == assessment.application_id).all()
        MedicalService(db).assess_data_quality(assessment, assessment.application, docs)  # direct re-run
        db.commit()
    finally:
        db.close()
    after = _issues(client, a["id"])
    assert sorted(i["id"] for i in after) == sorted(i["id"] for i in before)
    assert next(i for i in after if i["id"] == before[0]["id"])["review_status"] == "confirmed"


def test_no_medical_document_gives_insufficient_data(client):
    bill = (SAMPLES / "health_hospital_bill.pdf").read_bytes()
    a = _assess(client, bill, document_type="hospital_bill", filename="bill.pdf")
    assert a["data_quality_status"] == "INSUFFICIENT_DATA"
    assert [i["issue_type"] for i in _issues(client, a["id"])] == ["NO_MEDICAL_DOCUMENT"]


def test_data_quality_is_restricted_to_medical_readers(client, combined_pdf):
    a = _assess(client, combined_pdf)
    for path in ("data-quality", "data-quality/issues"):
        assert client.get(f"/api/v1/medical/assessments/{a['id']}/{path}", headers=ANALYST).status_code == 403


def test_data_quality_does_not_change_values_or_decide_eligibility(client, incomplete_pdf):
    a = _assess(client, incomplete_pdf, document_type="lab_report")
    app = client.get(f"/api/v1/applicants/{a['application_id']}", headers=UW).json()
    assert app["status"] == "assessed"  # data quality routes to review; it never rejects or declines
    from app.models import AuditLog

    db = SessionLocal()
    try:
        entries = [e.data for e in db.query(AuditLog).filter(AuditLog.action == "medical_data_quality_finished").all()
                   if (e.data or {}).get("assessment_id") == a["id"]]
    finally:
        db.close()
    assert len(entries) == 1 and entries[0]["issues"] == 3
    assert "1O.4" not in str(entries)  # counts only, no medical values in the audit log


# ---------------------------------------------------------------- configured requirements (API)
@pytest.fixture
def product_and_admin():
    db = SessionLocal()
    code = f"DQ-{uuid.uuid4().hex[:6].upper()}"
    db.add(InsuranceProduct(code=code, name="Synthetic DQ product", category=InsuranceCategory.LIFE))
    if db.query(User).filter(User.email == "admin@test.dev").first() is None:
        db.add(User(email="admin@test.dev", display_name="Admin", role=UserRole.ADMIN))
    db.commit()
    db.close()
    return code, as_user("admin@test.dev")


def test_required_tests_configuration_and_missing_tests(client, incomplete_pdf, product_and_admin):
    code, admin = product_and_admin
    body = {"required_tests": ["Creatinine", "hba1c", "fasting_blood_sugar", "urine_albumin", "ecg"],
            "source": "Synthetic underwriting manual, section 2 (test data)"}
    assert client.put(f"/api/v1/insurance-products/{code}/medical-requirements", headers=UW, json=body).status_code == 403
    assert client.put(f"/api/v1/insurance-products/{code}/medical-requirements", headers=admin,
                      json={**body, "required_tests": ["bad code!"]}).status_code == 422
    r = client.put(f"/api/v1/insurance-products/{code}/medical-requirements", headers=admin, json=body)
    assert r.status_code == 200, r.text
    assert r.json()["medical_requirements"]["version"] == 1
    assert r.json()["medical_requirements"]["required_tests"][0] == "creatinine"  # normalised

    a = _assess(client, incomplete_pdf, product=code, document_type="lab_report")
    req = client.get(f"/api/v1/medical/assessments/{a['id']}/data-quality", headers=UW).json()["requirements"]
    assert req["configured"] is True and req["version"] == 1
    assert req["present"] == ["fasting_blood_sugar"]
    assert req["present_without_value"] == ["creatinine", "hba1c"]  # unreadable / not reported
    assert req["missing"] == ["urine_albumin", "ecg"]
    missing = [i for i in _issues(client, a["id"], type="REQUIRED_TEST_MISSING")]
    assert sorted(i["test_code"] for i in missing) == ["ecg", "urine_albumin"]
    assert all(i["document_id"] is None for i in missing)

    # a new requirements version is a new input: the same documents are assessed again as a new version
    body2 = {"required_tests": ["fasting_blood_sugar"], "source": "Synthetic manual, revision 2"}
    assert client.put(f"/api/v1/insurance-products/{code}/medical-requirements", headers=admin, json=body2).json()[
        "medical_requirements"]["version"] == 2
    b = client.post("/api/v1/medical/assessments", headers=UW, json={"application_id": a["application_id"]})
    assert b.status_code == 201 and b.json()["version"] == 2
    assert b.json()["data_quality"]["requirements"]["missing"] == []

    # removing the configuration: missing tests are no longer determined
    r = client.put(f"/api/v1/insurance-products/{code}/medical-requirements", headers=admin,
                   json={"required_tests": None, "source": "Requirements withdrawn for review"})
    assert r.json()["medical_requirements"]["version"] == 3 and r.json()["medical_requirements"]["required_tests"] is None
    c = client.post("/api/v1/medical/assessments", headers=UW, json={"application_id": a["application_id"]}).json()
    assert c["data_quality"]["requirements"]["configured"] is False
