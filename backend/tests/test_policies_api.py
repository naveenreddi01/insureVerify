"""Policy creation (POST /policies) and registering a claim on a newly created policy."""
from __future__ import annotations

from tests.conftest import as_user

OFFICER, ANALYST, VIEWER, UW = (as_user(e) for e in ("officer@test.dev", "analyst@test.dev", "viewer@test.dev", "underwriter@test.dev"))

POLICY = {
    "policy_number": "lif-2026-0777", "category": "life", "product_name": "Synthetic Term Plan", "holder_name": "Kavya Rao",
    "holder_dob": "1985-09-03", "sum_insured": "2500000", "deductible": "0", "currency": "INR",
    "start_date": "2026-01-01", "end_date": "2046-12-31", "is_active": True, "premium_paid": True,
    "terms": {"suicide_exclusion_days": 365, "contestability_days": 1095, "nominee_name": "Arun Rao", "reporting_window_days": 90},
}


def test_create_policy_and_claim_on_it(client):
    r = client.post("/api/v1/policies", json=POLICY, headers=OFFICER)
    assert r.status_code == 201, r.text
    p = r.json()
    assert p["policy_number"] == "LIF-2026-0777" and p["terms"]["nominee_name"] == "Arun Rao"
    assert any(x["policy_number"] == "LIF-2026-0777" for x in client.get("/api/v1/policies", params={"q": "0777"}, headers=VIEWER).json())

    claim = client.post("/api/v1/claims", headers=ANALYST, json={
        "category": "life", "policy_number": "LIF-2026-0777", "claimant_name": "Arun Rao", "incident_date": "2026-11-20",
        "claim_amount": "2500000", "currency": "INR", "description": "Death claim", "details": {}})
    assert claim.status_code == 201, claim.text
    assert claim.json()["policy"]["policy_number"] == "LIF-2026-0777"


def test_duplicate_policy_number_is_rejected_case_insensitively(client):
    body = {**POLICY, "policy_number": "MOT-2026-0888", "category": "vehicle", "terms": {}}
    assert client.post("/api/v1/policies", json=body, headers=OFFICER).status_code == 201
    assert client.post("/api/v1/policies", json={**body, "policy_number": "mot-2026-0888"}, headers=OFFICER).status_code == 409


def test_policy_validation(client):
    assert client.post("/api/v1/policies", json={**POLICY, "policy_number": "X-1", "end_date": "2025-12-31"},
                       headers=OFFICER).status_code == 422
    assert client.post("/api/v1/policies", json={**POLICY, "policy_number": "X-2", "sum_insured": "0"},
                       headers=OFFICER).status_code == 422
    assert client.post("/api/v1/policies", json={**POLICY, "policy_number": "X-3",
                                                 "customer_id": "00000000-0000-0000-0000-000000000000"},
                       headers=OFFICER).status_code == 422


def test_only_policy_managers_can_create(client):
    for headers in (VIEWER, UW):
        assert client.post("/api/v1/policies", json={**POLICY, "policy_number": "X-9"}, headers=headers).status_code == 403
    assert client.post("/api/v1/policies", json={**POLICY, "policy_number": "X-10"}, headers=ANALYST).status_code == 201
