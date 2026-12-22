from app.document_processing.classifier import detect_document_type
from app.document_processing.cross_validation import CrossValidator
from app.document_processing.field_extraction import extract_fields, normalize_person_name, parse_date
from app.fraud_detection.forensics import analyze_document
from app.models.enums import DocumentType

from .conftest import make_doc

BILL = """CITY CARE HOSPITAL - FINAL BILL
Bill No: CCH/IP/88213
Bill Date: 06/11/2026
Patient Name: Mrs. Priya Sharma   Age: 34
Policy No: HLT-2026-0001
Room Charges: 18,000.00
Grand Total: Rs. 84,500.00
"""


def test_extracts_core_fields():
    f = extract_fields(BILL)
    assert f["patient_name"]["value"] == "Priya Sharma"
    assert f["total_amount"]["value"] == "84500.00"
    assert f["document_date"]["value"] == "2026-11-06"
    assert f["policy_number"]["value"] == "HLT20260001"


def test_confidence_scales_with_ocr_quality():
    assert extract_fields(BILL, ocr_confidence=0.4)["total_amount"]["confidence"] < 0.4


def test_dates_and_names():
    assert parse_date("3 Nov 2026").isoformat() == "2026-11-03"
    assert parse_date("31/02/2026") is None
    assert normalize_person_name("Dr. RAJ  kumar  S/O Mohan") == "Raj Kumar"


def test_classifier():
    t, score = detect_document_type("DISCHARGE SUMMARY date of discharge condition at discharge stable")
    assert t == DocumentType.DISCHARGE_SUMMARY and score > 0.5
    assert detect_document_type("hi")[0] is None


def test_low_confidence_mismatch_is_data_quality_not_inconsistency(health_claim, health_policy):
    doc = make_doc("d1", "hospital_bill", {"patient_name": "Pnya Shanna"}, conf=0.3)
    kinds = {f.kind.value for f in CrossValidator(health_claim, health_policy, [doc]).run()}
    assert "data_quality" in kinds
    assert "inconsistency" not in kinds


def test_confident_mismatch_is_inconsistency(health_claim, health_policy):
    doc = make_doc("d1", "hospital_bill", {"patient_name": "Rahul Verma"})
    found = CrossValidator(health_claim, health_policy, [doc]).run()
    assert any(f.code == "PATIENT_NAME_MISMATCH" and f.kind.value == "inconsistency" for f in found)


def test_identifier_formatting_differences_still_match(health_claim, health_policy):
    doc = make_doc("d1", "claim_form", {"policy_number": "HLT1"})
    found = CrossValidator({**health_claim, "policy_number": "HLT-1"}, health_policy, [doc]).run()
    assert [f.code for f in found] == ["POLICY_NUMBER_MATCH"]


def test_amount_exceeding_bills(health_claim, health_policy):
    doc = make_doc("d1", "hospital_bill", {"total_amount": "50000"})
    found = CrossValidator(health_claim, health_policy, [doc]).run()
    assert any(f.code == "AMOUNT_EXCEEDS_BILLS" for f in found)


def _pdf(producer: str) -> bytes:
    import pymupdf

    d = pymupdf.open()
    d.new_page().insert_text((50, 50), "Total: 1000")
    d.set_metadata({"producer": producer})
    return d.tobytes()


def test_forensics_flags_editor_but_never_certain():
    clean = analyze_document(_pdf("Hospital Billing System"), "application/pdf")
    edited = analyze_document(_pdf("Adobe Photoshop 25"), "application/pdf")
    assert clean["signals"] == [] and clean["tamper_risk"] == 0
    assert edited["signals"][0]["code"] == "PDF_EDITOR_SOFTWARE"
    assert "caveat" in edited["signals"][0]
    assert 0 < edited["tamper_risk"] < 0.95


def test_forensics_survives_corrupt_file():
    r = analyze_document(b"%PDF-garbage", "application/pdf")
    assert r["analyzed"] is False and r["tamper_risk"] == 0
