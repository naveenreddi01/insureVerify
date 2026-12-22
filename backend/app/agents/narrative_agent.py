"""Writes the human-readable assessment summary.

The recommendation is decided deterministically *before* this agent runs; the LLM only
explains it. Its output is checked for prohibited conclusions (e.g. calling a claim
fraudulent) and replaced by the template summary if it fails the check.
"""
from __future__ import annotations

import logging
import re
from typing import Any

from app.agents.knowledge import retrieve
from app.agents.llm import get_chat_model
from app.models.enums import Recommendation

log = logging.getLogger(__name__)

LABELS = {
    Recommendation.APPROVE: "Recommended for Approval",
    Recommendation.REJECT: "Recommended for Rejection",
    Recommendation.INVESTIGATE: "Manual Investigation Required",
    Recommendation.MORE_DOCUMENTS: "Additional Documents Required",
}

SYSTEM = """You are a claims assessment assistant writing for a licensed claims officer.
Rules:
- The recommendation is already decided: "{label}". Explain it; do not change it.
- Separate clearly: verified facts, inconsistencies, potential fraud indicators.
- Never state or imply that the claimant committed fraud or that a document is forged/fake.
- Cite policy clauses for any rejection grounds.
- State that the final decision rests with the claims officer.
- At most 180 words, plain prose, no markdown headings."""

PROHIBITED = re.compile(r"\b(fraudulent|is fraud|forged|fake document|falsified|committed fraud)\b", re.IGNORECASE)


def template_summary(state: dict[str, Any]) -> str:
    rec = Recommendation(state["recommendation"])
    f = state["findings"]
    count = lambda k: sum(1 for x in f if x["kind"] == k and not (k == "verified_fact" and x["source"] == "policy_engine"))  # noqa: E731
    passed = sum(1 for c in state["policy_checks"] if c["status"] == "pass")
    fails = [c for c in state["policy_checks"] if c["status"] == "fail"]
    parts = [
        f"AI assessment for claim {state['claim']['claim_number']}: {LABELS[rec]} "
        f"(confidence {state['confidence']:.0%}, risk score {state['risk_score']:.0%}).",
        f"{count('verified_fact')} claim details were verified across documents and {passed} of "
        f"{len(state['policy_checks'])} policy conditions passed; {count('inconsistency')} inconsistencies and "
        f"{count('potential_fraud_indicator')} potential fraud indicators were noted, and "
        f"{count('data_quality')} items need checking against the originals because of reading quality.",
    ]
    if fails:
        parts.append("Policy conditions not met: " + "; ".join(f"{c['title']} ({c['clause'] or 'policy terms'})" for c in fails) + ".")
    if state.get("missing_documents"):
        parts.append("Missing documents: " + ", ".join(d["document_type"].replace("_", " ") for d in state["missing_documents"]) + ".")
    parts.append("This is an advisory assessment; the final decision rests with the authorised claims officer.")
    return " ".join(parts)


def write_summary(state: dict[str, Any]) -> tuple[str, str]:
    """Return (summary, source) where source is 'llm' or 'template'."""
    fallback = template_summary(state)
    model = get_chat_model()
    if model is None:
        return fallback, "template"

    rec = Recommendation(state["recommendation"])
    context = retrieve(" ".join(r for r in state["rationale"][:5]), state["claim"]["policy_number"])
    findings = "\n".join(f"- [{x['kind']}/{x['severity']}] {x['title']}: {x['detail']}" for x in state["findings"][:40])
    checks = "\n".join(f"- {c['title']}: {c['status']} - {c['detail']}" for c in state["policy_checks"])
    user = (f"Claim {state['claim']['claim_number']} ({state['claim']['category']}), amount {state['claim']['claim_amount']} "
            f"{state['claim']['currency']}.\nRationale:\n" + "\n".join(f"- {r}" for r in state["rationale"]) +
            f"\nPolicy checks:\n{checks}\nFindings:\n{findings}\nGuidelines:\n" + "\n".join(f"- {c}" for c in context))
    try:
        resp = model.invoke([("system", SYSTEM.format(label=LABELS[rec])), ("user", user)])
        text = str(resp.content).strip()
    except Exception as exc:
        log.warning("Narrative LLM call failed: %s", exc)
        return fallback, "template"
    if not text or PROHIBITED.search(text) or LABELS[rec].lower() not in text.lower() and len(text) < 40:
        log.info("LLM narrative rejected by guardrail; using template")
        return fallback, "template"
    return text, "llm"
