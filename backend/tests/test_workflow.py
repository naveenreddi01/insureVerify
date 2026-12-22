from app.models.enums import Recommendation
from app.policy_engine.engine import PolicyEngine
from app.workflows.claim_verification import run_verification

from .conftest import make_doc


def _complete_health_docs(**overrides):
    fields = {"patient_name": "Priya Sharma", "policy_number": "HLT-1", "admission_date": "2026-11-03",
              "discharge_date": "2026-11-06", "total_amount": "84500"}
    fields.update(overrides)
    return [make_doc("form", "claim_form", {"policy_number": "HLT-1"}),
            make_doc("bill", "hospital_bill", {k: fields[k] for k in ("patient_name", "total_amount")}),
            make_doc("ds", "discharge_summary", {k: fields[k] for k in ("patient_name", "admission_date", "discharge_date")}),
            make_doc("id", "id_proof", {})]


def test_clean_claim_recommended_for_approval(health_claim, health_policy):
    r = run_verification(health_claim, health_policy, _complete_health_docs(), {})
    assert r["recommendation"] == Recommendation.APPROVE
    assert r["payable_amount"] == "84500.00"
    assert "final decision rests with" in r["summary"]
    assert [t["node"] for t in r["trace"]][-2:] == ["decide", "narrate"]


def test_missing_documents(health_claim, health_policy):
    r = run_verification(health_claim, health_policy, _complete_health_docs()[:2], {})
    assert r["recommendation"] == Recommendation.MORE_DOCUMENTS
    assert {m["document_type"] for m in r["missing_documents"]} == {"discharge_summary", "id_proof"}


def test_no_documents_takes_short_path(health_claim, health_policy):
    r = run_verification(health_claim, health_policy, [], {})
    assert r["recommendation"] == Recommendation.MORE_DOCUMENTS
    assert "cross_validation" not in [t["node"] for t in r["trace"]]


def test_waiting_period_is_documented_rejection(health_claim, health_policy):
    claim = {**health_claim, "incident_date": "2026-01-10"}
    docs = _complete_health_docs(admission_date="2026-01-10", discharge_date="2026-01-12")
    r = run_verification(claim, health_policy, docs, {})
    assert r["recommendation"] == Recommendation.REJECT
    assert any("Initial waiting period" in x and "[" in x for x in r["rationale"])  # cites the clause


def test_accident_exempt_from_waiting_period(health_claim, health_policy):
    claim = {**health_claim, "incident_date": "2026-01-10", "description": "road accident fracture"}
    checks = PolicyEngine(claim, health_policy, []).evaluate()["checks"]
    assert next(c for c in checks if c["code"] == "INITIAL_WAITING_PERIOD")["status"] == "pass"


def test_conflicting_documents_route_to_investigation_not_rejection(health_claim, health_policy):
    docs = _complete_health_docs(patient_name="Rahul Verma", total_amount="40000")
    r = run_verification(health_claim, health_policy, docs, {})
    assert r["recommendation"] == Recommendation.INVESTIGATE
    assert "not a finding of fraud" in " ".join(r["rationale"])


def test_duplicate_document_is_indicator(health_claim, health_policy):
    dup = [{"document_id": "bill", "filename": "bill.pdf", "other_claim_number": "CLM-OLD"}]
    r = run_verification(health_claim, health_policy, _complete_health_docs(), {"duplicate_documents": dup})
    assert r["recommendation"] == Recommendation.INVESTIGATE
    assert any(f["code"] == "DUPLICATE_DOCUMENT" and f["kind"] == "potential_fraud_indicator" for f in r["findings"])


def test_unknown_policy_requires_investigation(health_claim):
    r = run_verification(health_claim, None, _complete_health_docs(), {})
    assert r["recommendation"] == Recommendation.INVESTIGATE


def test_outside_policy_period(health_claim, health_policy):
    r = run_verification({**health_claim, "incident_date": "2025-12-01"}, health_policy, _complete_health_docs(admission_date="2025-12-01"), {})
    assert r["recommendation"] == Recommendation.REJECT


def test_summary_never_calls_claim_fraudulent(health_claim, health_policy):
    docs = _complete_health_docs(patient_name="Rahul Verma")
    r = run_verification(health_claim, health_policy, docs, {"duplicate_documents": [
        {"document_id": "bill", "filename": "bill.pdf", "other_claim_number": "X"}]})
    assert "fraudulent" not in r["summary"].lower()
