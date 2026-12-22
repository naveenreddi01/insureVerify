"""Mandatory and conditional documents per insurance category."""
from __future__ import annotations

from app.models.enums import DocumentType as D
from app.models.enums import InsuranceCategory as C

REQUIRED_DOCUMENTS: dict[C, list[D]] = {
    C.HEALTH: [D.CLAIM_FORM, D.HOSPITAL_BILL, D.DISCHARGE_SUMMARY, D.ID_PROOF],
    C.VEHICLE: [D.CLAIM_FORM, D.VEHICLE_REGISTRATION, D.DRIVING_LICENSE, D.REPAIR_ESTIMATE],
    C.LIFE: [D.CLAIM_FORM, D.DEATH_CERTIFICATE, D.POLICY_DOCUMENT, D.NOMINEE_PROOF],
    C.TRAVEL: [D.CLAIM_FORM, D.PASSPORT, D.TRAVEL_TICKET],
    C.PROPERTY: [D.CLAIM_FORM, D.PROPERTY_OWNERSHIP, D.LOSS_ASSESSMENT],
    C.OTHER: [D.CLAIM_FORM, D.ID_PROOF],
}

# Documents that become mandatory in particular situations (keyword in description/details).
CONDITIONAL_DOCUMENTS: dict[C, list[tuple[tuple[str, ...], D, str]]] = {
    C.VEHICLE: [(("theft", "stolen", "injury", "third party", "hit and run"), D.POLICE_REPORT,
                 "A police report (FIR) is required for theft, injury or third-party incidents.")],
    C.LIFE: [(("accident", "unnatural", "suicide", "murder"), D.POLICE_REPORT,
              "Unnatural deaths require the FIR / police inquest report."),
             (("illness", "disease", "hospital"), D.MEDICAL_CAUSE_OF_DEATH,
              "A medical certificate of cause of death is required for deaths due to illness.")],
    C.TRAVEL: [(("delay", "cancel", "missed"), D.TRAVEL_DELAY_PROOF,
                "Airline delay/cancellation confirmation is required."),
               (("hospital", "medical", "illness", "injury"), D.HOSPITAL_BILL,
                "Medical bills are required for medical expense claims abroad.")],
    C.PROPERTY: [(("fire",), D.FIRE_BRIGADE_REPORT, "A fire brigade report is required for fire losses."),
                 (("theft", "burglary"), D.POLICE_REPORT, "A police report is required for theft/burglary.")],
    C.HEALTH: [],
    C.OTHER: [],
}


def required_documents_for(category: C, description: str, details: dict) -> list[tuple[D, str]]:
    text = (description + " " + " ".join(str(v) for v in details.values())).lower()
    out = [(d, "Mandatory for all claims of this category.") for d in REQUIRED_DOCUMENTS[category]]
    for keywords, dtype, why in CONDITIONAL_DOCUMENTS[category]:
        if any(k in text for k in keywords) and dtype not in [d for d, _ in out]:
            out.append((dtype, why))
    return out
