"""Keyword-based document type detection. Used to flag uploads whose content does not look
like the type the user selected (a data-quality signal, not a fraud signal)."""
from __future__ import annotations

import re

from app.models.enums import DocumentType, InsuranceCategory

_KEYWORDS: dict[DocumentType, list[str]] = {
    DocumentType.DISCHARGE_SUMMARY: ["discharge summary", "date of discharge", "course in hospital", "condition at discharge"],
    DocumentType.HOSPITAL_BILL: ["hospital bill", "final bill", "inpatient bill", "room charges", "bill no", "ip no"],
    DocumentType.PRESCRIPTION: ["rx", "prescription", "tab.", "cap.", "sig:"],
    DocumentType.LAB_REPORT: ["laboratory", "test name", "reference range", "biological reference", "specimen", "pathology",
                              "sample collected"],
    DocumentType.ECG_REPORT: ["ecg", "electrocardiogram", "ekg", "qrs", "pr interval", "qtc", "sinus rhythm"],
    DocumentType.MEDICAL_EXAMINATION_REPORT: ["medical examination report", "medical examiner", "pre-policy", "pre-insurance",
                                              "height", "weight", "blood pressure", "pulse", "examining doctor"],
    DocumentType.POLICE_REPORT: ["first information report", "fir no", "police station", "u/s", "investigating officer"],
    DocumentType.REPAIR_ESTIMATE: ["repair estimate", "labour charges", "spare parts", "workshop", "job card"],
    DocumentType.VEHICLE_REGISTRATION: ["certificate of registration", "chassis no", "engine no", "registering authority"],
    DocumentType.DRIVING_LICENSE: ["driving licence", "driving license", "dl no", "valid till", "cov"],
    DocumentType.DEATH_CERTIFICATE: ["death certificate", "date of death", "place of death", "registrar of births and deaths"],
    DocumentType.MEDICAL_CAUSE_OF_DEATH: ["cause of death", "medical certificate of cause of death", "mccd"],
    DocumentType.TRAVEL_TICKET: ["boarding pass", "pnr", "e-ticket", "flight", "itinerary"],
    DocumentType.PASSPORT: ["passport no", "republic of", "nationality", "place of issue"],
    DocumentType.TRAVEL_DELAY_PROOF: ["delay certificate", "flight delayed", "cancellation", "baggage irregularity"],
    DocumentType.FIRE_BRIGADE_REPORT: ["fire brigade", "fire station", "fire report", "fire service"],
    DocumentType.LOSS_ASSESSMENT: ["surveyor", "loss assessment", "survey report", "assessed loss"],
    DocumentType.PROPERTY_OWNERSHIP: ["sale deed", "title deed", "property tax", "khata", "ownership"],
    DocumentType.POLICY_DOCUMENT: ["policy schedule", "sum insured", "policy period", "premium"],
    DocumentType.CLAIM_FORM: ["claim form", "claim intimation", "declaration by the insured"],
    DocumentType.INVOICE: ["tax invoice", "invoice no", "gstin", "invoice date"],
    DocumentType.BANK_DETAILS: ["ifsc", "account number", "cancelled cheque", "bank statement"],
    DocumentType.AADHAAR: ["aadhaar", "unique identification authority", "uidai", "enrolment no", "mera aadhaar"],
    DocumentType.PAN_CARD: ["permanent account number", "income tax department", "pan card"],
    DocumentType.VOTER_ID: ["election commission", "elector", "epic no", "voter id"],
    DocumentType.MEDICAL_REPORT: ["medical report", "clinical findings", "impression", "radiology", "examination findings"],
    DocumentType.ID_PROOF: ["identity card", "id card", "government of india"],
}

# Document type -> the insurance category it is specific to (None = used across categories).
CATEGORY_OF: dict[DocumentType, InsuranceCategory] = {
    **{t: InsuranceCategory.HEALTH for t in (DocumentType.HOSPITAL_BILL, DocumentType.DISCHARGE_SUMMARY,
                                             DocumentType.PRESCRIPTION, DocumentType.LAB_REPORT, DocumentType.MEDICAL_REPORT,
                                             DocumentType.MEDICAL_EXAMINATION_REPORT, DocumentType.ECG_REPORT)},
    **{t: InsuranceCategory.VEHICLE for t in (DocumentType.REPAIR_ESTIMATE, DocumentType.VEHICLE_REGISTRATION,
                                              DocumentType.DRIVING_LICENSE, DocumentType.DAMAGE_PHOTO)},
    **{t: InsuranceCategory.LIFE for t in (DocumentType.DEATH_CERTIFICATE, DocumentType.MEDICAL_CAUSE_OF_DEATH,
                                           DocumentType.NOMINEE_PROOF)},
    **{t: InsuranceCategory.TRAVEL for t in (DocumentType.TRAVEL_TICKET, DocumentType.TRAVEL_DELAY_PROOF)},
    **{t: InsuranceCategory.PROPERTY for t in (DocumentType.PROPERTY_OWNERSHIP, DocumentType.LOSS_ASSESSMENT,
                                               DocumentType.FIRE_BRIGADE_REPORT)},
}

_CATEGORY_WORDS: dict[InsuranceCategory, list[str]] = {
    InsuranceCategory.HEALTH: ["hospital", "patient", "diagnosis", "treatment", "mediclaim", "health insurance"],
    InsuranceCategory.VEHICLE: ["vehicle", "motor", "chassis", "accident", "garage", "own damage"],
    InsuranceCategory.LIFE: ["life assured", "death", "nominee", "term plan", "sum assured"],
    InsuranceCategory.TRAVEL: ["travel", "flight", "passport", "baggage", "trip"],
    InsuranceCategory.PROPERTY: ["property", "premises", "fire", "burglary", "building", "contents"],
}


def detect_document_type(text: str) -> tuple[DocumentType | None, float]:
    """Return (best type, score 0..1). None when the text is too weak to classify."""
    t = re.sub(r"\s+", " ", text.lower())
    if len(t) < 30:
        return None, 0.0
    best, best_hits = None, 0
    for dtype, words in _KEYWORDS.items():
        hits = sum(1 for w in words if w in t)
        if hits > best_hits:
            best, best_hits = dtype, hits
    if best is None:
        return None, 0.0
    return best, min(1.0, best_hits / 3)


def category_hint(doc_type: DocumentType | None, text: str) -> InsuranceCategory | None:
    """Insurance category the document points to: from its type first, else from vocabulary."""
    if doc_type in CATEGORY_OF:
        return CATEGORY_OF[doc_type]
    t = text.lower()
    scores = {c: sum(t.count(w) for w in words) for c, words in _CATEGORY_WORDS.items()}
    best = max(scores, key=scores.get)
    return best if scores[best] >= 2 else None
