"""Configurable LLM provider factory (Groq default; OpenAI / Azure OpenAI supported).

Returns ``None`` when no provider is configured - every agent has a deterministic fallback,
so the platform remains usable (and testable) without network access.
"""
from __future__ import annotations

import logging
from functools import lru_cache

from app.core.config import get_settings

log = logging.getLogger(__name__)


@lru_cache
def get_chat_model():
    s = get_settings()
    try:
        if s.llm_provider == "groq" and s.groq_api_key:
            from langchain_groq import ChatGroq

            return ChatGroq(model=s.llm_model, temperature=s.llm_temperature, api_key=s.groq_api_key, max_retries=2)
        if s.llm_provider == "openai" and s.openai_api_key:
            from langchain_openai import ChatOpenAI

            return ChatOpenAI(model=s.llm_model, temperature=s.llm_temperature, api_key=s.openai_api_key)
        if s.llm_provider == "azure_openai" and s.azure_openai_endpoint:
            from langchain_openai import AzureChatOpenAI

            return AzureChatOpenAI(azure_endpoint=s.azure_openai_endpoint, api_key=s.azure_openai_api_key,
                                   azure_deployment=s.azure_openai_deployment, api_version=s.azure_openai_api_version,
                                   temperature=s.llm_temperature)
    except ImportError as exc:
        log.warning("LLM provider %s unavailable: %s", s.llm_provider, exc)
    return None


def llm_identity() -> tuple[str | None, str | None]:
    s = get_settings()
    return (s.llm_provider, s.llm_model) if get_chat_model() is not None else ("rules", "deterministic-v1")
