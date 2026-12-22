from __future__ import annotations

import os
import sys
import tempfile
from datetime import date
from decimal import Decimal
from pathlib import Path

import pytest

_TMP = Path(tempfile.mkdtemp(prefix="insureverify-test-"))
os.environ.update({
    "ENVIRONMENT": "test",
    "DATABASE_URL": f"sqlite:///{_TMP / 'test.db'}",
    "LOCAL_STORAGE_PATH": str(_TMP / "storage"),
    "AUTH_MODE": "dev",
    "CHROMA_ENABLED": "false",
    "LLM_PROVIDER": "none",
    "OCR_PROVIDER": "local",
})
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.database.session import Base, SessionLocal, engine  # noqa: E402
from app.models import InsurancePolicy, InsuranceProduct, User  # noqa: E402
from app.models.enums import InsuranceCategory, UserRole  # noqa: E402

SAMPLES = Path(__file__).resolve().parents[2] / "sample_documents"


@pytest.fixture(scope="session", autouse=True)
def database():
    Base.metadata.create_all(engine)
    db = SessionLocal()
    for email, role in [("officer@test.dev", UserRole.CLAIMS_OFFICER), ("officer2@test.dev", UserRole.CLAIMS_OFFICER),
                        ("analyst@test.dev", UserRole.CLAIMS_ANALYST), ("viewer@test.dev", UserRole.VIEWER),
                        ("underwriter@test.dev", UserRole.UNDERWRITER)]:
        db.add(User(email=email, display_name=email.split("@")[0].title(), role=role))
    db.add(InsurancePolicy(policy_number="HLT-2026-0001", category=InsuranceCategory.HEALTH, product_name="Care",
                           holder_name="Priya Sharma", sum_insured=Decimal("500000"), start_date=date(2026, 1, 1),
                           end_date=date(2026, 12, 31), terms={"initial_waiting_days": 30, "copay_percent": 10}))
    db.add(InsuranceProduct(code="TERM-LIFE-DEMO", name="Synthetic Term Life", category=InsuranceCategory.LIFE))
    db.add(InsuranceProduct(code="HEALTH-DEMO", name="Synthetic Health Cover", category=InsuranceCategory.HEALTH))
    db.commit()
    db.close()
    if not (SAMPLES / "health_hospital_bill.pdf").exists():
        sys.path.insert(0, str(SAMPLES))
        import generate  # type: ignore

        generate.build(SAMPLES)
    yield


@pytest.fixture
def client():
    from fastapi.testclient import TestClient

    from app.main import app

    return TestClient(app)


def as_user(email: str) -> dict[str, str]:
    return {"X-Dev-User": email}


# ---------------------------------------------------------------- pure-function fixtures
@pytest.fixture
def health_claim() -> dict:
    return {"id": "c1", "claim_number": "CLM-T-1", "category": "health", "policy_number": "HLT-1",
            "claimant_name": "Priya Sharma", "incident_date": "2026-11-03", "claim_amount": "84500", "currency": "INR",
            "description": "appendicitis surgery", "details": {}, "created_at": "2026-11-10T00:00:00"}


@pytest.fixture
def health_policy() -> dict:
    return {"policy_number": "HLT-1", "category": "health", "product_name": "Care", "holder_name": "Priya Sharma",
            "sum_insured": "500000", "deductible": "0", "start_date": "2026-01-01", "end_date": "2026-12-31",
            "is_active": True, "premium_paid": True, "terms": {"initial_waiting_days": 30}}


def make_doc(doc_id: str, dtype: str, fields: dict, conf: float = 0.95, **extra) -> dict:
    return {"id": doc_id, "filename": f"{doc_id}.pdf", "document_type": dtype, "detected_type": dtype,
            "status": "processed", "ocr_confidence": conf, "forensics": {}, "processing_error": None, "text": "",
            "extracted_fields": {k: {"value": v, "confidence": conf, "method": "pattern"} for k, v in fields.items()}, **extra}
