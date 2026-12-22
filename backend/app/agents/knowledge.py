"""ChromaDB-backed retrieval of policy wording and claims guidelines (RAG context for the
assessment narrative). Optional: if Chroma is unavailable, retrieval returns nothing."""
from __future__ import annotations

import logging
from functools import lru_cache

from app.core.config import get_settings

log = logging.getLogger(__name__)

GUIDELINES = [
    ("guideline-human-decision", "AI assessments are advisory. Only an authorised claims officer may approve or reject a claim."),
    ("guideline-fraud-language", "Do not describe a claim or document as fraudulent. Describe observed facts, inconsistencies "
                                 "and potential indicators, and recommend investigation where warranted."),
    ("guideline-rejection", "A rejection must cite the specific policy clause or condition that is not satisfied."),
    ("guideline-ocr", "OCR misreads and unusual formatting are data-quality issues and must be verified against the original."),
    ("guideline-health-waiting", "Health policies typically apply a 30-day initial waiting period except for accidents, and "
                                 "longer specific waiting periods for listed conditions."),
    ("guideline-life-sec45", "Life policies cannot be repudiated on grounds of misstatement after three years from inception "
                             "(Section 45, Insurance Act). Early claims are investigated, not automatically rejected."),
    ("guideline-vehicle-dl", "Motor own-damage claims require the driver to hold a valid licence for the vehicle class at the "
                             "time of the accident."),
]


@lru_cache
def _collection():
    s = get_settings()
    if not s.chroma_enabled:
        return None
    try:
        import chromadb

        client = chromadb.PersistentClient(path=str(s.chroma_path))
        col = client.get_or_create_collection("policy_knowledge")
        col.upsert(ids=[g[0] for g in GUIDELINES], documents=[g[1] for g in GUIDELINES],
                   metadatas=[{"type": "guideline"} for _ in GUIDELINES])
        return col
    except Exception as exc:
        log.warning("ChromaDB unavailable: %s", exc)
        return None


def index_policy(policy: dict) -> None:
    col = _collection()
    if col is None:
        return
    terms = policy.get("terms") or {}
    chunks = [f"{policy['product_name']} ({policy['category']}): {k.replace('_', ' ')} = {v}" for k, v in terms.items()]
    if chunks:
        col.upsert(ids=[f"{policy['policy_number']}-{i}" for i in range(len(chunks))], documents=chunks,
                   metadatas=[{"type": "policy", "policy_number": policy["policy_number"]} for _ in chunks])


def retrieve(query: str, policy_number: str | None = None, k: int = 5) -> list[str]:
    col = _collection()
    if col is None:
        return [g[1] for g in GUIDELINES[:3]]
    try:
        where = {"$or": [{"type": "guideline"}, {"policy_number": policy_number}]} if policy_number else None
        res = col.query(query_texts=[query], n_results=k, where=where)
        return res.get("documents", [[]])[0]
    except Exception as exc:
        log.warning("Chroma query failed: %s", exc)
        return []
