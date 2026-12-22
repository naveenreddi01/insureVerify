"""LLM-assisted field extraction: fills fields the deterministic patterns could not read.

LLM-sourced values are capped at a modest confidence and tagged ``method=llm`` so they can be
verified facts only when corroborated, and never by themselves create a high-weight
inconsistency.
"""
from __future__ import annotations

import json
import logging
import re
from typing import Any

from app.agents.llm import get_chat_model
from app.document_processing.field_extraction import FIELD_PATTERNS, normalize_id, parse_amount, parse_date

log = logging.getLogger(__name__)

PROMPT = """You extract fields from an insurance claim document. Return ONLY a JSON object.
Use exactly these keys when the value is explicitly present in the text: {keys}.
Dates must be YYYY-MM-DD. Amounts must be plain numbers. Omit any key you cannot find verbatim.
Never guess or infer values that are not written in the document.

Document type: {doc_type}
--- DOCUMENT TEXT ---
{text}
--- END ---"""

LLM_CONFIDENCE_CAP = 0.6


def enrich_fields(doc: dict[str, Any]) -> dict[str, Any]:
    model = get_chat_model()
    text = (doc.get("text") or "").strip()
    fields = dict(doc.get("extracted_fields") or {})
    missing = [k for k in FIELD_PATTERNS if k not in fields]
    if model is None or not text or not missing:
        return fields
    try:
        resp = model.invoke(PROMPT.format(keys=", ".join(missing), doc_type=doc["document_type"], text=text[:12000]))
        m = re.search(r"\{.*\}", str(resp.content), re.DOTALL)
        data = json.loads(m.group(0)) if m else {}
    except Exception as exc:
        log.warning("LLM extraction failed for %s: %s", doc.get("id"), exc)
        return fields

    ocr_conf = float(doc.get("ocr_confidence") or 0.5)
    for key, raw in data.items():
        if key not in missing or raw in (None, ""):
            continue
        kind = FIELD_PATTERNS[key][0]
        value: Any = str(raw).strip()
        if kind == "date":
            d = parse_date(value)
            value = d.isoformat() if d else None
        elif kind == "amount":
            a = parse_amount(re.sub(r"[^\d.,]", "", value))
            value = str(a) if a else None
        elif kind == "id":
            value = normalize_id(value)
        # Guard against hallucination: the value (or its digits) must appear in the source text.
        if value and _grounded(str(raw), text):
            fields[key] = {"value": value, "raw": str(raw)[:160], "confidence": round(min(LLM_CONFIDENCE_CAP, ocr_conf), 3),
                           "method": "llm"}
    return fields


def _grounded(raw: str, text: str) -> bool:
    t = re.sub(r"\s+", " ", text.lower())
    r = re.sub(r"\s+", " ", raw.lower()).strip()
    if r and r in t:
        return True
    digits = re.sub(r"\D", "", r)
    return len(digits) >= 4 and digits in re.sub(r"\D", "", t)
