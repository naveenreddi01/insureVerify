from .conftest import SAMPLES, as_user

ANALYST, OFFICER, OFFICER2, VIEWER = (as_user(e) for e in
                                      ("analyst@test.dev", "officer@test.dev", "officer2@test.dev", "viewer@test.dev"))

CLAIM = {"category": "health", "policy_number": "hlt-2026-0001", "claimant_name": "Priya Sharma",
         "incident_date": "2026-11-03", "claim_amount": "84500", "description": "Appendicitis surgery",
         "details": {"patient_name": "Priya Sharma"}}


def _upload(client, claim_id, name, dtype, headers=ANALYST):
    with open(SAMPLES / name, "rb") as fh:
        return client.post(f"/api/v1/claims/{claim_id}/documents", headers=headers,
                           files={"file": (name, fh, "application/pdf")}, data={"document_type": dtype})


def test_full_claim_lifecycle(client):
    r = client.post("/api/v1/claims", json=CLAIM, headers=ANALYST)
    assert r.status_code == 201, r.text
    claim = r.json()
    cid = claim["id"]
    assert claim["policy"]["policy_number"] == "HLT-2026-0001"
    assert "decide" not in claim["allowed_actions"]

    for name, dtype in [("health_claim_form.pdf", "claim_form"), ("health_hospital_bill.pdf", "hospital_bill"),
                        ("health_discharge_summary.pdf", "discharge_summary"), ("health_id_proof.pdf", "id_proof")]:
        assert _upload(client, cid, name, dtype).status_code == 201

    # duplicate upload on same claim rejected
    assert _upload(client, cid, "health_id_proof.pdf", "id_proof").status_code == 409

    detail = client.get(f"/api/v1/claims/{cid}", headers=OFFICER).json()
    assert all(d["status"] == "processed" for d in detail["documents"])  # TestClient runs background tasks
    assert "decide" in detail["allowed_actions"]

    # Viewer cannot run verification; analyst can
    assert client.post(f"/api/v1/claims/{cid}/assessments", headers=VIEWER).status_code == 403
    a = client.post(f"/api/v1/claims/{cid}/assessments", headers=ANALYST)
    assert a.status_code == 201, a.text
    assert a.json()["recommendation"] == "recommended_for_approval"

    # Analyst cannot make the final decision
    body = {"decision": "approve", "reason": "Documents verified and policy conditions met."}
    assert client.post(f"/api/v1/claims/{cid}/decisions", json=body, headers=ANALYST).status_code == 403

    # Officer rejecting against an approve recommendation must acknowledge the override
    rej = {"decision": "reject", "reason": "Testing override confirmation path."}
    assert client.post(f"/api/v1/claims/{cid}/decisions", json=rej, headers=OFFICER).status_code == 409

    d = client.post(f"/api/v1/claims/{cid}/decisions", json=body, headers=OFFICER)
    assert d.status_code == 201, d.text
    assert d.json()["approved_amount"] == "76050.00"  # 10% co-pay applied
    assert d.json()["overrides_ai"] is False

    final = client.get(f"/api/v1/claims/{cid}", headers=OFFICER).json()
    assert final["status"] == "approved" and final["allowed_actions"] == []
    assert client.patch(f"/api/v1/claims/{cid}", json={"claim_amount": "1"}, headers=ANALYST).status_code == 409

    actions = [x["action"] for x in client.get(f"/api/v1/claims/{cid}/audit", headers=OFFICER).json()]
    assert {"claim_created", "document_uploaded", "ai_assessment_completed", "officer_approve"} <= set(actions)


def test_four_eyes_rule(client):
    cid = client.post("/api/v1/claims", json={**CLAIM, "claim_amount": "1000"}, headers=OFFICER).json()["id"]
    body = {"decision": "refer_investigation", "reason": "Self-registered claim cannot be decided."}
    assert client.post(f"/api/v1/claims/{cid}/decisions", json=body, headers=OFFICER).status_code == 403
    assert client.post(f"/api/v1/claims/{cid}/decisions", json=body, headers=OFFICER2).status_code == 201


def test_final_decision_requires_assessment(client):
    cid = client.post("/api/v1/claims", json=CLAIM, headers=ANALYST).json()["id"]
    body = {"decision": "approve", "reason": "Trying to approve without AI verification."}
    assert client.post(f"/api/v1/claims/{cid}/decisions", json=body, headers=OFFICER).status_code == 409


def test_validation_and_search(client):
    bad = client.post("/api/v1/claims", json={**CLAIM, "incident_date": "2999-01-01"}, headers=ANALYST)
    assert bad.status_code == 422
    wrong_cat = client.post("/api/v1/claims", json={**CLAIM, "category": "vehicle"}, headers=ANALYST)
    assert wrong_cat.status_code == 422

    r = client.get("/api/v1/claims", params={"q": "priya", "category": "health"}, headers=VIEWER).json()
    assert r["total"] >= 1 and all(i["category"] == "health" for i in r["items"])
    assert client.get("/api/v1/claims", params={"category": "life"}, headers=VIEWER).json()["total"] == 0


def test_rejects_unsupported_file(client):
    cid = client.post("/api/v1/claims", json=CLAIM, headers=ANALYST).json()["id"]
    r = client.post(f"/api/v1/claims/{cid}/documents", headers=ANALYST,
                    files={"file": ("x.exe", b"MZ\x90\x00", "application/pdf")}, data={"document_type": "other"})
    assert r.status_code == 415


def test_dashboard_and_auth(client):
    assert client.get("/api/v1/claims", headers=as_user("nobody@x.dev")).status_code == 401
    d = client.get("/api/v1/dashboard", headers=VIEWER).json()
    assert d["kpis"]["total_claims"] >= 1
    assert len(d["monthly"]) == 12
    assert client.get("/api/v1/audit", headers=VIEWER).status_code == 403
    me = client.get("/api/v1/me", headers=OFFICER).json()
    assert "decision:make" in me["permissions"]
