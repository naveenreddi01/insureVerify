"""LangGraph claim-verification workflow.

    intake ─┬─(no documents)──────────────────────────────────────────────┐
            └─> extraction ─> cross_validation ─> fraud_screening ─> policy ─> risk ─> decide ─> narrate
                                                                       ▲                 │
                                                                       └─────────────────┘ (no docs path joins here)

Each node is a pure function over a JSON-serialisable state, so runs are reproducible and
the full trace is stored with the assessment. The recommendation is produced by explicit,
auditable rules in :func:`decide`; the LLM is used for field enrichment and narrative only.
"""
from __future__ import annotations

import logging
import operator
from datetime import datetime, timezone
from typing import Annotated, Any, TypedDict

from app.agents.extraction_agent import enrich_fields
from app.agents.narrative_agent import write_summary
from app.core.config import get_settings
from app.document_processing.cross_validation import CrossValidator
from app.fraud_detection.indicators import evaluate_indicators, forensic_findings
from app.models.enums import IDENTITY_DOCUMENT_TYPES, DocumentStatus, FindingKind, Recommendation, Severity
from app.policy_engine.engine import PolicyEngine
from app.policy_engine.types import FindingDraft

log = logging.getLogger(__name__)
IDENTITY_TYPE_VALUES = {t.value for t in IDENTITY_DOCUMENT_TYPES}

# Warnings that need a human to look before money moves.
ESCALATING_WARNINGS = {"EXCLUSIONS", "INSURED_VEHICLE", "DUI", "CONTESTABILITY", "NOMINEE", "INSURED_PREMISES",
                       "DATE_OF_DEATH_MATCH", "COVERED_PERIL"}


class ClaimState(TypedDict, total=False):
    claim: dict[str, Any]
    policy: dict[str, Any] | None
    documents: list[dict[str, Any]]
    history: dict[str, Any]
    findings: Annotated[list[dict[str, Any]], operator.add]
    trace: Annotated[list[dict[str, Any]], operator.add]
    policy_checks: list[dict[str, Any]]
    missing_documents: list[dict[str, str]]
    payable_amount: str | None
    risk_score: float
    confidence: float
    recommendation: str
    rationale: list[str]
    summary: str
    summary_source: str


def _t(node: str, note: str, **extra) -> list[dict[str, Any]]:
    return [{"node": node, "at": datetime.now(timezone.utc).isoformat(), "note": note, **extra}]


def _f(drafts: list[FindingDraft]) -> list[dict[str, Any]]:
    return [d.to_dict() for d in drafts]


# ----------------------------------------------------------------------------- nodes
def intake(state: ClaimState) -> ClaimState:
    out: list[FindingDraft] = []
    for d in state["documents"]:
        if d["status"] == DocumentStatus.FAILED.value:
            out.append(FindingDraft(FindingKind.DATA_QUALITY, Severity.MEDIUM, "DOCUMENT_UNREADABLE",
                                    f"Could not process {d['filename']}", d.get("processing_error") or "Processing failed.",
                                    {"document_id": d["id"]}, "intake"))
        elif (d.get("ocr_confidence") or 0) < get_settings().extraction_min_confidence:
            out.append(FindingDraft(FindingKind.DATA_QUALITY, Severity.LOW, "LOW_OCR_CONFIDENCE",
                                    f"Low reading confidence for {d['filename']}",
                                    f"Text was read with {(d.get('ocr_confidence') or 0):.0%} confidence. Values from this "
                                    "document need visual verification; mismatches are not treated as inconsistencies.",
                                    {"document_id": d["id"]}, "intake"))
        generic_id = d["document_type"] == "id_proof" and d.get("detected_type") in IDENTITY_TYPE_VALUES
        if d.get("detected_type") and d["detected_type"] != d["document_type"] and not generic_id:
            out.append(FindingDraft(FindingKind.DATA_QUALITY, Severity.LOW, "DOCUMENT_TYPE_MISMATCH",
                                    f"{d['filename']} looks like a different document type",
                                    f"Uploaded as '{d['document_type']}', content resembles '{d['detected_type']}'.",
                                    {"document_id": d["id"]}, "intake"))
    return {"findings": _f(out), "trace": _t("intake", f"{len(state['documents'])} documents received")}


def extraction(state: ClaimState) -> ClaimState:
    docs = []
    for d in state["documents"]:
        before = len(d.get("extracted_fields") or {})
        fields = enrich_fields(d) if d["status"] == DocumentStatus.PROCESSED.value else d.get("extracted_fields") or {}
        docs.append({**d, "extracted_fields": fields, "llm_added_fields": len(fields) - before})
    added = sum(d["llm_added_fields"] for d in docs)
    return {"documents": docs, "trace": _t("extraction", f"LLM enrichment added {added} fields")}


def cross_validation(state: ClaimState) -> ClaimState:
    drafts = CrossValidator(state["claim"], state.get("policy"), state["documents"],
                            get_settings().extraction_min_confidence).run()
    return {"findings": _f(drafts), "trace": _t("cross_validation", f"{len(drafts)} comparisons recorded")}


def fraud_screening(state: ClaimState) -> ClaimState:
    drafts = forensic_findings(state["documents"]) + evaluate_indicators(state["claim"], state.get("policy"), state.get("history") or {})
    return {"findings": _f(drafts), "trace": _t("fraud_screening", f"{len(drafts)} potential indicators")}


def policy(state: ClaimState) -> ClaimState:
    res = PolicyEngine(state["claim"], state.get("policy"), state["documents"]).evaluate()
    drafts = []
    for c in res["checks"]:
        if c["status"] == "fail":
            drafts.append(FindingDraft(FindingKind.POLICY_VIOLATION, Severity.HIGH if c["rejection_ground"] else Severity.MEDIUM,
                                       c["code"], c["title"], c["detail"], {"clause": c["clause"]}, "policy_engine"))
        elif c["status"] == "pass":
            drafts.append(FindingDraft(FindingKind.VERIFIED_FACT, Severity.INFO, c["code"], c["title"], c["detail"], {}, "policy_engine"))
    for m in res["missing_documents"]:
        drafts.append(FindingDraft(FindingKind.MISSING_INFORMATION, Severity.MEDIUM, "MISSING_DOCUMENT",
                                   f"Missing: {m['document_type'].replace('_', ' ')}", m["reason"], m, "policy_engine"))
    return {"policy_checks": res["checks"], "missing_documents": res["missing_documents"],
            "payable_amount": res["payable_amount"], "findings": _f(drafts),
            "trace": _t("policy", f"{len(res['checks'])} checks, {len(res['missing_documents'])} missing documents")}


def risk(state: ClaimState) -> ClaimState:
    p_clean = 1.0
    for f in state["findings"]:
        if f["kind"] in (FindingKind.FRAUD_INDICATOR.value, FindingKind.INCONSISTENCY.value):
            p_clean *= 1 - min(f.get("weight", 0), 0.9)
    risk_score = round(1 - p_clean, 3)

    docs = state["documents"]
    avg_ocr = sum((d.get("ocr_confidence") or 0) for d in docs) / len(docs) if docs else 0
    verified = sum(1 for f in state["findings"] if f["kind"] == FindingKind.VERIFIED_FACT.value and f["source"] == "cross_validation")
    dq = sum(1 for f in state["findings"] if f["kind"] == FindingKind.DATA_QUALITY.value)
    not_eval = sum(1 for c in state.get("policy_checks", []) if c["status"] == "not_evaluable")
    confidence = 0.35 + 0.35 * avg_ocr + 0.05 * min(verified, 5) - 0.04 * dq - 0.05 * not_eval
    return {"risk_score": risk_score, "confidence": round(max(0.1, min(0.97, confidence)), 3),
            "trace": _t("risk", f"risk={risk_score}, confidence={confidence:.2f}")}


def decide(state: ClaimState) -> ClaimState:
    s = get_settings()
    checks = state.get("policy_checks", [])
    findings = state["findings"]
    why: list[str] = []

    grounds = [c for c in checks if c["status"] == "fail" and c["rejection_ground"]]
    other_fails = [c for c in checks if c["status"] == "fail" and not c["rejection_ground"]]
    escalating = [c for c in checks if c["status"] == "warn" and c["code"].split("_SPECIFIC")[0] in ESCALATING_WARNINGS]
    high = [f for f in findings if f["severity"] == Severity.HIGH.value
            and f["kind"] in (FindingKind.FRAUD_INDICATOR.value, FindingKind.INCONSISTENCY.value)]
    verified = [f for f in findings if f["kind"] == FindingKind.VERIFIED_FACT.value and f["source"] == "cross_validation"]
    amount = float(state["claim"]["claim_amount"])

    if not state.get("policy"):
        rec = Recommendation.INVESTIGATE
        why.append("The policy could not be located; coverage cannot be verified.")
    elif grounds:
        rec = Recommendation.REJECT
        why += [f"Policy condition not met - {c['title']}: {c['detail']} [{c['clause']}]" for c in grounds]
        if high:
            why.append("Separately, potential indicators were noted and are listed for the officer's information.")
    elif state.get("missing_documents"):
        rec = Recommendation.MORE_DOCUMENTS
        why.append("Mandatory documents are missing: " + ", ".join(m["document_type"] for m in state["missing_documents"]) + ".")
    elif state["risk_score"] >= s.fraud_indicator_investigation_score or high:
        rec = Recommendation.INVESTIGATE
        why.append(f"Risk score {state['risk_score']:.0%} with {len(high)} high-severity inconsistencies/indicators requires "
                   "manual review. These are indicators only, not a finding of fraud.")
    elif other_fails or escalating:
        rec = Recommendation.INVESTIGATE
        why += [f"{c['title']} needs officer review: {c['detail']}" for c in other_fails + escalating]
    elif not verified:
        rec = Recommendation.INVESTIGATE
        why.append("No claim details could be independently verified from the documents; manual verification needed.")
    elif amount >= s.high_value_claim_threshold:
        rec = Recommendation.INVESTIGATE
        why.append(f"High-value claim (≥ {s.high_value_claim_threshold:,.0f}) requires manual review by policy.")
    else:
        rec = Recommendation.APPROVE
        why.append(f"All evaluated policy conditions are satisfied and {len(verified)} claim details were verified across documents.")
        if state.get("payable_amount"):
            why.append(f"Indicative payable amount after deductible/co-pay: {state['payable_amount']}.")

    return {"recommendation": rec.value, "rationale": why, "trace": _t("decide", rec.value)}


def narrate(state: ClaimState) -> ClaimState:
    summary, source = write_summary(dict(state))
    return {"summary": summary, "summary_source": source, "trace": _t("narrate", f"summary via {source}")}


NODES = [("intake", intake), ("extraction", extraction), ("cross_validation", cross_validation),
         ("fraud_screening", fraud_screening), ("policy", policy), ("risk", risk), ("decide", decide), ("narrate", narrate)]


def _route_after_intake(state: ClaimState) -> str:
    return "policy" if not state["documents"] else "extraction"


def build_graph():
    from langgraph.graph import END, StateGraph

    g = StateGraph(ClaimState)
    for name, fn in NODES:
        g.add_node(name, fn)
    g.set_entry_point("intake")
    g.add_conditional_edges("intake", _route_after_intake, {"policy": "policy", "extraction": "extraction"})
    g.add_edge("extraction", "cross_validation")
    g.add_edge("cross_validation", "fraud_screening")
    g.add_edge("fraud_screening", "policy")
    g.add_edge("policy", "risk")
    g.add_edge("risk", "decide")
    g.add_edge("decide", "narrate")
    g.add_edge("narrate", END)
    return g.compile()


def _run_sequential(state: ClaimState) -> ClaimState:
    """Equivalent execution without LangGraph (used if the package is unavailable)."""
    state = {**state}
    order = [n for n in NODES if state["documents"] or n[0] not in ("extraction", "cross_validation", "fraud_screening")]
    for _, fn in order:
        update = fn(state)
        for k, v in update.items():
            state[k] = state.get(k, []) + v if k in ("findings", "trace") else v
    return state


_graph = None


def run_verification(claim: dict, policy: dict | None, documents: list[dict], history: dict) -> ClaimState:
    global _graph
    initial: ClaimState = {"claim": claim, "policy": policy, "documents": documents, "history": history,
                           "findings": [], "trace": []}
    try:
        if _graph is None:
            _graph = build_graph()
        return _graph.invoke(initial)
    except ImportError:
        log.warning("LangGraph not installed - running workflow sequentially")
        return _run_sequential(initial)
