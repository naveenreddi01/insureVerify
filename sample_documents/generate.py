"""Generate synthetic sample claim documents (PDF) for demos and tests.

All people, policies, hospitals, identity numbers and amounts are fictitious. Identity
"specimens" are plain text pages clearly marked SYNTHETIC; they deliberately do not copy any
official card design, emblem or layout. The Aadhaar specimen number is checksum-valid only so
that the validator can be exercised. No face images are generated: photo verification is
tested with face-free images (expected outcome: no face detected) and with a fake provider.

    python sample_documents/generate.py            # writes PDFs next to this script
"""
from __future__ import annotations

import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent

# name -> (title, lines)
SAMPLES: dict[str, tuple[str, list[str]]] = {
    # ---------- Health claim: consistent ----------
    "health_claim_form.pdf": ("CLAIM FORM - HEALTH INSURANCE", [
        "Policy No: HLT-2026-0001",
        "Name of the Insured: Priya Sharma",
        "Patient Name: Priya Sharma",
        "Date of Admission: 03/11/2026",
        "Total Amount: Rs. 84,500.00",
        "Declaration by the insured: I declare the information is true.",
    ]),
    "health_hospital_bill.pdf": ("CITY CARE HOSPITAL - FINAL BILL", [
        "Hospital Name: City Care Hospital, Bengaluru",
        "Bill No: CCH/IP/88213",
        "Bill Date: 06/11/2026",
        "Patient Name: Mrs. Priya Sharma   Age: 34",
        "Policy No: HLT-2026-0001",
        "Room Charges: 18,000.00",
        "Surgery Charges: 52,000.00",
        "Pharmacy: 14,500.00",
        "Grand Total: Rs. 84,500.00",
    ]),
    "health_discharge_summary.pdf": ("DISCHARGE SUMMARY", [
        "City Care Hospital, Bengaluru",
        "Patient Name: Priya Sharma",
        "Date of Admission: 03/11/2026",
        "Date of Discharge: 06/11/2026",
        "Final Diagnosis: Acute appendicitis",
        "Course in hospital: Laparoscopic appendectomy performed. Uneventful recovery.",
        "Condition at discharge: Stable",
    ]),
    "health_id_proof.pdf": ("INCOME TAX DEPARTMENT - PERMANENT ACCOUNT NUMBER CARD", [
        "Name: Priya Sharma",
        "Date of Birth: 14/02/1992",
    ]),
    # ---------- Vehicle claim: inflated amount + mismatched registration ----------
    "vehicle_claim_form.pdf": ("CLAIM FORM - MOTOR OWN DAMAGE", [
        "Policy No: MOT-2026-0042",
        "Claimant Name: Arjun Mehta",
        "Date of Accident: 12/12/2026",
        "Registration No: KA 05 MN 4321",
    ]),
    "vehicle_rc.pdf": ("CERTIFICATE OF REGISTRATION", [
        "Registering Authority: RTO Bengaluru South",
        "Registration No: KA 05 MN 4321",
        "Chassis No: MA3EWDE1S00123456",
        "Engine No: K12MN1234567",
        "Owner: Arjun Mehta",
    ]),
    "vehicle_dl.pdf": ("DRIVING LICENCE", [
        "DL No: KA0520190012345",
        "Name: Arjun Mehta",
        "COV: LMV",
        "Valid Till: 22/08/2039",
    ]),
    "vehicle_repair_estimate.pdf": ("SPEEDFIX AUTO WORKSHOP - REPAIR ESTIMATE", [
        "Job Card / Estimate No: SF-7781",
        "Invoice Date: 14/12/2026",
        "Vehicle Registration No: KA 05 MN 4821",
        "Spare Parts: 38,200.00",
        "Labour Charges: 9,800.00",
        "Total Amount: 48,000.00",
    ]),
    # ---------- Identity set for the requirements example (Naveen Reddy) ----------
    "naveen_aadhaar.pdf": ("SYNTHETIC SPECIMEN - AADHAAR (NOT A REAL DOCUMENT)", [
        "Unique Identification Authority of India - test specimen",
        "Name: Naveen Reddy",
        "Date of Birth: 14/08/1990",
        "Address: 12 MG Road, Bengaluru, Karnataka 560001",
        "Aadhaar No: 2345 6789 0124",
    ]),
    "naveen_pan.pdf": ("SYNTHETIC SPECIMEN - PERMANENT ACCOUNT NUMBER (NOT A REAL DOCUMENT)", [
        "Income Tax Department - test specimen",
        "Name: Naveen Reddy",
        "Date of Birth: 14/08/1990",
        "PAN: ABCPR1234K",
    ]),
    "naveen_policy.pdf": ("POLICY SCHEDULE - CAREPLUS INDIVIDUAL (SYNTHETIC)", [
        "Policy No: HLT-2026-0101",
        "Name of the Insured: N. Reddy",
        "Sum Insured: 300,000",
        "Policy Period: 01/01/2026 to 31/12/2026",
    ]),
}

# Multi-page documents: name -> (title, [page lines, ...])
MULTIPAGE: dict[str, tuple[str, list[list[str]]]] = {
    "naveen_medical_bill.pdf": ("GREENLEAF HOSPITAL - FINAL BILL (SYNTHETIC)", [
        ["Hospital Name: Greenleaf Hospital, Bengaluru", "Bill No: GLH/IP/5521", "Bill Date: 10/12/2026"],
        ["Patient Name: Naveen Kumar", "Date of Admission: 07/12/2026", "Date of Discharge: 10/12/2026",
         "Grand Total: Rs. 42,300.00"],
    ]),
}


# Synthetic combined medical file modelled on the *structure* of insurer medical packs (cover
# photo page, ID page, ECG, medical examination report, laboratory report with column tables).
# Person, values and laboratory are fictitious; values are chosen to exercise edge cases:
# boundaries, below/above range, exclusive "<" limits, category ranges, unit mismatch, missing
# range, missing value, qualitative and range-valued results, interpretation tables, headings and
# prose that must be ignored.
COL = (40, 250, 330, 410)  # name | value | unit | reference
MEDICAL_PAGES: list[tuple[str, list]] = [
    ("scan", []),  # a scanned page without a text layer (e.g. a photograph)
    ("text", ["SYNTHETIC SPECIMEN - INCOME TAX DEPARTMENT PERMANENT ACCOUNT NUMBER CARD (NOT A REAL DOCUMENT)",
              "Name: Kavya Rao", "Date of Birth: 03/09/1985", "PAN: KQZPR4417D"]),
    ("text", ["ECG REPORT (SYNTHETIC)", "Name: Kavya Rao    Age: 41    Gender: Female",
              "AR: 72bpm    VR: 73bpm    QRSD: 84ms    QT: 360ms    QTcB: 395ms    PRI: 150ms    P-R-T: 45\u00b0 50\u00b0 40\u00b0",
              "Sinus Rhythm. Please correlate clinically.",
              "Disclaimer: Computerised interpretation must be confirmed by a qualified physician."]),
    ("text", ["MEDICAL EXAMINATION REPORT (SYNTHETIC)", "Name of the Life to be Assured: Kavya Rao",
              "Height: 165 cm", "Weight: 70 kg", "Blood Pressure: 128/84 mmHg", "Pulse Rate: 76 bpm"]),
    ("table", [
        "BIOCHEMISTRY - SYNTHETIC LAB (NOT A REAL LABORATORY)",
        "Age/Gender : 41Y 2M 3D /Female",
        ("Test Name", "Result", "Unit", "Bio. Ref. Interval"),
        "Creatinine",  # section heading: must not become a result
        ("Serum Creatinine", "0.94", "mg/dl", "0.2 - 1.2"),
        ("GFR, ESTIMATED", "98.40", "mL/min/1.73m2", ""),
        ("Total Cholesterol", "209.0", "mg/dl", "Desirable : <200"),
        ("Method: Enzymatic", "", "", "Borderline: 200-239"),
        ("Serum HDL Cholesterol", "38.0", "mg/dl", "40 - 60"),
        ("LDL Cholesterol Calculated", "100.0", "mg/dl", "Optimal : <100"),
        ("VLDL Cholesterol Calculated", "35.2", "mg/dl", "<30"),
        ("Glucose, Random", "101", "mg/dl", "70 - 140"),
        ("Glucose, Fasting", "5.4", "mmol/L", "70 - 100 mg/dl"),
        ("Haemoglobin (HB)", "12.0", "g/dL", "12.0-15.0"),
        ("Total Leucocyte Count (TLC)", "8.2", "10^3/uL", "4.0-10.0"),
        ("Serum Albumin", "3.1", "g/dl", "3.5 - 5.2"),
        ("Serum Potassium", "4.4", "", ""),
        ("Triglycerides", "", "mg/dl", "Desirable : <150"),  # value missing on the report
        ("Hba1c (Glycosylated Hemoglobin)", "6.1", "%", "4.2 - 5.7"),
        "INTERPRETATION:",
        ("Non diabetic", "<5.7", "", ""),
        ("At Risk (Prediabetes)", "5.7 - 6.4", "", ""),
        ("Diagnosing Diabetes", ">= 6.5", "", ""),
        "EGFR-National kidney Disease Education program recommends estimating GFR in adults (>=20 years) with kidney disease.",
        ("17-24", "93-131", "-", ""),
    ]),
    ("table", [
        "CLINICAL PATHOLOGY - SYNTHETIC LAB (NOT A REAL LABORATORY)",
        ("Colour", "Pale Yellow", "", "Pale Yellow"),
        ("Specific Gravity", "1.015", "", "1.001 - 1.035"),
        ("Pus Cells", "1-2", "/HPF", "0 - 5"),
        ("Urine Cotinine (Nicotine) Test", "Negative", "", "Negative"),
        ("HIV I and II Antibodies", "Non Reactive", "", "Non Reactive"),
        "The Mentzer Index is used to differentiate anaemias. If the value obtained by dividing MCV by RBC count is less than 13, see notes.",
    ]),
]


# Synthetic laboratory report with data-quality problems: the printed page numbering says "of 3"
# but page 2 is not in the file, one value is mis-printed as "1O.4" (letter O instead of zero),
# one result is not reported ("---"), and the platelet count uses Indian digit grouping.
INCOMPLETE_LAB_PAGES: list[tuple[str, list]] = [
    ("table", [
        "BIOCHEMISTRY - SYNTHETIC LAB (NOT A REAL LABORATORY)",
        "Patient Name: Arjun Mehta    Age/Gender : 38Y 1M 2D /Male",
        ("Test Name", "Result", "Unit", "Bio. Ref. Interval"),
        ("Serum Creatinine", "1O.4", "mg/dl", "0.2 - 1.2"),  # unreadable value: must never be corrected
        ("Haemoglobin (HB)", "13.1", "g/dL", "12.0-15.0"),
        ("Platelet Count", "2,10,000", "/cumm", "1,50,000 - 4,50,000"),
        "Page 1 of 3",
    ]),
    ("table", [
        "BIOCHEMISTRY - SYNTHETIC LAB (NOT A REAL LABORATORY)",
        ("Test Name", "Result", "Unit", "Bio. Ref. Interval"),
        ("HbA1c", "---", "%", "4.2 - 5.7"),  # result not reported
        ("Fasting Blood Sugar", "92", "mg/dl", "70 - 100"),
        "*** End of Report ***",
        "Page 3 of 3",
    ]),
]


def build_medical(path: Path, pages: list[tuple[str, list]] | None = None) -> Path:
    import pymupdf as fitz

    doc = fitz.open()
    for kind, lines in (MEDICAL_PAGES if pages is None else pages):
        page = doc.new_page()
        if kind == "scan":  # graphics only: no text layer, like a photographed page
            page.draw_rect(fitz.Rect(80, 80, 520, 700), color=(0.4, 0.4, 0.4), fill=(0.85, 0.85, 0.85))
            continue
        y = 60
        for line in lines:
            if isinstance(line, tuple):
                for x, cell in zip(COL, line):
                    if cell:
                        page.insert_text((x, y), cell, fontsize=9, fontname="helv")
            else:
                page.insert_text((40, y), line, fontsize=9, fontname="helv")
            y += 18
    doc.set_metadata({"producer": "InsureVerify sample generator", "creator": "InsureVerify"})
    doc.save(path)
    doc.close()
    return path


def build(out_dir: Path = HERE) -> list[Path]:
    import pymupdf as fitz

    paths = []
    for name, (title, lines) in SAMPLES.items():
        doc = fitz.open()
        page = doc.new_page()
        page.insert_text((60, 70), title, fontsize=14, fontname="helv")
        y = 110
        for line in lines:
            page.insert_text((60, y), line, fontsize=11, fontname="helv")
            y += 22
        doc.set_metadata({"producer": "InsureVerify sample generator", "creator": "InsureVerify"})
        path = out_dir / name
        doc.save(path)
        doc.close()
        paths.append(path)
    for name, (title, pages) in MULTIPAGE.items():
        doc = fitz.open()
        for i, lines in enumerate(pages):
            page = doc.new_page()
            page.insert_text((60, 70), f"{title} - page {i + 1}", fontsize=14, fontname="helv")
            for j, line in enumerate(lines):
                page.insert_text((60, 110 + 22 * j), line, fontsize=11, fontname="helv")
        doc.set_metadata({"producer": "InsureVerify sample generator", "creator": "InsureVerify"})
        doc.save(out_dir / name)
        doc.close()
        paths.append(out_dir / name)
    paths.append(build_medical(out_dir / "synthetic_medical_combined.pdf"))
    paths.append(build_medical(out_dir / "synthetic_lab_report_incomplete.pdf", INCOMPLETE_LAB_PAGES))
    return paths


if __name__ == "__main__":
    out = Path(sys.argv[1]) if len(sys.argv) > 1 else HERE
    for p in build(out):
        print("wrote", p)
