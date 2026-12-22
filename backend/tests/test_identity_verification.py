"""Identity validation agent: name matching, DOB, document numbers, missing information."""
from datetime import date

import pytest

from app.document_processing.field_extraction import extract_fields
from app.models.enums import IdentityStatus, MatchLevel
from app.verification.id_numbers import (
    validate_aadhaar,
    validate_driving_licence,
    validate_pan,
    validate_passport,
    validate_vehicle_registration,
    validate_voter_id,
    verhoeff_check_digit,
)
from app.verification.identity import IdentityVerifier, match_dob, match_names

from .conftest import make_doc


# ----------------------------------------------------------------------------- names
@pytest.mark.parametrize("a,b,level", [
    ("Naveen Reddy", "Naveen Reddy", MatchLevel.EXACT),
    ("NAVEEN  REDDY", "Mr. Naveen Reddy", MatchLevel.EXACT),
    ("Reddy Naveen", "Naveen Reddy", MatchLevel.REORDERED),
    ("N. Reddy", "Naveen Reddy", MatchLevel.INITIALS),
    ("Naveen K Reddy", "Naveen Kumar Reddy", MatchLevel.INITIALS),
    ("Naveen Reddi", "Naveen Reddy", MatchLevel.SPELLING_VARIANT),
    ("Mohammed Imran", "Mohammad Imran", MatchLevel.SPELLING_VARIANT),
    ("Lakshmi Iyer", "Laxmi Iyer", MatchLevel.SPELLING_VARIANT),
    ("Sheetal Patil", "Shital Patil", MatchLevel.SPELLING_VARIANT),
    ("Naveen Reddy", "Naveen Kumar Reddy", MatchLevel.PARTIAL),
    # different people must NOT be treated as variants
    ("Naveen Reddy", "Naveen Kumar", MatchLevel.MISMATCH),
    ("Kiran Rao", "Karan Rao", MatchLevel.MISMATCH),
    ("Arjun Mehta", "Arun Mehta", MatchLevel.MISMATCH),
    ("Ramesh Iyer", "Rajesh Iyer", MatchLevel.MISMATCH),
    ("Priya Sharma", "Rahul Verma", MatchLevel.MISMATCH),
    ("", "Naveen Reddy", MatchLevel.MISSING),
])
def test_name_matching(a, b, level):
    assert match_names(a, b).level == level


def test_name_matching_is_symmetric():
    for a, b in [("N. Reddy", "Naveen Reddy"), ("Naveen Reddy", "Naveen Kumar Reddy"), ("Kiran Rao", "Karan Rao")]:
        assert match_names(a, b).level == match_names(b, a).level


# ----------------------------------------------------------------------------- DOB
def test_dob_matching():
    assert match_dob("1990-08-14", "1990-08-14")[0] == MatchLevel.EXACT
    assert match_dob("1990-08-04", "1990-04-08")[0] == "possible_format_swap"
    assert match_dob("1990-08-14", "1991-08-14")[0] == MatchLevel.MISMATCH
    assert match_dob("1990-08-14", "1990", year_only=True)[0] == MatchLevel.PARTIAL
    assert match_dob(None, "1990-08-14")[0] == MatchLevel.MISSING


# ----------------------------------------------------------------------------- document numbers
def test_aadhaar_verhoeff():
    base = "23456789012"
    valid = base + verhoeff_check_digit(base)
    assert validate_aadhaar(valid).valid is True
    assert validate_aadhaar(valid[:-1] + str((int(valid[-1]) + 1) % 10)).valid is False
    assert validate_aadhaar("1234 5678 9012").valid is False  # cannot start with 0/1
    assert validate_aadhaar("XXXX XXXX 0124").valid is None  # masked: not evaluable
    assert validate_aadhaar(valid).value_masked == f"XXXX XXXX {valid[-4:]}"


def test_pan():
    r = validate_pan("ABCPR1234K", "Naveen Reddy")
    assert r.valid and r.value_masked == "ABXXX1234K"
    assert validate_pan("ABCCR1234K").valid is False  # 4th char C = company, not individual
    assert validate_pan("ABC1234K").valid is False
    # surname-initial check is informational only (name order varies on documents)
    assert validate_pan("ABCPZ1234K", "Naveen Reddy").valid is True


def test_other_numbers():
    assert validate_driving_licence("KA05 2019 0012345").valid
    assert not validate_driving_licence("ZZ05 2019 0012345").valid
    assert validate_passport("K1234567").valid and not validate_passport("Q1234567").valid
    assert validate_voter_id("ABC1234567").valid and not validate_voter_id("AB1234567").valid
    assert validate_vehicle_registration("KA 05 MN 4321").valid and validate_vehicle_registration("22BH1234AA").valid
    assert all(c.verification_level == "format_only" for c in [validate_passport("K1234567"), validate_pan("ABCPR1234K")])


# ----------------------------------------------------------------------------- extraction feeding identity
ID_TEXT = "Name: Naveen Reddy\nDate of Birth: 14/08/1990\nAddress: 12 MG Road, Bengaluru\nAadhaar No: 2345 6789 0124\n"


def test_extraction_masks_aadhaar_and_keeps_page():
    f = extract_fields("", 1.0, pages=["cover page", ID_TEXT])
    a = f["aadhaar_number"]
    assert a["value"] == "XXXX XXXX 0124" and a["masked"] and a["checksum_valid"] is True
    assert "2345" not in str(a)  # clear number never stored
    assert a["page"] == 2 and f["full_name"]["page"] == 2 and f["date_of_birth"]["value"] == "1990-08-14"


def test_generic_name_label_does_not_swallow_other_labels():
    f = extract_fields("Name of the Insured: Priya Sharma\n")
    assert "full_name" not in f and f["insured_name"]["value"] == "Priya Sharma"


# ----------------------------------------------------------------------------- verifier
REF = {"full_name": "Naveen Reddy", "date_of_birth": "1990-08-14", "source": "customer record"}


def _id_docs(**over):
    aadhaar = make_doc("aad", "aadhaar", {"full_name": "Naveen Reddy", "date_of_birth": "1990-08-14", "address": "12 MG Road"})
    aadhaar["extracted_fields"]["aadhaar_number"] = {"value": "XXXX XXXX 0124", "confidence": 0.9, "page": 1,
                                                     "checksum_valid": True, "fingerprint": "fp-a", "masked": True}
    pan = make_doc("pan", "pan_card", {"full_name": over.get("pan_name", "Naveen Reddy"), "date_of_birth": over.get("pan_dob", "1990-08-14"),
                                       "pan_number": "ABCPR1234K"})
    return [aadhaar, pan]


def test_requirements_example_flags_medical_bill_with_page_reference():
    bill = make_doc("bill", "hospital_bill", {"patient_name": "Naveen Kumar"})
    bill["extracted_fields"]["patient_name"]["page"] = 2
    policy = make_doc("pol", "policy_document", {"insured_name": "Naveen Reddy"})
    r = IdentityVerifier(category="health", reference=REF, documents=_id_docs() + [policy, bill]).run()
    assert r.status == IdentityStatus.MISMATCH
    row = next(x for x in r.name_comparisons if x["document_id"] == "bill" and not x.get("pairwise"))
    assert row["level"] == "mismatch" and row["page"] == 2 and row["value"] == "Naveen Kumar"
    assert "dependant" in row["explanation"]  # explains a legitimate reason
    assert any(x.get("pairwise") and x["against_value"] == "Naveen Kumar" for x in r.name_comparisons)


def test_clean_identity_is_verified():
    r = IdentityVerifier(category="health", reference=REF, documents=_id_docs()).run()
    assert r.status == IdentityStatus.VERIFIED, r.to_dict()


def test_minor_variation_is_not_a_mismatch():
    r = IdentityVerifier(category="health", reference=REF, documents=_id_docs(pan_name="Naveen Reddi")).run()
    assert r.status == IdentityStatus.VERIFIED_WITH_VARIATIONS


def test_low_confidence_read_is_unverified_not_mismatch():
    docs = _id_docs()
    docs.append(make_doc("blurry", "voter_id", {"full_name": "Nxvccn Rcddy"}, conf=0.3))
    r = IdentityVerifier(category="health", reference=REF, documents=docs).run()
    row = next(x for x in r.name_comparisons if x["document_id"] == "blurry" and not x.get("pairwise"))
    assert row["level"] == "unverified" and r.status == IdentityStatus.VERIFIED_WITH_VARIATIONS


def test_dob_mismatch_and_swap():
    assert IdentityVerifier(category="health", reference=REF, documents=_id_docs(pan_dob="1991-08-14")).run().status == IdentityStatus.MISMATCH
    swap = IdentityVerifier(category="health", reference={**REF, "date_of_birth": "1990-08-04"},
                            documents=_id_docs(pan_dob="1990-04-08")).run()
    assert any(x["level"] == "possible_format_swap" for x in swap.dob_comparisons)


def test_missing_identity_documents():
    r = IdentityVerifier(category="vehicle", reference=REF, documents=[make_doc("rc", "vehicle_registration", {})]).run()
    items = {m["item"] for m in r.missing}
    assert r.status == IdentityStatus.INSUFFICIENT
    assert {"government_photo_id", "driving_licence_number"} <= items


def test_conflicting_aadhaar_numbers_across_documents():
    docs = _id_docs()
    other = make_doc("aad2", "id_proof", {"full_name": "Naveen Reddy"})
    other["extracted_fields"]["aadhaar_number"] = {"value": "XXXX XXXX 9999", "confidence": 0.9, "page": 1,
                                                   "checksum_valid": True, "fingerprint": "fp-b"}
    r = IdentityVerifier(category="health", reference=REF, documents=docs + [other]).run()
    assert any(x["document_type"] == "multiple" and x["level"] == "mismatch" for x in r.document_numbers)


def test_customer_record_identifier_mismatch():
    r = IdentityVerifier(category="health", reference=REF, documents=_id_docs(),
                         known_identifiers={"aadhaar_number": {"sha256": "different"}}).run()
    row = next(x for x in r.document_numbers if x["field"] == "aadhaar_number")
    assert row["matches_customer_record"] is False and row["level"] == "mismatch"


def test_expired_identity_document():
    docs = _id_docs()
    docs.append(make_doc("pp", "passport", {"full_name": "Naveen Reddy", "passport_number": "K1234567", "expiry_date": "2025-01-01"}))
    r = IdentityVerifier(category="travel", reference=REF, documents=docs, today=date(2026, 12, 21)).run()
    assert any(x["field"] == "expiry_date" and x["level"] == "mismatch" for x in r.document_numbers)


# ----------------------------------------------------------------------------- classification
def test_identity_document_classification_and_category_hint():
    from app.document_processing.classifier import category_hint, detect_document_type
    from app.models.enums import DocumentType, InsuranceCategory

    t, conf = detect_document_type("Government of India\nUnique Identification Authority of India\nAadhaar\n"
                                   "Name: Naveen Reddy\nDOB: 14/08/1990\n2345 6789 0124")
    assert t == DocumentType.AADHAAR and conf > 0.34
    t, _ = detect_document_type("INCOME TAX DEPARTMENT\nPermanent Account Number Card\nABCPR1234K")
    assert t == DocumentType.PAN_CARD
    assert category_hint(DocumentType.HOSPITAL_BILL, "") == InsuranceCategory.HEALTH
    assert category_hint(DocumentType.AADHAAR, "") is None  # identity docs belong to every category
    assert category_hint(None, "garage estimate for vehicle repair, vehicle towing") == InsuranceCategory.VEHICLE
