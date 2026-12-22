"""Phase 3: deterministic reference-range validation, failure registration and idempotency.
All data is synthetic."""
from __future__ import annotations

import sys
import uuid
from decimal import Decimal

import pytest

from app.medical.extraction import parse_lab_line
from app.medical.validation import ValidationInput, validate
from tests.conftest import SAMPLES, as_user

UW, ANALYST = as_user("underwriter@test.dev"), as_user("analyst@test.dev")
MIN_CONF = 0.6


def _in(value, lo="0.2", hi="1.2", *, unit="mg/dL", lo_inc=True, hi_inc=True, ref_unit=None, result_type="numeric",
        value_text=None, reference_text="0.2 - 1.2", conf=0.9) -> ValidationInput:
    v = None if value is None else Decimal(value)
    return ValidationInput("Serum Creatinine", v, value_text if value_text is not None else value, unit, result_type,
                           reference_text, None if lo is None else Decimal(lo), None if hi is None else Decimal(hi),
                           lo_inc, hi_inc, ref_unit, conf)


# ---------------------------------------------------------------- 1-6: numeric outcomes and boundaries
def test_within_range_is_pass_creatinine_example():
    out = validate(_in("0.94"), MIN_CONF)
    assert (out.status, out.failure_type) == ("PASS", None)
    assert out.reason == "Current value is within the supplied reference interval."


def test_equal_to_minimum_is_pass():
    assert validate(_in("0.2"), MIN_CONF).status == "PASS"


def test_equal_to_maximum_is_pass():
    assert validate(_in("1.2"), MIN_CONF).status == "PASS"


def test_below_minimum_reason():
    out = validate(_in("0.1"), MIN_CONF)
    assert (out.status, out.failure_type) == ("FAIL", "BELOW_REFERENCE_RANGE")
    assert out.reason == "Current value 0.1 mg/dL is below the lower reference limit of 0.2 mg/dL."


def test_above_maximum_reason_matches_spec():
    out = validate(_in("1.5"), MIN_CONF)
    assert (out.status, out.failure_type) == ("FAIL", "ABOVE_REFERENCE_RANGE")
    assert out.reason == "Current value 1.5 mg/dL exceeds the upper reference limit of 1.2 mg/dL."


@pytest.mark.parametrize("value,lo,hi,lo_inc,hi_inc,expected", [
    ("200", None, "200", True, False, ("FAIL", "ABOVE_REFERENCE_RANGE")),   # "<200": 200 is outside
    ("199.9", None, "200", True, False, ("PASS", None)),
    ("200", None, "200", True, True, ("PASS", None)),                      # "<=200" / "up to 200"
    ("40", "40", None, False, True, ("FAIL", "BELOW_REFERENCE_RANGE")),   # ">40": 40 is outside
    ("40", "40", None, True, True, ("PASS", None)),                        # ">=40"
])
def test_exclusive_and_inclusive_boundaries(value, lo, hi, lo_inc, hi_inc, expected):
    out = validate(_in(value, lo, hi, lo_inc=lo_inc, hi_inc=hi_inc, unit="mg/dl", reference_text="x"), MIN_CONF)
    assert (out.status, out.failure_type) == expected
    if expected[0] == "FAIL":
        assert "exclusive" in out.reason or value != (hi or lo)


def test_exclusive_boundary_reason():
    out = validate(_in("100.0", None, "100", hi_inc=False, unit="mg/dl", reference_text="Optimal : <100"), MIN_CONF)
    assert out.reason == ("Current value 100.0 mg/dl equals the exclusive upper reference limit of 100 mg/dl; "
                          "the report requires a value below it.")


# ---------------------------------------------------------------- 7-12: cannot validate
def test_missing_current_value():
    out = validate(_in(None, result_type="missing", value_text=""), MIN_CONF)
    assert (out.status, out.code) == ("UNABLE_TO_VALIDATE", "MISSING_VALUE")
    assert out.reason == "Current test value is missing from the submitted report."


def test_missing_value_row_is_extracted_but_headings_are_not():
    t = parse_lab_line("Triglycerides    mg/dl    Desirable : <150")
    assert t.result_type == "missing" and t.value is None and t.reference_max == Decimal("150")
    assert parse_lab_line("Creatinine") is None and parse_lab_line("Serum Sodium    mmol/L") is None


def test_missing_reference_range():
    out = validate(_in("4.4", None, None, reference_text=None), MIN_CONF)
    assert (out.status, out.code) == ("UNABLE_TO_VALIDATE", "MISSING_REFERENCE")


@pytest.mark.parametrize("value,ref,expected", [
    ("Negative", "Negative", "PASS"),
    ("Negative", "Nil", "PASS"),                 # synonyms of a negative result
    ("Non Reactive", "Non-Reactive", "PASS"),
    ("Positive", "Negative", "UNABLE_TO_VALIDATE"),  # never a numeric FAIL; goes to review
    ("Negative", None, "UNABLE_TO_VALIDATE"),
])
def test_qualitative_results(value, ref, expected):
    out = validate(_in(None, None, None, result_type="qualitative", value_text=value, reference_text=ref, unit=None), MIN_CONF)
    assert out.status == expected and out.failure_type is None


def test_category_reference_uses_desirable_band():
    t = parse_lab_line("Total Cholesterol    209.0    mg/dl    Desirable : <200")
    out = validate(ValidationInput(t.test_name, t.value, t.value_text, t.unit, t.result_type, t.reference_text,
                                   t.reference_min, t.reference_max, t.reference_min_inclusive, t.reference_max_inclusive,
                                   t.reference_unit, 0.9), MIN_CONF)
    assert (out.status, out.failure_type) == ("FAIL", "ABOVE_REFERENCE_RANGE")
    assert any("Desirable" in n for n in t.notes)  # the source interpretation is preserved
    assert out.reason == "Current value 209.0 mg/dl exceeds the upper reference limit of 200 mg/dl."


def test_incompatible_units():
    out = validate(_in("5.4", "70", "100", unit="mmol/L", ref_unit="mg/dl"), MIN_CONF)
    assert (out.status, out.code) == ("UNABLE_TO_VALIDATE", "UNIT_MISMATCH")
    assert validate(_in("0.94", unit="mg/dl", ref_unit="mg/dL"), MIN_CONF).status == "PASS"  # spelling only


def test_low_confidence_extraction():
    out = validate(_in("1.5", conf=0.45), MIN_CONF)
    assert (out.status, out.code) == ("UNABLE_TO_VALIDATE", "LOW_CONFIDENCE")  # not a FAIL on a doubtful read


@pytest.mark.parametrize("value_text,result_type,expected", [
    ("1-2", "range", "PASS"),              # entirely within 0-5
    ("3-8", "range", "UNABLE_TO_VALIDATE"),
    ("<5.7", "bound", "UNABLE_TO_VALIDATE"),
])
def test_range_and_bound_results(value_text, result_type, expected):
    out = validate(_in(None, "0", "5", result_type=result_type, value_text=value_text, unit="/HPF"), MIN_CONF)
    assert out.status == expected


# ---------------------------------------------------------------- 13-15: persistence and idempotency (API)
@pytest.fixture(scope="module")
def medical_pdf(tmp_path_factory) -> bytes:
    sys.path.insert(0, str(SAMPLES))
    import generate  # type: ignore

    return generate.build_medical(tmp_path_factory.mktemp("val") / "m.pdf").read_bytes()


@pytest.fixture
def assessed(client, medical_pdf):
    app = client.post("/api/v1/applicants", headers=UW, json={
        "customer": {"full_name": f"Val {uuid.uuid4().hex[:6]}"}, "product_code": "TERM-LIFE-DEMO"}).json()
    client.post("/api/v1/medical/documents/upload", headers=UW, data={"application_id": app["id"]},
                files=[("files", ("pack.pdf", medical_pdf, "application/pdf"))])
    r = client.post("/api/v1/medical/assessments", headers=UW, json={"application_id": app["id"]})
    assert r.status_code == 201, r.text
    return r.json()


def _results(client, aid, **params) -> list[dict]:
    r = client.get(f"/api/v1/medical/assessments/{aid}/test-results", params={"page_size": 500, **params}, headers=UW)
    assert r.status_code == 200, r.text
    return r.json()["items"]


def test_synthetic_pdf_end_to_end(client, assessed):
    rows = {t["test_code"]: t for t in _results(client, assessed["id"])}
    c = rows["creatinine"]
    assert (c["validation_status"], c["failure_type"], c["failure_reason"], c["review_status"]) == ("PASS", None, None, "not_required")
    assert c["reason"] == "Current value is within the supplied reference interval."
    assert rows["hdl"]["failure_reason"] == "Current value 38.0 mg/dl is below the lower reference limit of 40 mg/dl."
    assert rows["hba1c"]["failure_reason"] == "Current value 6.1 % exceeds the upper reference limit of 5.7 %."
    assert rows["ldl"]["failure_type"] == "ABOVE_REFERENCE_RANGE"          # exclusive "<100" with value 100.0
    assert rows["haemoglobin"]["validation_status"] == "PASS"               # equal to the printed minimum
    assert rows["fasting_blood_sugar"]["validation_code"] == "UNIT_MISMATCH"
    assert rows["serum_potassium"]["validation_code"] == "MISSING_REFERENCE"
    assert rows["triglycerides"]["validation_code"] == "MISSING_VALUE" and rows["triglycerides"]["value"] is None
    assert rows["urine_cotinine_nicotine_test"]["validation_status"] == "PASS"
    assert "creatinine" in rows and sum(1 for k in rows if k.startswith("creatinine")) == 1  # heading not recorded
    for t in rows.values():
        assert t["validation_status"] in ("PASS", "FAIL", "UNABLE_TO_VALIDATE") and t["reason"]
        assert t["review_status"] == ("not_required" if t["validation_status"] == "PASS" else "pending")
        assert t["page"] and (t["document_id"] or t["section"] == "derived")


def test_summary_and_filters(client, assessed):
    aid = assessed["id"]
    s = client.get(f"/api/v1/medical/assessments/{aid}/validation-summary", headers=UW).json()
    assert s == assessed["validation_summary"]
    assert s["total"] == s["passed"] + s["failed"] + s["unable_to_validate"] and s["not_validated"] == 0
    assert s["failed"] == s["below_range"] + s["above_range"] == s["findings"] == 6
    assert s["pending_review"] == s["failed"] + s["unable_to_validate"]
    assert s["by_code"]["MISSING_VALUE"] == 1 and s["by_code"]["UNIT_MISMATCH"] == 1

    assert len(_results(client, aid, status="PASS")) == s["passed"]
    assert len(_results(client, aid, status="FAIL")) == s["failed"]
    assert len(_results(client, aid, status="UNABLE_TO_VALIDATE")) == s["unable_to_validate"]
    assert {t["test_code"] for t in _results(client, aid, failure_type="BELOW_REFERENCE_RANGE")} == {"hdl", "serum_albumin"}
    assert len(_results(client, aid, failure_type="ABOVE_REFERENCE_RANGE")) == s["above_range"]
    assert [t["test_code"] for t in _results(client, aid, code="MISSING_VALUE")] == ["triglycerides"]
    assert len(_results(client, aid, review_status="pending")) == s["pending_review"]


def test_failed_results_are_registered_as_findings(client, assessed):
    aid = assessed["id"]
    r = client.get(f"/api/v1/medical/assessments/{aid}/findings", headers=UW)
    assert r.status_code == 200
    findings = r.json()["items"]
    fails = {t["id"]: t for t in _results(client, aid, status="FAIL")}
    assert {f["test_result_id"] for f in findings} == set(fails)
    for f in findings:
        t = fails[f["test_result_id"]]
        assert f["failure_reason"] == t["reason"] and f["failure_type"] == t["failure_type"]
        assert (f["value"], f["unit"], f["reference_text"], f["page"], f["document_id"]) == (
            t["value"], t["unit"], t["reference_text"], t["page"], t["document_id"])
        assert f["review_status"] == "pending" and f["applicant_id"] and f["assessment_id"] == aid
    below = client.get(f"/api/v1/medical/assessments/{aid}/findings", params={"failure_type": "BELOW_REFERENCE_RANGE"},
                       headers=UW).json()
    assert below["total"] == 2


def test_successful_results_are_persisted(client, assessed):
    passed = _results(client, assessed["id"], status="PASS")
    assert passed and all(t["validated_at"] and t["validation_code"] for t in passed)


def test_retry_does_not_duplicate_results_or_findings(client, assessed):
    from app.database.session import SessionLocal
    from app.models import MedicalAssessment, MedicalTestResult, MedicalValidationFinding
    from app.services.medical import MedicalService

    aid = uuid.UUID(assessed["id"])
    db = SessionLocal()
    try:
        before = (db.query(MedicalTestResult).filter_by(assessment_id=aid).count(),
                  db.query(MedicalValidationFinding).filter_by(assessment_id=aid).count())
        ids_before = {f.id for f in db.query(MedicalValidationFinding).filter_by(assessment_id=aid)}
        a = db.get(MedicalAssessment, aid)
        MedicalService(db).run(a, a.application, list(a.application.documents), None)  # full re-run
        MedicalService(db).validate_results(a, a.application)                         # and validation alone
        db.commit()
        after = (db.query(MedicalTestResult).filter_by(assessment_id=aid).count(),
                 db.query(MedicalValidationFinding).filter_by(assessment_id=aid).count())
        assert before == after and {f.id for f in db.query(MedicalValidationFinding).filter_by(assessment_id=aid)} == ids_before
    finally:
        db.close()
    r = client.post("/api/v1/medical/assessments", headers=UW, json={"application_id": assessed["application_id"]})
    assert r.status_code == 200 and r.json()["id"] == assessed["id"]


def test_validation_does_not_change_extracted_values_or_decide_eligibility(client, assessed):
    rows = {t["test_code"]: t for t in _results(client, assessed["id"])}
    assert rows["hdl"]["value"] == "38.000000" and rows["hdl"]["reference_min"] == "40.000000"
    app = client.get(f"/api/v1/applicants/{assessed['application_id']}", headers=UW).json()
    assert app["status"] == "assessed"  # failures never reject or decide anything


def test_findings_and_summary_are_restricted(client, assessed):
    aid = assessed["id"]
    for path in ("findings", "validation-summary"):
        assert client.get(f"/api/v1/medical/assessments/{aid}/{path}", headers=ANALYST).status_code == 403
