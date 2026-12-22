"""Phase 5 - applicant identity verification.

Compares the applicant registration with identity documents, medical examination reports and
laboratory reports. Deterministic only; reuses the claims name / date-of-birth matchers and the
offline identity-number validators. Every person, number and document here is synthetic.
"""
from __future__ import annotations

import sys
import uuid
from datetime import date
from types import SimpleNamespace

import pytest

from app.database.session import SessionLocal
from app.models import AuditLog, IdentityVerification
from app.models.enums import ApplicantIdentityOutcome as O
from app.models.enums import UserRole
from app.services.applicant_identity import WITHHELD, visible
from app.verification.applicant_identity import (ApplicantIdentityVerifier, Registration, collect_evidence, combine,
                                                 plausible_name, source_of)
from app.verification.id_numbers import fingerprint
from tests.conftest import SAMPLES, as_user

UW = as_user("underwriter@test.dev")
ANALYST = as_user("analyst@test.dev")
OFFICER = as_user("officer@test.dev")
TODAY = date(2026, 12, 22)
DOB = date(1985, 9, 3)
AADHAAR = "497318520163"  # synthetic number with a valid Verhoeff check digit (not issued to anyone)
PAN = "KQZPR4417D"        # synthetic, well-formed

PAN_PAGE = ["INCOME TAX DEPARTMENT PERMANENT ACCOUNT NUMBER CARD (SYNTHETIC SPECIMEN)", "Name: {name}",
            "Date of Birth: {dob}", "PAN: {pan}"]
AADHAAR_PAGE = ["GOVERNMENT OF INDIA (SYNTHETIC SPECIMEN)", "Name: {name}", "DOB: {dob}", "Gender: {gender}",
                "Aadhaar No: {aadhaar}", "Address: 12 Lake View Road, Indiranagar, Bengaluru 560038"]
EXAM_PAGE = ["MEDICAL EXAMINATION REPORT (SYNTHETIC)", "Name of the Life to be Assured: {name}",
             "Age: {age}    Gender: {gender}"]
LAB_PAGE = ["BIOCHEMISTRY - SYNTHETIC LAB", "Patient Name: {name}    Age/Gender : {age}Y 2M 3D /{gender}"]


def _page(lines: list[str], **kw) -> str:
    values = {"name": "Kavya Rao", "dob": "03/09/1985", "pan": PAN, "gender": "Female", "age": 41,
              "aadhaar": f"{AADHAAR[:4]} {AADHAAR[4:8]} {AADHAAR[8:]}"} | kw
    return "\n".join(line.format(**values) for line in lines)


def _doc(pages: list[str], dtype: str, *, conf: float = 1.0, doc_id: str | None = None) -> dict:
    doc_id = doc_id or uuid.uuid4().hex[:8]
    return {"id": doc_id, "filename": f"{doc_id}.pdf", "document_type": dtype, "detected_type": None,
            "page_texts": pages, "page_meta": [{"page": n, "confidence": conf} for n in range(1, len(pages) + 1)],
            "ocr_confidence": conf}


def _reg(**kw) -> Registration:
    return Registration(**({"full_name": "Kavya Rao", "date_of_birth": DOB, "gender": "female"} | kw))


def _run(reg: Registration, *docs: dict):
    return ApplicantIdentityVerifier(reg, collect_evidence(list(docs)), min_confidence=0.55, today=TODAY).run()


def _field(result, name: str) -> dict:
    return next(f for f in result.fields if f["field"] == name)


def _pan(**kw) -> dict:
    return _doc([_page(PAN_PAGE, **kw)], "pan_card")


def _exam(conf: float = 1.0, **kw) -> dict:
    return _doc([_page(EXAM_PAGE, **kw)], "medical_examination_report", conf=conf)


def _lab(conf: float = 1.0, **kw) -> dict:
    return _doc([_page(LAB_PAGE, **kw)], "lab_report", conf=conf)


# ================================================================ names
def test_exact_match_across_all_sources():
    r = _run(_reg(), _pan(), _exam(), _lab())
    assert r.outcome == O.MATCH
    assert r.discrepancies == [] and r.missing == []
    name = _field(r, "name")
    assert name["result"] == "MATCH"
    assert [len(name["sources"][s]) for s in ("identity_document", "medical_report", "lab_report")] == [1, 1, 1]
    for f in ("date_of_birth", "gender", "age"):
        assert _field(r, f)["result"] == "MATCH", f


def test_every_comparison_keeps_document_page_confidence_and_original_value():
    r = _run(_reg(), _pan(), _exam(), _lab())
    for rows in r.rows.values():
        for row in rows:
            if row["source"] in ("identity_document", "medical_report", "lab_report"):
                assert row["document_id"] and row["filename"] and row["page"] == 1
                assert 0 < row["confidence"] <= 1
                assert row["raw"]  # original extracted snippet preserved
                assert row["reason"]
    lab = r.rows["name"][2]
    assert lab["label"] == "patient_name" and lab["value"] == "Kavya Rao" and "Patient Name" in lab["raw"]


def test_initials_are_a_partial_match_not_a_mismatch():
    r = _run(_reg(full_name="Kavya Ramesh Rao"), _pan(name="Kavya R Rao"), _exam(name="Kavya Ramesh Rao"),
             _lab(name="Kavya Ramesh Rao"))
    assert _field(r, "name")["result"] == "PARTIAL_MATCH"
    assert r.outcome == O.PARTIAL_MATCH
    row = r.rows["name"][0]
    assert row["match_level"] == "initials" and row["result"] == "PARTIAL_MATCH"


def test_name_order_difference_is_a_match():
    r = _run(_reg(), _pan(name="Rao Kavya"), _exam(), _lab())
    assert r.rows["name"][0]["match_level"] == "reordered"
    assert r.outcome == O.MATCH


def test_minor_spelling_variation_is_a_partial_match():
    r = _run(_reg(), _pan(name="Kavya Rau"), _exam(name="Kaviya Rao"), _lab())
    assert {row["match_level"] for row in r.rows["name"][:2]} == {"spelling_variant"}
    assert r.outcome == O.PARTIAL_MATCH
    assert "Name" in r.reason


def test_genuine_name_discrepancy_is_a_mismatch_with_source_reference():
    lab = _lab(name="Suresh Iyer")
    r = _run(_reg(), _pan(), _exam(), lab)
    assert r.outcome == O.MISMATCH
    assert f"{lab['filename']}, page 1" in r.reason and "Suresh Iyer" in r.reason
    d = next(d for d in r.discrepancies if d["field"] == "name")
    assert (d["source"], d["document_id"], d["page"], d["result"]) == ("lab_report", lab["id"], 1, "MISMATCH")


def test_low_confidence_ocr_name_is_not_a_mismatch():
    r = _run(_reg(), _pan(), _exam(), _lab(conf=0.4, name="Suresh Iyer"))
    row = r.rows["name"][2]
    assert row["result"] == "UNABLE_TO_VERIFY" and "low OCR confidence" in row["reason"]
    assert r.outcome == O.PARTIAL_MATCH  # confirmed elsewhere; the uncertain read is listed for review
    assert any(d["result"] == "UNABLE_TO_VERIFY" for d in r.discrepancies)


def test_prose_containing_patient_name_is_not_read_as_a_name():
    prose = "9. The report is valid only when the patient name is verified by the laboratory/collection centre"
    r = _run(_reg(), _pan(), _exam(), _doc([_page(LAB_PAGE) + "\n" + prose], "lab_report"))
    assert r.outcome == O.MATCH
    assert plausible_name({"raw": "Patient Name : Kavya Rao", "value": "Kavya Rao"})
    assert not plausible_name({"raw": prose, "value": "Is Verified By The Laboratory/Collection Centre"})


def test_policy_holder_on_linked_policy_is_compared():
    r = _run(_reg(policy_holder="Suresh Iyer"), _pan(), _exam(), _lab())
    row = next(x for x in r.rows["name"] if x["label"] == "policy_holder")
    assert (row["source"], row["result"]) == ("application", "MISMATCH")
    assert r.outcome == O.MISMATCH


# ================================================================ date of birth / age
def test_dob_match_in_different_formats():
    r = _run(_reg(), _pan(dob="03-09-1985"), _doc([_page(AADHAAR_PAGE, dob="1985-09-03")], "aadhaar"), _exam(), _lab())
    assert [x["result"] for x in r.rows["date_of_birth"]] == ["MATCH", "MATCH"]


def test_dob_mismatch():
    r = _run(_reg(), _pan(dob="17/02/1979"), _exam(), _lab())
    assert r.rows["date_of_birth"][0]["result"] == "MISMATCH"
    assert r.outcome == O.MISMATCH and "Date of birth" in r.reason


def test_day_month_ambiguity_needs_manual_review():
    r = _run(_reg(), _pan(dob="09/03/1985"), _exam(), _lab())
    row = r.rows["date_of_birth"][0]
    assert row["result"] == "MANUAL_REVIEW_REQUIRED" and "swap" in row["reason"].lower()
    assert r.outcome == O.MANUAL_REVIEW_REQUIRED


def test_dob_from_identity_document_anchors_comparison_when_not_registered():
    r = _run(_reg(date_of_birth=None), _pan(), _exam(), _lab())
    assert r.rows["date_of_birth"][0]["result"] == "MATCH"  # compared with itself as the anchor
    assert "identity document" in r.rows["date_of_birth"][0]["reason"]
    assert [x["result"] for x in r.rows["age"]] == ["MATCH", "MATCH"]
    assert r.outcome == O.MATCH


def test_printed_age_far_from_dob_needs_review_and_declared_age_is_checked():
    r = _run(_reg(declared_age=41), _pan(), _exam(age=55), _lab())
    assert [x["result"] for x in r.rows["age"]] == ["MATCH", "MANUAL_REVIEW_REQUIRED", "MATCH"]
    assert r.rows["age"][0]["source"] == "application"
    assert r.outcome == O.MANUAL_REVIEW_REQUIRED


# ================================================================ gender / address
def test_gender_discrepancy_is_a_mismatch():
    r = _run(_reg(), _pan(), _exam(gender="Male"), _lab())
    assert _field(r, "gender")["result"] == "MISMATCH" and r.outcome == O.MISMATCH


def test_gender_without_registration_compares_documents():
    r = _run(_reg(gender=None), _pan(), _exam(), _lab(gender="Male"))
    assert _field(r, "gender")["result"] == "MANUAL_REVIEW_REQUIRED"


def test_address_overlap_scoring():
    aad = _doc([_page(AADHAAR_PAGE)], "aadhaar")
    assert _field(_run(_reg(address="12 Lake View Road, Indiranagar, Bengaluru, 560038"), aad, _exam(), _lab()),
                  "address")["result"] == "MATCH"
    far = _run(_reg(address="Flat 4, Marine Drive, Mumbai 400020"), aad, _exam(), _lab())
    assert _field(far, "address")["result"] == "MANUAL_REVIEW_REQUIRED"
    info = _run(_reg(), aad, _exam(), _lab())
    assert _field(info, "address")["result"] is None  # no registered address: shown, not scored
    assert info.outcome == O.MATCH


# ================================================================ missing / incomplete evidence
def test_missing_identity_document_is_unable_to_verify():
    r = _run(_reg(), _exam(), _lab())
    assert r.outcome == O.UNABLE_TO_VERIFY
    m = next(m for m in r.missing if m["item"] == "identity_document")
    assert m["required"] and "No identity document" in m["detail"] and m["pages"] == []
    assert r.reason == m["detail"]


def test_scanned_identity_document_is_reported_as_unreadable_not_absent():
    r = _run(_reg(), _doc(["", ""], "aadhaar", doc_id="scan1"), _exam(), _lab())
    m = next(m for m in r.missing if m["item"] == "identity_document")
    assert "no readable text" in m["detail"]
    assert m["pages"] == [{"document_id": "scan1", "page": 1}, {"document_id": "scan1", "page": 2}]
    assert r.outcome == O.UNABLE_TO_VERIFY


def test_incomplete_medical_report_without_name_is_reported():
    r = _run(_reg(), _pan(), _doc(["BIOCHEMISTRY - SYNTHETIC LAB\nSerum Creatinine 0.9 mg/dl 0.2 - 1.2"], "lab_report"))
    assert [m["item"] for m in r.missing] == ["name_on_medical_report"]
    assert r.outcome == O.UNABLE_TO_VERIFY and "cannot be linked" in r.reason


def test_no_medical_report_is_noted_but_not_required():
    r = _run(_reg(), _pan())
    m = next(m for m in r.missing if m["item"] == "medical_report")
    assert m["required"] is False
    assert r.outcome == O.MATCH


def test_no_dob_anywhere_is_unable_to_verify():
    r = _run(_reg(date_of_birth=None), _exam(), _lab(),
             _doc(["PERMANENT ACCOUNT NUMBER CARD (SYNTHETIC SPECIMEN)\nName: Kavya Rao"], "pan_card"))
    assert "date_of_birth" in [m["item"] for m in r.missing]
    assert r.outcome == O.UNABLE_TO_VERIFY


# ================================================================ multiple identity documents / numbers
def test_multiple_identity_documents_are_all_compared():
    aad = _doc([_page(AADHAAR_PAGE)], "aadhaar")
    r = _run(_reg(), _pan(), aad, _exam(), _lab())
    assert len(_field(r, "name")["sources"]["identity_document"]) == 2
    assert r.outcome == O.MATCH
    labels = {x["label"] for x in r.rows["id_number"]}
    assert labels == {"pan_number", "aadhaar_number"}
    assert all(x["verification_level"] == "format_only" for x in r.rows["id_number"])


def test_identity_numbers_are_masked_and_compared_by_fingerprint():
    reg = _reg(identifiers={"pan_number": {"masked": "XXXXX4417D", "sha256": fingerprint("pan_number", PAN)}})
    r = _run(reg, _pan(), _exam(), _lab())
    row = r.rows["id_number"][0]
    assert row["result"] == "MATCH" and PAN not in str(r.rows) and PAN not in str(r.fields)
    other = _run(reg, _pan(pan="KQZPR9921D"), _exam(), _lab())
    assert other.rows["id_number"][0]["result"] == "MISMATCH" and other.outcome == O.MISMATCH
    aad = _run(_reg(), _doc([_page(AADHAAR_PAGE)], "aadhaar"), _exam(), _lab())
    assert AADHAAR not in str(aad.rows) and AADHAAR[:8] not in str(aad.rows)


def test_conflicting_numbers_across_identity_documents_are_a_mismatch():
    r = _run(_reg(), _pan(), _pan(pan="KQZPR9921D"), _exam(), _lab())
    conflict = next(x for x in r.rows["id_number"] if x.get("documents"))
    assert conflict["result"] == "MISMATCH" and len(conflict["documents"]) == 2
    assert r.outcome == O.MISMATCH


def test_malformed_identity_number_needs_review():
    r = _run(_reg(), _doc([_page(AADHAAR_PAGE, aadhaar="4973 1852 0164")], "aadhaar"), _exam(), _lab())
    assert r.rows["id_number"][0]["result"] == "MANUAL_REVIEW_REQUIRED"


# ================================================================ helpers
def test_combine_precedence():
    assert combine([]) == O.UNABLE_TO_VERIFY
    assert combine(["MATCH", "MISMATCH", "MANUAL_REVIEW_REQUIRED"]) == O.MISMATCH
    assert combine(["MATCH", "MANUAL_REVIEW_REQUIRED"]) == O.MANUAL_REVIEW_REQUIRED
    assert combine(["MATCH", "UNABLE_TO_VERIFY"]) == O.PARTIAL_MATCH
    assert combine(["UNABLE_TO_VERIFY"]) == O.UNABLE_TO_VERIFY
    assert combine(["MATCH", "MATCH"]) == O.MATCH


@pytest.mark.parametrize("ptype,src", [("aadhaar", "identity_document"), ("pan_card", "identity_document"),
                                       ("lab_report", "lab_report"), ("ecg_report", "medical_report"),
                                       ("medical_examination_report", "medical_report"), ("invoice", None)])
def test_page_sources(ptype, src):
    assert source_of(ptype) == src


def test_summary_states_format_only_checks():
    r = _run(_reg(), _pan(), _exam(), _lab())
    assert "not with the issuing authority" in r.summary
    assert r.reference["verifier"] == "applicant-identity/1" and r.reference["source"] == "applicant registration"


# ================================================================ API
def _pdf(tmp_path_factory, pages) -> bytes:
    sys.path.insert(0, str(SAMPLES))
    import generate  # type: ignore

    return generate.build_medical(tmp_path_factory.mktemp("idv") / "pack.pdf", pages).read_bytes()


@pytest.fixture(scope="module")
def combined_pdf(tmp_path_factory) -> bytes:
    return _pdf(tmp_path_factory, None)  # synthetic pack: scanned cover, PAN, ECG, exam, lab tables (Kavya Rao)


def _applicant(client, *, name: str = "Kavya Rao", dob: str | None = "1985-09-03", gender: str | None = "female",
               pan: str | None = None) -> dict:
    customer = {"full_name": name} | ({"date_of_birth": dob} if dob else {}) | ({"gender": gender} if gender else {}) \
        | ({"pan_number": pan} if pan else {})
    r = client.post("/api/v1/applicants", headers=UW, json={"customer": customer, "product_code": "TERM-LIFE-DEMO"})
    assert r.status_code == 201, r.text
    return r.json()


def _upload(client, app_id: str, data: bytes, document_type: str | None = None) -> None:
    form = {"application_id": app_id} | ({"document_type": document_type} if document_type else {})
    r = client.post("/api/v1/medical/documents/upload", headers=UW, data=form,
                    files=[("files", ("pack.pdf", data, "application/pdf"))])
    assert r.status_code == 201, r.text


def _verify(client, app_id: str, headers=UW):
    return client.post(f"/api/v1/applicants/{app_id}/identity-verifications", headers=headers)


def test_api_run_retry_history_and_details(client, combined_pdf):
    app = _applicant(client, pan=PAN)
    _upload(client, app["id"], combined_pdf)
    first = _verify(client, app["id"])
    assert first.status_code == 201, first.text
    v = first.json()
    assert v["outcome"] == "MATCH" and v["version"] == 1 and v["reused"] is False
    assert v["review_status"] == "not_required" and v["status"] == "verified"
    name = next(f for f in v["field_results"] if f["field"] == "name")
    pages = sorted(r["page"] for s in ("identity_document", "medical_report", "lab_report") for r in name["sources"][s])
    assert pages[0] == 2  # PAN page of the pack; the scanned cover (page 1) carries no identity text
    pan_row = next(r for r in v["document_numbers"] if r["label"] == "pan_number")
    assert pan_row["result"] == "MATCH" and PAN not in str(v)

    # retry without changes: same row, 200, no duplicate
    again = _verify(client, app["id"])
    assert again.status_code == 200 and again.json()["id"] == v["id"] and again.json()["reused"] is True
    with SessionLocal() as db:
        assert db.query(IdentityVerification).filter_by(application_id=uuid.UUID(app["id"])).count() == 1

    hist = client.get(f"/api/v1/applicants/{app['id']}/identity-verifications", headers=UW).json()
    assert [h["version"] for h in hist] == [1] and hist[0]["discrepancy_count"] == 0
    latest = client.get(f"/api/v1/applicants/{app['id']}/identity-verifications/latest", headers=UW).json()
    assert latest["id"] == v["id"]
    comps = client.get(f"/api/v1/applicants/{app['id']}/identity-verifications/{v['id']}/comparisons", headers=UW).json()
    assert [c["field"] for c in comps] == ["name", "date_of_birth", "gender", "age", "address", "id_number"]
    disc = client.get(f"/api/v1/applicants/{app['id']}/identity-verifications/{v['id']}/discrepancies", headers=UW).json()
    assert disc == {"outcome": "MATCH", "discrepancies": [], "missing": []}


def test_api_changed_inputs_create_new_version_and_keep_history(client, combined_pdf, tmp_path_factory):
    app = _applicant(client)
    _upload(client, app["id"], combined_pdf)
    v1 = _verify(client, app["id"]).json()
    lab = _pdf(tmp_path_factory, [("text", ["BIOCHEMISTRY - SYNTHETIC LAB", "Patient Name: Suresh Iyer"])])
    _upload(client, app["id"], lab, "lab_report")
    r = _verify(client, app["id"])
    assert r.status_code == 201
    v2 = r.json()
    assert (v2["version"], v2["outcome"], v2["review_status"]) == (2, "MISMATCH", "pending")
    d = next(x for x in v2["discrepancies"] if x["field"] == "name" and x["result"] == "MISMATCH")
    assert d["source"] == "lab_report" and d["page"] == 1 and d["filename"] == "pack.pdf"
    hist = client.get(f"/api/v1/applicants/{app['id']}/identity-verifications", headers=UW).json()
    assert [h["version"] for h in hist] == [2, 1] and hist[1]["outcome"] == v1["outcome"]
    old = client.get(f"/api/v1/applicants/{app['id']}/identity-verifications/{v1['id']}", headers=UW).json()
    assert old["outcome"] == v1["outcome"]  # earlier versions are preserved


def test_api_missing_identity_document(client, tmp_path_factory):
    app = _applicant(client)
    _upload(client, app["id"], _pdf(tmp_path_factory, [("text", _page(EXAM_PAGE).split("\n"))]),
            "medical_examination_report")
    v = _verify(client, app["id"]).json()
    assert v["outcome"] == "UNABLE_TO_VERIFY" and v["missing_required"] >= 1
    assert any(m["item"] == "identity_document" for m in v["missing"])


def test_api_permissions(client, combined_pdf):
    app = _applicant(client)
    assert _verify(client, app["id"], ANALYST).status_code == 403  # no medical:read
    assert client.get(f"/api/v1/applicants/{app['id']}/identity-verifications", headers=ANALYST).status_code == 403
    assert client.get(f"/api/v1/applicants/{app['id']}/identity-verifications",
                      headers=as_user("viewer@test.dev")).status_code == 403
    assert client.get(f"/api/v1/applicants/{app['id']}/identity-verifications/latest", headers=UW).json() is None
    other = _applicant(client)
    _upload(client, other["id"], combined_pdf)
    vid = _verify(client, other["id"]).json()["id"]
    assert client.get(f"/api/v1/applicants/{app['id']}/identity-verifications/{vid}", headers=UW).status_code == 404


def test_audit_records_outcome_without_identity_values(client, combined_pdf):
    app = _applicant(client, pan=PAN)
    _upload(client, app["id"], combined_pdf)
    v = _verify(client, app["id"]).json()
    client.get(f"/api/v1/applicants/{app['id']}/identity-verifications/{v['id']}/comparisons", headers=UW)
    with SessionLocal() as db:
        logs = db.query(AuditLog).filter(AuditLog.entity_id == app["id"],
                                         AuditLog.action.in_(["applicant_identity_verified", "applicant_identity_viewed"])).all()
        assert {log.action for log in logs} == {"applicant_identity_verified", "applicant_identity_viewed"}
        text = str([log.data for log in logs])
        assert "Kavya" not in text and "1985" not in text and "4417" not in text
        run = next(log for log in logs if log.action == "applicant_identity_verified")
        assert run.data["outcome"] == "MATCH"


def test_identity_numbers_withheld_without_biometric_view(client, combined_pdf):
    app = _applicant(client, pan=PAN)
    _upload(client, app["id"], combined_pdf)
    vid = _verify(client, app["id"]).json()["id"]
    with SessionLocal() as db:
        iv = db.get(IdentityVerification, uuid.UUID(vid))
        out = visible(iv, SimpleNamespace(role=UserRole.VIEWER))
        assert out["reference"]["identifiers"] == {"pan_number": WITHHELD}
        assert {r["value"] for r in out["document_numbers"]} == {WITHHELD}
        f = next(f for f in out["field_results"] if f["field"] == "id_number")
        assert f["registration"] == WITHHELD and "4417" not in str(f)
        assert "4417" in str(visible(iv, SimpleNamespace(role=UserRole.UNDERWRITER))["document_numbers"])  # masked only


def test_medical_assessment_runs_identity_stage_and_links_it(client, combined_pdf):
    app = _applicant(client)
    _upload(client, app["id"], combined_pdf)
    a = client.post("/api/v1/medical/assessments", headers=UW, json={"application_id": app["id"]})
    assert a.status_code == 201, a.text
    stage = a.json()["stages"]["identity"]
    assert stage["status"] == "completed" and stage["outcome"] == "MATCH" and stage["version"] == 1
    latest = client.get(f"/api/v1/applicants/{app['id']}/identity-verifications/latest", headers=UW).json()
    assert latest["id"] == stage["identity_verification_id"] and latest["assessment_id"] == a.json()["id"]
    # a direct run afterwards reuses the stage's verification
    assert _verify(client, app["id"]).status_code == 200


def test_claims_identity_rows_are_unaffected(client):
    with SessionLocal() as db:
        rows = db.query(IdentityVerification).filter(IdentityVerification.claim_id.isnot(None)).all()
        assert all(r.application_id is None for r in rows)
