"""Deterministic policy-condition evaluation.

Policy ``terms`` JSON supports (all optional):

common:   reporting_window_days, exclusions[list[str]], copay_percent
health:   initial_waiting_days, specific_waiting{condition: days}, room_rent_limit_per_day
vehicle:  insured_vehicle_registration
life:     suicide_exclusion_days, contestability_days, nominee_name
travel:   trip_start, trip_end, covered_perils[list[str]]
property: insured_address, covered_perils[list[str]]

Only checks marked ``rejection_ground`` can support a *Recommended for Rejection*, and the
recommendation always cites them.
"""
from __future__ import annotations

from datetime import date
from decimal import Decimal
from typing import Any

from app.models.enums import InsuranceCategory
from app.policy_engine.requirements import required_documents_for
from app.policy_engine.types import CheckStatus, PolicyCheck


def _d(v: Any) -> date | None:
    if v is None or isinstance(v, date):
        return v
    try:
        return date.fromisoformat(str(v)[:10])
    except ValueError:
        return None


def _field(documents: list[dict], name: str, min_conf: float = 0.0) -> tuple[Any, dict] | None:
    for doc in documents:
        f = (doc.get("extracted_fields") or {}).get(name)
        if f and f.get("confidence", 0) >= min_conf:
            return f["value"], doc
    return None


class PolicyEngine:
    def __init__(self, claim: dict, policy: dict | None, documents: list[dict]):
        self.claim, self.policy, self.docs = claim, policy, documents
        self.terms: dict = (policy or {}).get("terms") or {}
        self.category = InsuranceCategory(claim["category"])
        self.incident = _d(claim["incident_date"])
        self.amount = Decimal(str(claim["claim_amount"]))
        self.text = (claim.get("description", "") + " " + " ".join(str(v) for v in (claim.get("details") or {}).values())).lower()

    # ------------------------------------------------------------------ public
    def evaluate(self) -> dict[str, Any]:
        checks: list[PolicyCheck] = []
        if not self.policy:
            checks.append(PolicyCheck("POLICY_FOUND", "Policy on record", CheckStatus.FAIL,
                                      f"No policy {self.claim['policy_number']} was found. Verify the policy number "
                                      "before any decision.", rejection_ground=False))
            return {"checks": [c.to_dict() for c in checks], "missing_documents": self.missing_documents(),
                    "payable_amount": None}

        checks += self._common_checks()
        checks += getattr(self, f"_{self.category.value}_checks", lambda: [])()
        return {
            "checks": [c.to_dict() for c in checks],
            "missing_documents": self.missing_documents(),
            "payable_amount": str(self.payable_amount(checks)) if self.policy else None,
        }

    def missing_documents(self) -> list[dict[str, str]]:
        from app.models.enums import IDENTITY_DOCUMENT_TYPES, DocumentType

        present = {d["document_type"] for d in self.docs} | {d.get("detected_type") for d in self.docs}
        if present & {t.value for t in IDENTITY_DOCUMENT_TYPES if t != DocumentType.CUSTOMER_PHOTO}:
            present.add(DocumentType.ID_PROOF.value)  # any government ID satisfies the generic "ID proof" requirement
        return [{"document_type": dt.value, "reason": why}
                for dt, why in required_documents_for(self.category, self.claim.get("description", ""), self.claim.get("details") or {})
                if dt.value not in present]

    def payable_amount(self, checks: list[PolicyCheck]) -> Decimal:
        si = Decimal(str(self.policy["sum_insured"]))
        deductible = Decimal(str(self.policy.get("deductible") or 0))
        payable = min(self.amount, si) - deductible
        copay = Decimal(str(self.terms.get("copay_percent", 0)))
        if copay:
            payable -= payable * copay / 100
        return max(payable, Decimal(0)).quantize(Decimal("0.01"))

    # ------------------------------------------------------------------ common
    def _common_checks(self) -> list[PolicyCheck]:
        p, out = self.policy, []
        start, end = _d(p["start_date"]), _d(p["end_date"])

        out.append(PolicyCheck("POLICY_ACTIVE", "Policy in force", CheckStatus.PASS if p.get("is_active", True) else CheckStatus.FAIL,
                               "Policy is active." if p.get("is_active", True) else "Policy is lapsed/cancelled.",
                               "Policy schedule", rejection_ground=not p.get("is_active", True)))
        out.append(PolicyCheck("PREMIUM_PAID", "Premium paid", CheckStatus.PASS if p.get("premium_paid", True) else CheckStatus.FAIL,
                               "Premium received." if p.get("premium_paid", True) else "Premium is unpaid for the period of loss.",
                               "Premium payment condition", rejection_ground=not p.get("premium_paid", True)))

        if self.incident and start and end:
            inside = start <= self.incident <= end
            out.append(PolicyCheck("WITHIN_POLICY_PERIOD", "Incident within policy period",
                                   CheckStatus.PASS if inside else CheckStatus.FAIL,
                                   f"Incident {self.incident} vs. cover {start} to {end}.", "Period of insurance",
                                   rejection_ground=not inside))

        si = Decimal(str(p["sum_insured"]))
        if self.amount > si:
            out.append(PolicyCheck("WITHIN_SUM_INSURED", "Claim within sum insured", CheckStatus.WARN,
                                   f"Claimed {self.amount} exceeds sum insured {si}; liability is capped at the sum insured.",
                                   "Limit of indemnity"))
        else:
            out.append(PolicyCheck("WITHIN_SUM_INSURED", "Claim within sum insured", CheckStatus.PASS,
                                   f"Claimed {self.amount} ≤ sum insured {si}."))

        window = self.terms.get("reporting_window_days")
        created = _d(self.claim.get("created_at"))
        if window and created and self.incident:
            late = (created - self.incident).days
            out.append(PolicyCheck("TIMELY_INTIMATION", "Claim intimated on time",
                                   CheckStatus.PASS if late <= window else CheckStatus.WARN,
                                   f"Intimated after {late} days (window {window} days). Late intimation may be condoned "
                                   "with a valid reason.", "Claim intimation condition"))

        excl = [e for e in self.terms.get("exclusions", []) if e.lower() in self.text]
        if excl:
            out.append(PolicyCheck("EXCLUSIONS", "Policy exclusions", CheckStatus.WARN,
                                   f"Claim description mentions excluded matter(s): {', '.join(excl)}. Confirm against the "
                                   "medical/incident records before applying the exclusion.", "General exclusions"))
        else:
            out.append(PolicyCheck("EXCLUSIONS", "Policy exclusions", CheckStatus.PASS, "No listed exclusion matched."))
        return out

    # ------------------------------------------------------------------ health
    def _health_checks(self) -> list[PolicyCheck]:
        out, start = [], _d(self.policy["start_date"])
        initial = self.terms.get("initial_waiting_days", 30)
        if start and self.incident:
            days = (self.incident - start).days
            accident = "accident" in self.text
            ok = days >= initial or accident
            out.append(PolicyCheck("INITIAL_WAITING_PERIOD", "Initial waiting period",
                                   CheckStatus.PASS if ok else CheckStatus.FAIL,
                                   f"Treatment {days} days after inception (waiting period {initial} days"
                                   f"{', accident cases exempt' if accident else ''}).",
                                   "Initial waiting period clause", rejection_ground=not ok))
            diagnosis = str((_field(self.docs, "diagnosis") or ("",))[0]).lower() + " " + self.text
            for cond, wait in (self.terms.get("specific_waiting") or {}).items():
                if cond.lower() in diagnosis:
                    ok = days >= wait
                    out.append(PolicyCheck(f"SPECIFIC_WAITING_{cond.upper().replace(' ', '_')}",
                                           f"Specific waiting period - {cond}",
                                           CheckStatus.PASS if ok else CheckStatus.FAIL,
                                           f"{cond} has a {wait}-day waiting period; incident at day {days}.",
                                           "Specific disease waiting period", rejection_ground=not ok))

        adm, dis = _field(self.docs, "admission_date"), _field(self.docs, "discharge_date")
        if adm and dis:
            a, d = _d(adm[0]), _d(dis[0])
            if a and d:
                stay = (d - a).days
                out.append(PolicyCheck("HOSPITALISATION_24H", "Minimum hospitalisation",
                                       CheckStatus.PASS if stay >= 1 or "day care" in self.text else CheckStatus.WARN,
                                       f"Length of stay {stay} day(s). Day-care procedures are exempt from the 24h rule.",
                                       "Hospitalisation definition"))
        else:
            out.append(PolicyCheck("HOSPITALISATION_24H", "Minimum hospitalisation", CheckStatus.NOT_EVALUABLE,
                                   "Admission/discharge dates not found in documents."))
        return out

    # ------------------------------------------------------------------ vehicle
    def _vehicle_checks(self) -> list[PolicyCheck]:
        out = []
        insured = self.terms.get("insured_vehicle_registration")
        reg = _field(self.docs, "vehicle_registration") or ((self.claim.get("details") or {}).get("vehicle_registration"), None)
        if insured and reg[0]:
            from app.utils.text import same_identifier

            ok = same_identifier(insured, reg[0])
            out.append(PolicyCheck("INSURED_VEHICLE", "Vehicle is the insured vehicle",
                                   CheckStatus.PASS if ok else CheckStatus.WARN,
                                   f"Policy covers {insured}; documents show {reg[0]}.", "Schedule - vehicle details"))
        valid = _field(self.docs, "license_valid_till")
        if valid and self.incident and (v := _d(valid[0])):
            ok = v >= self.incident
            out.append(PolicyCheck("VALID_DRIVING_LICENSE", "Driver held a valid licence",
                                   CheckStatus.PASS if ok else CheckStatus.FAIL,
                                   f"Licence valid till {v}; incident on {self.incident}.",
                                   "Driver clause", rejection_ground=not ok and valid[1].get("ocr_confidence", 0) >= 0.8))
        elif valid is None:
            out.append(PolicyCheck("VALID_DRIVING_LICENSE", "Driver held a valid licence", CheckStatus.NOT_EVALUABLE,
                                   "Licence validity could not be read from the documents."))
        if any(k in self.text for k in ("drunk", "alcohol", "intoxicated")):
            out.append(PolicyCheck("DUI", "Driving under influence", CheckStatus.WARN,
                                   "Description mentions alcohol. Confirm with police/medical report.", "General exclusions"))
        return out

    # ------------------------------------------------------------------ life
    def _life_checks(self) -> list[PolicyCheck]:
        out, start = [], _d(self.policy["start_date"])
        dod = _field(self.docs, "date_of_death")
        if dod and self.incident and (d := _d(dod[0])) and d != self.incident:
            out.append(PolicyCheck("DATE_OF_DEATH_MATCH", "Date of death matches claim", CheckStatus.WARN,
                                   f"Death certificate shows {d}; claim states {self.incident}."))
        if start and self.incident:
            days = (self.incident - start).days
            suicide_days = self.terms.get("suicide_exclusion_days", 365)
            if "suicide" in self.text:
                ok = days >= suicide_days
                out.append(PolicyCheck("SUICIDE_EXCLUSION", "Suicide exclusion period",
                                       CheckStatus.PASS if ok else CheckStatus.FAIL,
                                       f"Death at day {days}; suicide exclusion applies for {suicide_days} days.",
                                       "Suicide clause", rejection_ground=not ok))
            contest = self.terms.get("contestability_days", 1095)
            if days < contest:
                out.append(PolicyCheck("CONTESTABILITY", "Early death claim", CheckStatus.WARN,
                                       f"Death within {days} days of inception ({contest}-day contestability window). "
                                       "Standard practice is an investigation of disclosures; this is not by itself a "
                                       "ground for rejection.", "Section 45, Insurance Act"))
        nominee = self.terms.get("nominee_name")
        if nominee:
            ok = _names_match(nominee, self.claim["claimant_name"])
            out.append(PolicyCheck("NOMINEE", "Claimant is the registered nominee",
                                   CheckStatus.PASS if ok else CheckStatus.WARN,
                                   f"Registered nominee: {nominee}; claimant: {self.claim['claimant_name']}. Legal heirs may "
                                   "claim with succession documents.", "Nomination"))
        return out

    # ------------------------------------------------------------------ travel
    def _travel_checks(self) -> list[PolicyCheck]:
        out = []
        ts, te = _d(self.terms.get("trip_start")), _d(self.terms.get("trip_end"))
        if ts and te and self.incident:
            ok = ts <= self.incident <= te
            out.append(PolicyCheck("DURING_TRIP", "Incident during insured trip", CheckStatus.PASS if ok else CheckStatus.FAIL,
                                   f"Trip {ts} to {te}; incident {self.incident}.", "Trip period",
                                   rejection_ground=not ok))
        out += self._peril_check()
        return out

    # ------------------------------------------------------------------ property
    def _property_checks(self) -> list[PolicyCheck]:
        out = []
        insured_addr = self.terms.get("insured_address")
        doc_addr = _field(self.docs, "property_address")
        if insured_addr and doc_addr:
            ok = _names_match(insured_addr, doc_addr[0], threshold=0.7)
            out.append(PolicyCheck("INSURED_PREMISES", "Loss at insured premises", CheckStatus.PASS if ok else CheckStatus.WARN,
                                   f"Insured: {insured_addr}; documents: {doc_addr[0]}.", "Schedule - premises"))
        out += self._peril_check()
        return out

    def _peril_check(self) -> list[PolicyCheck]:
        perils = [p.lower() for p in self.terms.get("covered_perils", [])]
        if not perils:
            return []
        cause = str((self.claim.get("details") or {}).get("cause_of_loss", "")).lower() or self.text
        hit = [p for p in perils if p in cause]
        return [PolicyCheck("COVERED_PERIL", "Cause of loss is a covered peril",
                            CheckStatus.PASS if hit else CheckStatus.WARN,
                            f"Covered: {', '.join(perils)}. " + (f"Matched: {', '.join(hit)}." if hit else
                                                                  "No covered peril identified - confirm cause of loss."),
                            "Insured perils")]


def _names_match(a: str, b: str, threshold: float = 0.85) -> bool:
    from app.utils.text import similarity

    return similarity(a, b) >= threshold
