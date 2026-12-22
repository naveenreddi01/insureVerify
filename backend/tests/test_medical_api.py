"""Phase 2 API: applicant registration, applicant document upload, medical assessment creation,
persistence, idempotency and access control. Uses the synthetic combined medical PDF only."""
from __future__ import annotations

import sys
import uuid
from pathlib import Path

import pytest

from tests.conftest import SAMPLES, as_user

UW, ANALYST, VIEWER, OFFICER = "underwriter@test.dev", "analyst@test.dev", "viewer@test.dev", "officer@test.dev"


@pytest.fixture(scope="module")
def medical_pdf(tmp_path_factory) -> bytes:
    sys.path.insert(0, str(SAMPLES))
    import generate  # type: ignore

    return generate.build_medical(tmp_path_factory.mktemp("medapi") / "m.pdf").read_bytes()


def _register(client, name: str = "Kavya Rao", product: str = "TERM-LIFE-DEMO", user: str = UW) -> dict:
    r = client.post("/api/v1/applicants", headers=as_user(user), json={
        "customer": {"full_name": name, "date_of_birth": "1985-09-03", "gender": "female"},
        "product_code": product, "declared_age": 41})
    assert r.status_code == 201, r.text
    return r.json()


def _upload(client, app_id: str, files: list[tuple[str, bytes, str]], user: str = UW):
    return client.post("/api/v1/medical/documents/upload", headers=as_user(user),
                       data={"application_id": app_id, "document_type": "medical_report"},
                       files=[("files", f) for f in files])


@pytest.fixture
def assessed(client, medical_pdf) -> dict:
    app = _register(client)
    r = _upload(client, app["id"], [("pack.pdf", medical_pdf, "application/pdf")])
    assert r.status_code == 201, r.text
    r = client.post("/api/v1/medical/assessments", headers=as_user(UW), json={"application_id": app["id"]})
    assert r.status_code == 201, r.text
    return {"application": app, "assessment": r.json(), "document": _get_app(client, app["id"])["documents"][0]}


def _get_app(client, app_id: str) -> dict:
    return client.get(f"/api/v1/applicants/{app_id}", headers=as_user(UW)).json()


# ---------------------------------------------------------------- products and registration
def test_products_listed(client):
    codes = {p["code"] for p in client.get("/api/v1/insurance-products", headers=as_user(VIEWER)).json()}
    assert {"TERM-LIFE-DEMO", "HEALTH-DEMO"} <= codes


def test_register_applicant(client):
    app = _register(client)
    assert app["reference"].startswith("APP-") and app["status"] == "registered"
    assert app["customer"]["gender"] == "female" and app["product"]["code"] == "TERM-LIFE-DEMO"
    again = client.post("/api/v1/applicants", headers=as_user(UW),
                        json={"customer_id": app["customer"]["id"], "product_code": "health-demo"})
    assert again.status_code == 201 and again.json()["customer"]["id"] == app["customer"]["id"]
    assert again.json()["reference"] != app["reference"]


@pytest.mark.parametrize("body,code", [
    ({"customer": {"full_name": "Test Person"}, "product_code": "NOPE"}, 422),
    ({"product_code": "TERM-LIFE-DEMO"}, 422),  # neither customer nor customer_id
    ({"customer_id": str(uuid.uuid4()), "customer": {"full_name": "Test Person"}, "product_code": "TERM-LIFE-DEMO"}, 422),
    ({"customer_id": str(uuid.uuid4()), "product_code": "TERM-LIFE-DEMO"}, 422),
    ({"customer": {"full_name": "Test Person"}, "product_code": "TERM-LIFE-DEMO", "policy_number": "HLT-2026-0001"}, 422),
])
def test_register_validation(client, body, code):
    assert client.post("/api/v1/applicants", headers=as_user(UW), json=body).status_code == code


def test_viewer_cannot_register(client):
    r = client.post("/api/v1/applicants", headers=as_user(VIEWER),
                    json={"customer": {"full_name": "Test Person"}, "product_code": "TERM-LIFE-DEMO"})
    assert r.status_code == 403


# ---------------------------------------------------------------- upload
def test_upload_validation(client, medical_pdf):
    app = _register(client, "Upload Check")
    assert _upload(client, app["id"], [("notes.txt", b"hello", "text/plain")]).status_code == 415
    assert _upload(client, app["id"], [("empty.pdf", b"", "application/pdf")]).status_code == 400
    too_many = [(f"f{i}.pdf", medical_pdf + bytes([i]), "application/pdf") for i in range(11)]
    assert _upload(client, app["id"], too_many).status_code == 422
    r = _upload(client, app["id"], [("pack.pdf", medical_pdf, "application/pdf")])
    assert r.status_code == 201
    doc = r.json()[0]
    assert doc["application_id"] == app["id"] and doc["claim_id"] is None
    assert doc["forensics"]["malware_scan"]["status"] == "not_scanned"  # never reported as "clean" without a scanner
    assert _upload(client, app["id"], [("again.pdf", medical_pdf, "application/pdf")]).status_code == 409
    processed = _get_app(client, app["id"])["documents"][0]
    assert processed["status"] == "processed"
    assert [m["detected_type"] for m in processed["page_meta"]][1:4] == ["pan_card", "ecg_report", "medical_examination_report"]


def test_upload_rejects_infected_file(client, medical_pdf, monkeypatch):
    from app.services import documents

    monkeypatch.setattr(documents, "scan_for_malware",
                        lambda data, name: {"status": "infected", "scanner": "test", "signature": "EICAR-Test"})
    app = _register(client, "Malware Check")
    assert _upload(client, app["id"], [("x.pdf", medical_pdf, "application/pdf")]).status_code == 422
    assert _get_app(client, app["id"])["documents"] == []


def test_upload_to_unknown_application(client, medical_pdf):
    assert _upload(client, str(uuid.uuid4()), [("x.pdf", medical_pdf, "application/pdf")]).status_code == 404


# ---------------------------------------------------------------- assessments
def test_assessment_persists_results(client, assessed):
    a = assessed["assessment"]
    assert a["status"] == "completed" and a["version"] == 1 and a["reused"] is False
    assert a["stages"]["extraction"]["status"] == "completed"
    assert a["test_counts"]["total"] == a["stages"]["extraction"]["tests"] > 15
    assert "not_validated" not in a["test_counts"]  # Phase 3: every result is validated
    assert a["stages"]["validation"]["status"] == "completed"
    ext = a["extraction"]
    assert {e["kind"] for e in ext["ecg"]} == {"measurements", "interpretation"}
    assert ext["documents"][0]["unreadable_pages"] == [1]

    r = client.get(f"/api/v1/medical/assessments/{a['id']}/test-results", headers=as_user(UW))
    assert r.status_code == 200
    rows = {t["test_code"]: t for t in r.json()["items"]}
    c = rows["creatinine"]
    assert (c["value"], c["unit"], c["reference_min"], c["reference_max"], c["page"]) == ("0.940000", "mg/dl", "0.200000", "1.200000", 5)
    assert c["document_id"] == assessed["document"]["id"] and c["validation_status"] == "PASS"
    assert rows["serum_potassium"]["reference_text"] is None
    assert rows["pus_cells"]["result_type"] == "range" and rows["pus_cells"]["notes"]
    assert _get_app(client, assessed["application"]["id"])["status"] == "assessed"


def test_test_result_filters(client, assessed):
    url = f"/api/v1/medical/assessments/{assessed['assessment']['id']}/test-results"
    vitals = client.get(url, params={"section": "vital"}, headers=as_user(UW)).json()
    assert {t["test_code"] for t in vitals["items"]} == {"height", "weight", "bp_systolic", "bp_diastolic", "pulse_rate"}
    page5 = client.get(url, params={"document_page": 5, "page_size": 3}, headers=as_user(UW)).json()
    assert len(page5["items"]) == 3 and page5["total"] > 3 and all(t["page"] == 5 for t in page5["items"])
    assert client.get(url, params={"section": "bogus"}, headers=as_user(UW)).status_code == 422


def test_same_inputs_return_the_existing_assessment(client, assessed):
    a = assessed["assessment"]
    r = client.post("/api/v1/medical/assessments", headers=as_user(UW), json={"application_id": assessed["application"]["id"]})
    assert r.status_code == 200 and r.json()["id"] == a["id"] and r.json()["reused"] is True
    assert r.json()["test_counts"]["total"] == a["test_counts"]["total"]


def test_new_document_creates_a_new_version(client, assessed):
    app_id = assessed["application"]["id"]
    sys.path.insert(0, str(SAMPLES))
    extra = (SAMPLES / "naveen_pan.pdf").read_bytes()
    assert _upload(client, app_id, [("id.pdf", extra, "application/pdf")]).status_code == 201
    r = client.post("/api/v1/medical/assessments", headers=as_user(UW), json={"application_id": app_id})
    assert r.status_code == 201 and r.json()["version"] == 2 and r.json()["id"] != assessed["assessment"]["id"]


def test_failed_assessment_is_retried_in_place_without_duplicates(client, medical_pdf, monkeypatch):
    from app.services import medical

    app = _register(client, "Retry Check")
    _upload(client, app["id"], [("pack.pdf", medical_pdf, "application/pdf")])

    def boom(_docs):
        raise RuntimeError("extractor crashed")

    monkeypatch.setattr(medical, "extract_medical", boom)
    r = client.post("/api/v1/medical/assessments", headers=as_user(UW), json={"application_id": app["id"]})
    assert r.status_code == 201 and r.json()["status"] == "failed" and "crashed" in r.json()["error"]
    failed_id = r.json()["id"]

    monkeypatch.undo()
    r = client.post("/api/v1/medical/assessments", headers=as_user(UW), json={"application_id": app["id"]})
    assert r.status_code == 201 and r.json()["id"] == failed_id and r.json()["status"] == "completed"
    assert r.json()["version"] == 1 and r.json()["error"] is None

    from app.database.session import SessionLocal
    from app.models import MedicalAssessment, MedicalTestResult
    from app.services.medical import MedicalService

    db = SessionLocal()
    try:
        a = db.get(MedicalAssessment, uuid.UUID(failed_id))
        before = db.query(MedicalTestResult).filter_by(assessment_id=a.id).count()
        MedicalService(db).run(a, a.application, list(a.application.documents), None)  # re-run the same stage
        after = db.query(MedicalTestResult).filter_by(assessment_id=a.id).count()
        assert before == after > 0
    finally:
        db.close()


def test_assessment_requires_processed_documents(client):
    app = _register(client, "No Docs")
    r = client.post("/api/v1/medical/assessments", headers=as_user(UW), json={"application_id": app["id"]})
    assert r.status_code == 422


# ---------------------------------------------------------------- access control
def test_medical_results_are_restricted(client, assessed):
    aid = assessed["assessment"]["id"]
    app_id, doc_id = assessed["application"]["id"], assessed["document"]["id"]
    for user in (ANALYST, VIEWER):
        assert client.get(f"/api/v1/medical/assessments/{aid}", headers=as_user(user)).status_code == 403
        assert client.get(f"/api/v1/medical/assessments/{aid}/test-results", headers=as_user(user)).status_code == 403
        assert client.get(f"/api/v1/applicants/{app_id}/documents/{doc_id}/pages", headers=as_user(user)).status_code == 403
        assert client.get(f"/api/v1/applicants/{app_id}/documents/{doc_id}/content", headers=as_user(user)).status_code == 403
    assert client.post("/api/v1/medical/assessments", headers=as_user(VIEWER),
                       json={"application_id": app_id}).status_code == 403
    for user in (UW, OFFICER):
        assert client.get(f"/api/v1/medical/assessments/{aid}", headers=as_user(user)).status_code == 200


def test_document_pages_and_content_are_audited(client, assessed):
    app_id, doc_id = assessed["application"]["id"], assessed["document"]["id"]
    pages = client.get(f"/api/v1/applicants/{app_id}/documents/{doc_id}/pages", headers=as_user(UW)).json()["pages"]
    assert pages[0]["text"] == "" and pages[1]["detected_type"] == "pan_card" and pages[1]["withheld"] is False
    r = client.get(f"/api/v1/applicants/{app_id}/documents/{doc_id}/content", headers=as_user(UW))
    assert r.status_code == 200 and r.headers["cache-control"] == "private, no-store"

    from app.database.session import SessionLocal
    from app.models import AuditLog

    db = SessionLocal()
    try:
        logs = db.query(AuditLog).filter(AuditLog.entity_id == app_id).all()
    finally:
        db.close()
    assert {"application_registered", "document_uploaded", "medical_assessment_started", "medical_extraction_finished",
            "medical_document_viewed", "medical_document_text_viewed"} <= {a.action for a in logs}
    # medical values are never copied into the audit trail (counts and ids only)
    assert not any("0.94" in str(a.data) or "Creatinine" in str(a.data) for a in logs)


def test_wrong_application_document_is_404(client, assessed):
    other = _register(client, "Other Person")
    doc_id = assessed["document"]["id"]
    assert client.get(f"/api/v1/applicants/{other['id']}/documents/{doc_id}/content", headers=as_user(UW)).status_code == 404


# ---------------------------------------------------------------- deleting documents
def test_delete_document_keeps_history_and_allows_reupload(client, assessed, medical_pdf):
    from app.database.session import SessionLocal
    from app.models import AuditLog, ClaimDocument, MedicalTestResult
    from app.services.storage import get_storage

    app_id, doc = assessed["application"]["id"], assessed["document"]
    with SessionLocal() as db:
        key = db.get(ClaimDocument, uuid.UUID(doc["id"])).storage_key
    url = f"/api/v1/applicants/{app_id}/documents/{doc['id']}"
    assert client.delete(url, headers=as_user(VIEWER)).status_code == 403
    r = client.delete(url, headers=as_user(UW))
    assert r.status_code == 204
    assert _get_app(client, app_id)["documents"] == []
    assert client.delete(url, headers=as_user(UW)).status_code == 404
    with pytest.raises(Exception):
        get_storage().load(key)
    # the earlier assessment and its results are kept; only the link to the file is cleared
    old = client.get(f"/api/v1/medical/assessments/{assessed['assessment']['id']}", headers=as_user(UW))
    assert old.status_code == 200
    with SessionLocal() as db:
        rows = db.query(MedicalTestResult).filter_by(assessment_id=uuid.UUID(assessed["assessment"]["id"])).all()
        assert rows and all(r.document_id is None and r.page for r in rows)
        log = db.query(AuditLog).filter_by(entity_id=str(app_id), action="document_deleted").one()
        assert log.data["filename"] == "pack.pdf"
    # the same file can be uploaded again (no "already attached" conflict)
    assert _upload(client, app_id, [("pack.pdf", medical_pdf, "application/pdf")]).status_code == 201


def test_delete_document_refused_while_processing_or_when_closed(client, assessed):
    from app.database.session import SessionLocal
    from app.models import Application, ClaimDocument
    from app.models.enums import ApplicationStatus, DocumentStatus

    app_id, doc_id = assessed["application"]["id"], assessed["document"]["id"]
    url = f"/api/v1/applicants/{app_id}/documents/{doc_id}"
    with SessionLocal() as db:
        db.get(ClaimDocument, uuid.UUID(doc_id)).status = DocumentStatus.PROCESSING
        db.commit()
    r = client.delete(url, headers=as_user(UW))
    assert r.status_code == 409 and "being processed" in r.json()["detail"]
    with SessionLocal() as db:
        db.get(ClaimDocument, uuid.UUID(doc_id)).status = DocumentStatus.PROCESSED
        db.get(Application, uuid.UUID(app_id)).status = ApplicationStatus.WITHDRAWN
        db.commit()
    r = client.delete(url, headers=as_user(UW))
    assert r.status_code == 409 and "closed" in r.json()["detail"]
    other = _register(client, "Another Person")
    assert client.delete(f"/api/v1/applicants/{other['id']}/documents/{doc_id}", headers=as_user(UW)).status_code == 404
