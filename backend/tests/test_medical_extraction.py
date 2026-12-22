"""Phase 2: medical extraction. All inputs are synthetic; row formats mirror real laboratory,
ECG and medical-examination layouts (column tables rebuilt from PDF text layers)."""
from __future__ import annotations

import sys
from decimal import Decimal
from pathlib import Path

import pytest

from app.document_processing.classifier import detect_document_type
from app.document_processing.field_extraction import extract_fields
from app.document_processing.ocr import LocalOCR
from app.medical.extraction import (
    ExtractedTest,
    calculate_bmi,
    extract_medical,
    parse_cells,
    parse_lab_line,
    parse_reference,
    parse_reference_cell,
    to_decimal,
)

SAMPLES = Path(__file__).resolve().parents[2] / "sample_documents"


# ---------------------------------------------------------------- reference intervals
@pytest.mark.parametrize("text,lo,hi,lo_inc,hi_inc", [
    ("0.2 - 1.2", "0.2", "1.2", True, True),
    ("13.0-17.0", "13.0", "17.0", True, True),
    ("0.2 to 1.2 mg/dL", "0.2", "1.2", True, True),
    ("<200", None, "200", True, False),
    ("<= 200", None, "200", True, True),
    ("up to 1.2", None, "1.2", True, True),
    (">/=240", "240", None, True, True),
    ("> 40", "40", None, False, True),
])
def test_parse_reference(text, lo, hi, lo_inc, hi_inc):
    r = parse_reference(text)
    assert r["min"] == (Decimal(lo) if lo else None) and r["max"] == (Decimal(hi) if hi else None)
    assert (r["min_inc"], r["max_inc"]) == (lo_inc, hi_inc)


def test_parse_reference_rejects_reversed_and_missing():
    assert parse_reference("5 - 1") is None
    assert parse_reference("see note") is None


def test_category_reference_uses_only_the_desirable_category():
    ref, notes = parse_reference_cell("Desirable : <200")
    assert ref["max"] == Decimal("200") and ref["max_inc"] is False
    assert "Desirable" in notes[0]
    ref, notes = parse_reference_cell("Borderline: 200-239")
    assert ref is None and "not a reference interval" in notes[0]
    ref, _ = parse_reference_cell("Optimal->0.4")
    assert ref["min"] == Decimal("0.4") and ref["max"] is None


def test_to_decimal_handles_separators():
    assert to_decimal("1,234.5") == Decimal("1234.5")
    assert to_decimal("0,94") == Decimal("0.94")
    assert to_decimal("abc") is None


# ---------------------------------------------------------------- table rows (column cells)
def test_cell_row_with_unit_and_range():
    t = parse_cells("Serum Creatinine    0.94    mg/dl    0.2 - 1.2")
    assert (t.test_code, t.value, t.unit, t.reference_min, t.reference_max) == (
        "creatinine", Decimal("0.94"), "mg/dl", Decimal("0.2"), Decimal("1.2"))
    assert t.result_type == "numeric"


def test_cell_row_exponent_unit():
    t = parse_cells("Total Leucocyte Count (TLC)    8.2    10^3/uL    4.0-10.0")
    assert t.unit == "10^3/uL" and t.reference_max == Decimal("10.0")


def test_cell_row_without_reference_is_kept_without_inventing_one():
    t = parse_cells("GFR, ESTIMATED    116.82    mL/min/1.73m2")
    assert t.test_code == "egfr" and t.value == Decimal("116.82")
    assert t.reference_min is None and t.reference_max is None and t.reference_text is None


def test_cell_row_unit_mismatch_keeps_both_units():
    t = parse_cells("Glucose, Fasting    5.4    mmol/L    70 - 100 mg/dl")
    assert t.test_code == "fasting_blood_sugar"
    assert t.unit == "mmol/L" and t.reference_unit == "mg/dl"  # no conversion; the validator decides


def test_random_glucose_is_not_fasting_blood_sugar():
    assert parse_cells("Glucose, Random    101    mg/dl    70 - 140").test_code == "glucose_random"


def test_serum_prefix_maps_to_known_test():
    assert parse_cells("Serum HDL Cholesterol    38.0    mg/dl    40 - 60").test_code == "hdl"
    assert parse_cells("LDL/HDL Cholesterol Ratio    3.57    Ratio    Desirable/Low Risk: 0.5-3.0").test_code != "ldl"


def test_qualitative_and_range_results():
    q = parse_cells("HIV I and II Antibodies    Non Reactive    Non Reactive")
    assert q.result_type == "qualitative" and q.value is None and q.reference_text == "Non Reactive"
    r = parse_cells("Pus Cells    1-2    /HPF    0 - 5")
    assert r.result_type == "range" and r.value is None and r.unit == "/HPF"
    assert "range" in r.notes[0]


@pytest.mark.parametrize("line", [
    "Non diabetic    <5.7",                       # interpretation table
    "At Risk (Prediabetes)    5.7 - 6.4",
    "Diagnosing Diabetes    >= 6.5",
    "Method: Enzymatic    Borderline: 200-239",    # method line with a continuation category
    "17-24    93-131    -",                       # eGFR age table
    "Age/Gender    : 23Y 4M 14D /Male",
    "Sample Type    : Serum    Report Status    : Final Report",
])
def test_non_result_rows_are_ignored(line):
    assert parse_lab_line(line) is None


# ---------------------------------------------------------------- single-line rows
def test_same_line_row():
    t = parse_lab_line("Serum Creatinine: 0.94 mg/dL (0.2 - 1.2)")
    assert t.value == Decimal("0.94") and t.reference_max == Decimal("1.2")


@pytest.mark.parametrize("line", [
    "EGFR-National kidney Disease Education program recommends the use of MDRD equation in adults (>=20 years) with",
    "Volume (MCV) by RBC count is less than 13, Beta Thalassemia Trait is more likely; if greater than 13, IDA",
    "eGFR in adults (>=20 years)",
])
def test_prose_is_not_a_result(line):
    assert parse_lab_line(line) is None


# ---------------------------------------------------------------- vitals and BMI
def test_bmi_only_with_known_units():
    h = ExtractedTest("height", "Height", "vital", "165", Decimal("165"), "cm", confidence=0.9)
    w = ExtractedTest("weight", "Weight", "vital", "70", Decimal("70"), "kg", confidence=0.9)
    bmi = calculate_bmi(h, w)
    assert bmi.value == Decimal("25.7") and bmi.reference_min is None and bmi.method == "calculated"
    assert calculate_bmi(ExtractedTest("height", "Height", "vital", "165", Decimal("165"), None), w) is None
    assert calculate_bmi(h, None) is None


def test_age_gender_lab_header():
    f = extract_fields("Age/Gender    : 41Y 2M 3D /Female    Sample Collected On    : 01/Dec/2026")
    assert f["age"]["value"] == 41 and f["gender"]["value"] == "female"


# ---------------------------------------------------------------- full pipeline on the synthetic combined PDF
@pytest.fixture(scope="module")
def synthetic_pdf(tmp_path_factory) -> Path:
    sys.path.insert(0, str(SAMPLES))
    import generate  # type: ignore

    return generate.build_medical(tmp_path_factory.mktemp("med") / "synthetic_medical_combined.pdf")


@pytest.fixture(scope="module")
def extracted(synthetic_pdf):
    ocr = LocalOCR()._pdf(synthetic_pdf.read_bytes())
    meta = []
    for m, text in zip(ocr.page_meta, ocr.pages):
        dt, score = detect_document_type(text) if text.strip() else (None, 0.0)
        meta.append({**m, "detected_type": dt.value if dt and score >= 0.34 else None})
    doc = {"id": "doc-1", "document_type": "medical_report", "page_texts": ocr.pages, "page_meta": meta,
           "ocr_confidence": ocr.confidence, "extracted_fields": extract_fields(ocr.text, ocr.confidence, pages=ocr.pages)}
    return ocr, extract_medical([doc])


def test_layout_text_rebuilds_table_columns(extracted):
    ocr, _ = extracted
    assert any(line.split() == ["Serum", "Creatinine", "0.94", "mg/dl", "0.2", "-", "1.2"] and "    " in line
               for line in ocr.pages[4].splitlines())
    assert ocr.page_meta[0]["source"] != "text_layer" and ocr.pages[0].strip() == ""


def test_pages_are_classified_and_reported(extracted):
    _, out = extracted
    d = out["documents"][0]
    assert d["unreadable_pages"] == [1]       # scanned page: reported, never guessed
    assert d["non_medical_pages"] == [2]      # bundled ID page: not parsed for tests


def test_extracted_tests(extracted):
    _, out = extracted
    by = {t.test_code: t for t in out["tests"]}
    assert by["creatinine"].page == 5 and by["creatinine"].source_line.startswith("Serum Creatinine")
    assert by["ldl"].reference_max == Decimal("100") and by["ldl"].reference_max_inclusive is False
    assert by["serum_potassium"].reference_min is None and by["serum_potassium"].reference_max is None
    assert {"height", "weight", "bp_systolic", "bp_diastolic", "pulse_rate", "bmi"} <= by.keys()
    assert by["bmi"].section == "derived"
    assert "glucose_random" in by and by["fasting_blood_sugar"].unit == "mmol/L"
    assert not {"non_diabetic", "at_risk_prediabetes", "diagnosing_diabetes"} & by.keys()
    assert all(0 < t.confidence <= 1 for t in out["tests"])
    assert len({(t.document_id, t.page, t.test_code, t.occurrence) for t in out["tests"]}) == len(out["tests"])


def test_ecg_measurements_and_interpretation(extracted):
    _, out = extracted
    kinds = {e["kind"]: e for e in out["ecg"]}
    assert kinds["measurements"]["parameters"]["QRSD"] == "84ms" and kinds["measurements"]["page"] == 3
    assert kinds["interpretation"]["text"].startswith("Sinus Rhythm")
    assert not any("Disclaimer" in e.get("text", "") for e in out["ecg"])


def test_no_tests_from_non_medical_documents():
    doc = {"id": "x", "document_type": "pan_card", "page_texts": ["Serum Creatinine    0.94    mg/dl    0.2 - 1.2"]}
    assert extract_medical([doc])["tests"] == []
