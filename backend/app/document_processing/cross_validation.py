"""Cross-document consistency checks.

Outcome per comparison:
* match on confident reads           -> VERIFIED_FACT
* mismatch on confident reads        -> INCONSISTENCY (needs explanation, not proof of fraud)
* mismatch where a read is uncertain -> DATA_QUALITY (re-check the original; no risk weight)
"""
from __future__ import annotations

from datetime import date
from decimal import Decimal
from typing import Any

from app.models.enums import DocumentType, FindingKind, InsuranceCategory, Severity
from app.policy_engine.types import FindingDraft
from app.utils.text import same_identifier, similarity

BILL_TYPES = {DocumentType.HOSPITAL_BILL, DocumentType.REPAIR_ESTIMATE, DocumentType.INVOICE, DocumentType.LOSS_ASSESSMENT}


class CrossValidator:
    def __init__(self, claim: dict, policy: dict | None, documents: list[dict], min_conf: float = 0.55):
        self.claim, self.policy, self.docs, self.min_conf = claim, policy, documents, min_conf
        self.category = InsuranceCategory(claim["category"])
        self.findings: list[FindingDraft] = []

    def _values(self, field: str) -> list[tuple[Any, float, dict]]:
        out = []
        for d in self.docs:
            f = (d.get("extracted_fields") or {}).get(field)
            if f and f.get("value") not in (None, ""):
                out.append((f["value"], float(f.get("confidence", 0)), d))
        return out

    def _compare(self, code: str, label: str, reference: Any, ref_source: str, field: str,
                 equal, weight: float, severity: Severity = Severity.MEDIUM) -> None:
        for value, conf, doc in self._values(field):
            ev = {"document_id": doc["id"], "field": field, "document_value": value, "expected": str(reference),
                  "expected_source": ref_source, "confidence": conf}
            if equal(reference, value):
                if conf >= self.min_conf:
                    self.findings.append(FindingDraft(FindingKind.VERIFIED_FACT, Severity.INFO, f"{code}_MATCH",
                                                      f"{label} confirmed by {doc['filename']}",
                                                      f"{label} '{value}' matches the {ref_source}.", ev, "cross_validation"))
            elif conf < self.min_conf:
                self.findings.append(FindingDraft(FindingKind.DATA_QUALITY, Severity.LOW, f"{code}_UNCERTAIN",
                                                  f"{label} unclear in {doc['filename']}",
                                                  f"Read '{value}' (confidence {conf:.0%}) versus {ref_source} '{reference}'. "
                                                  "The read is low-confidence; verify against the original document.", ev,
                                                  "cross_validation"))
            else:
                self.findings.append(FindingDraft(FindingKind.INCONSISTENCY, severity, f"{code}_MISMATCH",
                                                  f"{label} differs in {doc['filename']}",
                                                  f"Document shows '{value}' but the {ref_source} says '{reference}'.", ev,
                                                  "cross_validation", weight=weight))

    def run(self) -> list[FindingDraft]:
        c = self.claim
        same_id = same_identifier
        same_name = lambda a, b: similarity(a, b) >= 0.82  # noqa: E731

        self._compare("POLICY_NUMBER", "Policy number", c["policy_number"], "claim", "policy_number", same_id, 0.2)

        if self.policy:
            self._compare("INSURED_NAME", "Insured name", self.policy["holder_name"], "policy holder", "insured_name", same_name, 0.2)
        person_ref = (c.get("details") or {}).get("patient_name") or c["claimant_name"]
        if self.category == InsuranceCategory.HEALTH:
            self._compare("PATIENT_NAME", "Patient name", person_ref, "claim", "patient_name", same_name, 0.25, Severity.HIGH)
        if self.category == InsuranceCategory.LIFE and self.policy:
            self._compare("DECEASED_NAME", "Deceased name", self.policy["holder_name"], "life assured (policy)",
                          "deceased_name", same_name, 0.3, Severity.HIGH)

        incident = date.fromisoformat(c["incident_date"])
        near = lambda tol: (lambda a, b: abs((date.fromisoformat(str(a)) - date.fromisoformat(str(b))).days) <= tol)  # noqa: E731
        if self.category == InsuranceCategory.HEALTH:
            self._compare("ADMISSION_DATE", "Admission date", incident.isoformat(), "claim incident date", "admission_date", near(2), 0.15)
        elif self.category == InsuranceCategory.LIFE:
            self._compare("DATE_OF_DEATH", "Date of death", incident.isoformat(), "claim incident date", "date_of_death", near(0), 0.3, Severity.HIGH)
        else:
            self._compare("INCIDENT_DATE", "Incident date", incident.isoformat(), "claim", "incident_date", near(1), 0.15)

        veh = (c.get("details") or {}).get("vehicle_registration")
        if veh:
            self._compare("VEHICLE_REG", "Vehicle registration", veh, "claim", "vehicle_registration", same_id, 0.25, Severity.HIGH)

        self._amount_check()
        self._date_logic()
        return self.findings

    def _amount_check(self) -> None:
        claimed = Decimal(str(self.claim["claim_amount"]))
        totals = [(Decimal(str(v)), conf, d) for v, conf, d in self._values("total_amount")
                  if d["document_type"] in BILL_TYPES or d.get("detected_type") in BILL_TYPES]
        if not totals:
            return
        documented = sum(t for t, _, _ in totals)
        low_conf = any(conf < self.min_conf for _, conf, _ in totals)
        ev = {"claimed": str(claimed), "documented_total": str(documented),
              "documents": [{"document_id": d["id"], "amount": str(t)} for t, _, d in totals]}
        if claimed <= documented * Decimal("1.02"):
            self.findings.append(FindingDraft(FindingKind.VERIFIED_FACT, Severity.INFO, "AMOUNT_SUPPORTED",
                                              "Claimed amount supported by bills",
                                              f"Bills total {documented:,.2f}; claimed {claimed:,.2f}.", ev, "cross_validation"))
        elif low_conf:
            self.findings.append(FindingDraft(FindingKind.DATA_QUALITY, Severity.LOW, "AMOUNT_UNCERTAIN",
                                              "Bill totals could not be read reliably",
                                              f"Read totals of {documented:,.2f} against a claim of {claimed:,.2f}; at least one "
                                              "total is a low-confidence read.", ev, "cross_validation"))
        else:
            gap = claimed - documented
            self.findings.append(FindingDraft(FindingKind.INCONSISTENCY, Severity.HIGH if gap > documented * Decimal("0.2") else Severity.MEDIUM,
                                              "AMOUNT_EXCEEDS_BILLS", "Claimed amount exceeds supporting bills",
                                              f"Claimed {claimed:,.2f} but bills total {documented:,.2f} (gap {gap:,.2f}). Bills may be "
                                              "missing from the submission.", ev, "cross_validation", weight=0.2))

    def _date_logic(self) -> None:
        adm = {d["id"]: v for v, c, d in self._values("admission_date") if c >= self.min_conf}
        for v, c, d in self._values("discharge_date"):
            if d["id"] in adm and c >= self.min_conf and v < adm[d["id"]]:
                self.findings.append(FindingDraft(FindingKind.INCONSISTENCY, Severity.HIGH, "DISCHARGE_BEFORE_ADMISSION",
                                                  f"Discharge precedes admission in {d['filename']}",
                                                  f"Admission {adm[d['id']]}, discharge {v}.", {"document_id": d["id"]},
                                                  "cross_validation", weight=0.25))
        incident = self.claim["incident_date"]
        for v, c, d in self._values("document_date"):
            if d["document_type"] in BILL_TYPES and c >= self.min_conf and v < incident:
                days = (date.fromisoformat(incident) - date.fromisoformat(v)).days
                if days > 3:
                    self.findings.append(FindingDraft(FindingKind.INCONSISTENCY, Severity.MEDIUM, "BILL_PREDATES_INCIDENT",
                                                      f"Bill dated before the incident ({d['filename']})",
                                                      f"Bill date {v} is {days} days before the incident date {incident}.",
                                                      {"document_id": d["id"]}, "cross_validation", weight=0.2))
