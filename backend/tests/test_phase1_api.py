"""Phase 1 API: customers, consent, identity verification, photo verification and biometric handling.
Uses synthetic specimens only (sample_documents/generate.py). The photo comparison uses a fake face
provider so the access-control / retention paths can be exercised without any real face images."""
import io
from datetime import datetime, timedelta, timezone

import numpy as np
import pytest
from PIL import Image

from app.verification import photo as photo_mod

from .conftest import SAMPLES, as_user
from .test_photo_verification import FakeProvider

ANALYST, OFFICER, OFFICER2, VIEWER = (as_user(e) for e in
                                      ("analyst@test.dev", "officer@test.dev", "officer2@test.dev", "viewer@test.dev"))
API = "/api/v1"


def _png(seed: int = 1) -> bytes:
    arr = np.random.default_rng(seed).integers(60, 200, (240, 240, 3)).astype(np.uint8)
    buf = io.BytesIO()
    Image.fromarray(arr).save(buf, "PNG")
    return buf.getvalue()


def _upload(client, cid, name, dtype, data=None, ctype="application/pdf", headers=ANALYST):
    content = data if data is not None else (SAMPLES / name).read_bytes()
    r = client.post(f"{API}/claims/{cid}/documents", headers=headers,
                    files={"file": (name, content, ctype)}, data={"document_type": dtype})
    assert r.status_code == 201, r.text
    return r.json()


@pytest.fixture
def fake_faces(monkeypatch):
    from app.services import biometrics

    monkeypatch.setattr(biometrics, "verify_photo", lambda ref, pho: photo_mod.verify_photo(ref, pho, FakeProvider(sim=0.81)))


def _customer(client, consent=True, **over):
    body = {"full_name": "Naveen Reddy", "date_of_birth": "1990-08-14", "city": "Bengaluru",
            "aadhaar_number": "2345 6789 0124", "pan_number": "ABCPR1234K", "biometric_consent": consent, **over}
    r = client.post(f"{API}/customers", json=body, headers=ANALYST)
    assert r.status_code == 201, r.text
    return r.json()


def _claim(client, customer_id):
    r = client.post(f"{API}/claims", headers=ANALYST, json={
        "category": "health", "policy_number": "HLT-2026-0001", "claimant_name": "Naveen Reddy", "customer_id": customer_id,
        "incident_date": "2026-11-03", "claim_amount": "50000", "description": "Hospitalisation", "details": {}})
    assert r.status_code == 201, r.text
    return r.json()["id"]


# ---------------------------------------------------------------- customers
def test_customer_identifiers_are_masked_and_validated(client):
    c = _customer(client, consent=False)
    assert c["customer_number"].startswith("CUS-")
    ids = c["identifiers"]
    assert ids["aadhaar_number"]["masked"] == "XXXX XXXX 0124" and ids["pan_number"]["masked"] == "ABXXX1234K"
    assert "234567890124" not in str(c).replace(" ", "") and "ABCPR1234K" not in str(c)
    assert ids["aadhaar_number"]["verification_level"] == "format_only"
    # invalid checksum is refused, not silently stored
    bad = client.post(f"{API}/customers", json={"full_name": "Test Person", "aadhaar_number": "2345 6789 0125"}, headers=ANALYST)
    assert bad.status_code == 422
    # viewer can read but not write
    assert client.get(f"{API}/customers/{c['id']}", headers=VIEWER).status_code == 200
    assert client.post(f"{API}/customers", json={"full_name": "X Y"}, headers=VIEWER).status_code == 403
    found = client.get(f"{API}/customers", params={"q": c["customer_number"]}, headers=VIEWER).json()
    assert found["total"] == 1 and found["items"][0]["biometric_consent"] is False


def test_consent_requires_attestation_and_is_single_active(client):
    c = _customer(client, consent=False)
    url = f"{API}/customers/{c['id']}/consents"
    assert client.post(url, json={"customer_informed": False}, headers=ANALYST).status_code == 422
    r = client.post(url, json={"customer_informed": True}, headers=ANALYST)
    assert r.status_code == 201 and r.json()["active"] and r.json()["notice_version"]
    assert client.post(url, json={"customer_informed": True}, headers=ANALYST).status_code == 409


def test_claim_customer_link_validation(client):
    r = client.post(f"{API}/claims", headers=ANALYST, json={
        "category": "health", "policy_number": "HLT-2026-0001", "claimant_name": "X", "customer_id": "00000000-0000-0000-0000-000000000001",
        "incident_date": "2026-11-03", "claim_amount": "1000", "description": "x", "details": {}})
    assert r.status_code == 422


# ---------------------------------------------------------------- identity
def test_identity_verification_flags_requirements_example(client):
    c = _customer(client, consent=False)
    cid = _claim(client, c["id"])
    for name, dtype in [("naveen_aadhaar.pdf", "aadhaar"), ("naveen_pan.pdf", "pan_card"),
                        ("naveen_policy.pdf", "policy_document"), ("naveen_medical_bill.pdf", "hospital_bill")]:
        _upload(client, cid, name, dtype)
    docs = client.get(f"{API}/claims/{cid}", headers=ANALYST).json()["documents"]
    assert {d["detected_type"] for d in docs} == {"aadhaar", "pan_card", "policy_document", "hospital_bill"}
    assert all(d["classification_confidence"] for d in docs)

    assert client.post(f"{API}/claims/{cid}/identity-verifications", headers=VIEWER).status_code == 403
    r = client.post(f"{API}/claims/{cid}/identity-verifications", headers=ANALYST)
    assert r.status_code == 201, r.text
    iv = r.json()
    assert iv["status"] == "mismatch" and iv["version"] == 1
    bill = next(x for x in iv["name_comparisons"] if x["value"] == "Naveen Kumar" and not x.get("pairwise"))
    assert bill["level"] == "mismatch" and bill["page"] == 2
    aadhaar = next(x for x in iv["document_numbers"] if x["field"] == "aadhaar_number")
    assert aadhaar["matches_customer_record"] is True and aadhaar["value"] == "XXXX XXXX 0124"
    policy = next(x for x in iv["name_comparisons"] if x["value"] == "N. Reddy" and not x.get("pairwise"))
    assert policy["level"] == "initials"
    latest = client.get(f"{API}/claims/{cid}/identity-verifications/latest", headers=VIEWER).json()
    assert latest["id"] == iv["id"]

    # identity document images/text are biometric-restricted
    aad = next(d for d in docs if d["detected_type"] == "aadhaar")
    assert client.get(f"{API}/claims/{cid}/documents/{aad['id']}/content", headers=VIEWER).status_code == 403
    ok = client.get(f"{API}/claims/{cid}/documents/{aad['id']}/content", headers=ANALYST)
    assert ok.status_code == 200 and "no-store" in ok.headers["cache-control"]
    actions = [x["action"] for x in client.get(f"{API}/claims/{cid}/audit", headers=OFFICER).json()]
    assert "identity_document_viewed" in actions and "identity_verification_completed" in actions


# ---------------------------------------------------------------- photo
def _photo_claim(client, consent=True):
    c = _customer(client, consent=consent)
    cid = _claim(client, c["id"])
    # textured synthetic stand-in for an ID image, so the fake face region passes the quality gate
    _upload(client, cid, "aadhaar_scan.png", "aadhaar", data=_png(2), ctype="image/png")
    _upload(client, cid, "customer.png", "customer_photo", data=_png(), ctype="image/png")
    return c, cid


def test_photo_verification_requires_consent_and_permission(client, fake_faces):
    _, cid = _photo_claim(client, consent=False)
    url = f"{API}/claims/{cid}/photo-verifications"
    assert client.post(url, json={}, headers=ANALYST).status_code == 403  # analyst lacks biometric:review
    r = client.post(url, json={}, headers=OFFICER)
    assert r.status_code == 403 and "consent" in r.json()["detail"]


def test_photo_verification_flow_review_access_and_erasure(client, fake_faces):
    cust, cid = _photo_claim(client)
    url = f"{API}/claims/{cid}/photo-verifications"
    r = client.post(url, json={}, headers=OFFICER)
    assert r.status_code == 201, r.text
    pv = r.json()
    assert pv["outcome"] == "likely_match" and pv["similarity"] == 0.81 and pv["threshold"] == 0.363
    assert pv["images_available"] is True and pv["limitations"]

    # viewer sees the outcome but never the face images
    listed = client.get(url, headers=VIEWER).json()
    assert listed[0]["images_available"] is False
    img = f"{url}/{pv['id']}/images/reference"
    assert client.get(img, headers=VIEWER).status_code == 403
    got = client.get(img, headers=ANALYST)
    assert got.status_code == 200 and got.headers["content-type"] == "image/jpeg" and got.headers["cache-control"] == "no-store"

    # four-eyes on the human review
    review = {"decision": "confirmed", "note": "Compared both images visually; same person."}
    assert client.post(f"{url}/{pv['id']}/review", json=review, headers=OFFICER).status_code == 403
    rv = client.post(f"{url}/{pv['id']}/review", json=review, headers=OFFICER2)
    assert rv.status_code == 200 and rv.json()["review_status"] == "confirmed"

    # consent withdrawal erases face crops and the customer photograph
    detail = client.get(f"{API}/customers/{cust['id']}", headers=ANALYST).json()
    consent = next(x for x in detail["consents"] if x["active"])
    assert client.post(f"{API}/customers/{cust['id']}/consents/{consent['id']}/withdraw", headers=ANALYST).status_code == 200
    assert client.get(img, headers=ANALYST).status_code == 410
    after = client.get(url, headers=ANALYST).json()[0]
    assert after["images_available"] is False and after["outcome"] == "likely_match"  # result kept, pixels gone
    docs = client.get(f"{API}/claims/{cid}", headers=ANALYST).json()["documents"]
    assert all(d["document_type"] != "customer_photo" for d in docs)
    assert client.post(url, json={}, headers=OFFICER).status_code == 403  # no consent any more
    actions = [x["action"] for x in client.get(f"{API}/claims/{cid}/audit", headers=OFFICER).json()]
    assert {"photo_verification_completed", "biometric_image_viewed", "photo_verification_reviewed"} <= set(actions)


def test_retention_purge(client, fake_faces):
    from app.database.session import SessionLocal
    from app.models import PhotoVerification
    from app.services.biometrics import purge_expired

    _, cid = _photo_claim(client)
    pv = client.post(f"{API}/claims/{cid}/photo-verifications", json={}, headers=OFFICER).json()
    with SessionLocal() as db:
        row = db.get(PhotoVerification, __import__("uuid").UUID(pv["id"]))
        row.purge_after = datetime.now(timezone.utc) - timedelta(minutes=1)
        db.commit()
        result = purge_expired(db)
    assert result["verifications"] >= 1 and result["customer_photos"] >= 1
    assert client.get(f"{API}/claims/{cid}/photo-verifications/{pv['id']}/images/photo", headers=ANALYST).status_code == 410
