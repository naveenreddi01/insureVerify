from __future__ import annotations

from datetime import datetime
from decimal import Decimal

from pydantic import BaseModel


class DashboardKpis(BaseModel):
    total_claims: int
    pending_claims: int
    documents_under_verification: int
    recommended_for_approval: int
    requiring_investigation: int
    recommended_for_rejection: int
    awaiting_documents: int
    total_claim_amount: Decimal
    approved_amount: Decimal


class MonthlyStat(BaseModel):
    month: str  # YYYY-MM
    claims: int
    amount: Decimal
    approved: int
    rejected: int


class CategoryStat(BaseModel):
    category: str
    claims: int
    amount: Decimal


class ActivityItem(BaseModel):
    id: str
    created_at: datetime
    action: str
    entity_type: str
    entity_id: str
    claim_number: str | None
    actor_name: str
    message: str


class DashboardOut(BaseModel):
    kpis: DashboardKpis
    monthly: list[MonthlyStat]
    categories: list[CategoryStat]
    recent_activity: list[ActivityItem]
