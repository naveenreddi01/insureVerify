"""Application configuration loaded from environment variables / .env."""
from __future__ import annotations

from functools import lru_cache
from pathlib import Path
from typing import Literal

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict

BACKEND_DIR = Path(__file__).resolve().parents[2]


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=(".env", "../.env"), extra="ignore")

    app_name: str = "InsureVerify AI"
    environment: Literal["development", "test", "production"] = "development"
    api_v1_prefix: str = "/api/v1"
    cors_origins: list[str] = Field(default_factory=lambda: ["http://localhost:3000"])

    # Database. PostgreSQL in docker/prod; SQLite works for quick local runs and tests.
    database_url: str = "postgresql+psycopg://insureverify:insureverify@localhost:5432/insureverify"
    database_echo: bool = False

    # Authentication
    auth_mode: Literal["dev", "entra"] = "dev"
    entra_tenant_id: str = ""
    entra_client_id: str = ""  # API app registration (audience)
    entra_issuer: str = ""  # optional override, defaults to v2 issuer for the tenant

    # Storage
    storage_backend: Literal["local", "azure_blob"] = "local"
    local_storage_path: Path = BACKEND_DIR / "storage"
    azure_storage_connection_string: str = ""
    azure_storage_container: str = "claim-documents"
    max_upload_mb: int = 25

    # OCR / document intelligence
    ocr_provider: Literal["auto", "azure", "local"] = "auto"
    tesseract_cmd: str | None = None  # path to tesseract.exe; auto-detected when unset
    azure_di_endpoint: str = ""
    azure_di_key: str = ""

    # LLM
    llm_provider: Literal["groq", "openai", "azure_openai", "none"] = "groq"
    llm_model: str = "llama-3.3-70b-versatile"
    llm_temperature: float = 0.0
    groq_api_key: str = ""
    openai_api_key: str = ""
    azure_openai_endpoint: str = ""
    azure_openai_api_key: str = ""
    azure_openai_deployment: str = ""
    azure_openai_api_version: str = "2024-10-21"

    # Vector store
    chroma_enabled: bool = True
    chroma_path: Path = BACKEND_DIR / "chroma"

    # Workflow thresholds
    high_value_claim_threshold: float = 1_000_000.0
    fraud_indicator_investigation_score: float = 0.6
    extraction_min_confidence: float = 0.55

    # Photo verification (biometric). Thresholds are provider-specific: the default 0.363 cosine
    # similarity is OpenCV's published operating point for SFace on LFW. Re-validate on your own
    # consented, representative data before relying on it.
    face_provider: Literal["opencv_sface", "disabled"] = "opencv_sface"
    face_model_dir: Path = BACKEND_DIR / "models" / "face"
    face_match_threshold: float = 0.363
    face_inconclusive_margin: float = 0.06
    face_min_size_px: int = 60

    biometric_retention_days: int = 30
    biometric_consent_notice_version: str = "2026-12-v1"

    # --- Upload security
    malware_scanner: Literal["none", "clamav"] = "none"
    clamav_host: str = "localhost"
    clamav_port: int = 3310
    clamav_timeout_seconds: float = 30.0
    malware_scan_fail_open: bool = False  # if the scanner is down: False = refuse uploads

    # --- Medical underwriting
    # Medical/identity data is never sent to an external LLM unless this is explicitly enabled
    # after authorisation and contractual privacy safeguards (DPA, no-retention terms) are in place.
    medical_llm_allowed: bool = False
    medical_min_extraction_confidence: float = 0.6  # below this a value is UNABLE_TO_VALIDATE
    medical_retention_days: int = 3650


@lru_cache
def get_settings() -> Settings:
    return Settings()
