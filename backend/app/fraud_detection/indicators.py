"""Claim-level behavioural fraud *indicators* (red flags used by SIU teams).

Indicators raise the risk score and can route a claim to manual investigation. They are
never sufficient grounds for rejection on their own.
"""
from __future__ import annotations

from datetime import date
from typing import Any

from app.models.enums import FindingKind, Severity
from app.policy_engine.types import FindingDraft


def _d(v: str | None) -> date | None:
    return date.fromisoformat(v) if v else None


def evaluate_indicators(claim: dict[str, Any], policy: dict[str, Any] | None, history: dict[str, Any]) -> list[FindingDraft]:
    out: list[FindingDraft] = []
    incident = _d(claim["incident_date"])
    amount = float(claim["claim_amount"])

    if policy:
        start = _d(policy["start_date"])
        if start and incident and 0 <= (incident - start).days <= 30:
            out.append(FindingDraft(
                FindingKind.FRAUD_INDICATOR, Severity.MEDIUM, "EARLY_CLAIM",
                "Incident shortly after policy inception",
                f"Incident occurred {(incident - start).days} days after the policy started. Early claims are a "
                "common review trigger but are frequently genuine.",
                {"days_since_inception": (incident - start).days}, "fraud_indicators", weight=0.25,
            ))
        si = float(policy["sum_insured"])
        if si and 0.9 <= amount / si <= 1.0:
            out.append(FindingDraft(
                FindingKind.FRAUD_INDICATOR, Severity.LOW, "AMOUNT_NEAR_SUM_INSURED",
                "Claim amount close to the sum insured",
                f"Claimed {amount:,.2f} is {amount / si:.0%} of the sum insured.",
                {"ratio": round(amount / si, 3)}, "fraud_indicators", weight=0.15,
            ))

    if amount >= 10000 and amount % 10000 == 0:
        out.append(FindingDraft(
            FindingKind.FRAUD_INDICATOR, Severity.LOW, "ROUND_AMOUNT",
            "Round claim amount",
            f"The claimed amount ({amount:,.0f}) is a round figure; itemised bills normally are not.",
            {}, "fraud_indicators", weight=0.08,
        ))

    n_recent = history.get("claims_on_policy_last_12m", 0)
    if n_recent >= 3:
        out.append(FindingDraft(
            FindingKind.FRAUD_INDICATOR, Severity.MEDIUM, "FREQUENT_CLAIMS",
            "Frequent claims on this policy",
            f"{n_recent} other claims were filed on this policy in the last 12 months.",
            {"count": n_recent}, "fraud_indicators", weight=0.2,
        ))

    for dup in history.get("duplicate_documents", []):
        out.append(FindingDraft(
            FindingKind.FRAUD_INDICATOR, Severity.HIGH, "DUPLICATE_DOCUMENT",
            "Identical document submitted on another claim",
            f"'{dup['filename']}' is byte-identical to a document on claim {dup['other_claim_number']}.",
            dup, "fraud_indicators", weight=0.45,
        ))

    reported = _d(claim.get("created_at", "")[:10] or None)
    if incident and reported and (reported - incident).days > 90:
        out.append(FindingDraft(
            FindingKind.FRAUD_INDICATOR, Severity.LOW, "LATE_REPORTING",
            "Late intimation",
            f"Claim was registered {(reported - incident).days} days after the incident.",
            {"days": (reported - incident).days}, "fraud_indicators", weight=0.1,
        ))
    return out


def forensic_findings(documents: list[dict[str, Any]]) -> list[FindingDraft]:
    out: list[FindingDraft] = []
    for doc in documents:
        f = doc.get("forensics") or {}
        for s in f.get("signals", []):
            out.append(FindingDraft(
                FindingKind.FRAUD_INDICATOR,
                Severity.MEDIUM if s["weight"] >= 0.3 else Severity.LOW,
                s["code"],
                f"{s['title']} ({doc['filename']})",
                f"{s['detail']} Note: {s['caveat']}",
                {"document_id": doc["id"], "weight": s["weight"]},
                "document_forensics",
                weight=s["weight"] * 0.6,  # a single document signal is weak evidence
            ))
    return out
