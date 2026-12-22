from __future__ import annotations

from collections import defaultdict
from datetime import date
from decimal import Decimal

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.models import AuditLog, Claim, ClaimDocument
from app.models.enums import ClaimStatus, DocumentStatus, Recommendation
from app.schemas.dashboard import ActivityItem, CategoryStat, DashboardKpis, DashboardOut, MonthlyStat

OPEN = [ClaimStatus.SUBMITTED, ClaimStatus.UNDER_VERIFICATION, ClaimStatus.AI_ASSESSED,
        ClaimStatus.AWAITING_DOCUMENTS, ClaimStatus.UNDER_INVESTIGATION]

ACTION_TEXT = {
    "claim_created": "registered the claim",
    "claim_updated": "updated claim details",
    "document_uploaded": "uploaded a document",
    "document_processed": "document processing finished",
    "document_deleted": "removed a document",
    "ai_assessment_completed": "AI verification completed",
    "officer_approve": "approved the claim",
    "officer_reject": "rejected the claim",
    "officer_request_documents": "requested additional documents",
    "officer_refer_investigation": "referred the claim for investigation",
}


def build_dashboard(db: Session) -> DashboardOut:
    count = lambda *w: db.scalar(select(func.count()).select_from(Claim).where(*w)) or 0  # noqa: E731
    open_rec = lambda r: count(Claim.latest_recommendation == r, Claim.status.in_(OPEN))  # noqa: E731

    kpis = DashboardKpis(
        total_claims=count(),
        pending_claims=count(Claim.status.in_(OPEN)),
        documents_under_verification=db.scalar(select(func.count()).select_from(ClaimDocument).where(
            ClaimDocument.status.in_([DocumentStatus.UPLOADED, DocumentStatus.PROCESSING]))) or 0,
        recommended_for_approval=open_rec(Recommendation.APPROVE),
        requiring_investigation=open_rec(Recommendation.INVESTIGATE) + count(Claim.status == ClaimStatus.UNDER_INVESTIGATION,
                                                                             Claim.latest_recommendation != Recommendation.INVESTIGATE),
        recommended_for_rejection=open_rec(Recommendation.REJECT),
        awaiting_documents=count(Claim.status == ClaimStatus.AWAITING_DOCUMENTS),
        total_claim_amount=db.scalar(select(func.coalesce(func.sum(Claim.claim_amount), 0))) or Decimal(0),
        approved_amount=db.scalar(select(func.coalesce(func.sum(Claim.approved_amount), 0))
                                  .where(Claim.status == ClaimStatus.APPROVED)) or Decimal(0),
    )

    today = date.today()
    months = []
    y, m = today.year, today.month
    for _ in range(12):
        months.append(f"{y:04d}-{m:02d}")
        y, m = (y - 1, 12) if m == 1 else (y, m - 1)
    months.reverse()
    start = date(int(months[0][:4]), int(months[0][5:]), 1)

    agg: dict[str, dict] = {k: {"claims": 0, "amount": Decimal(0), "approved": 0, "rejected": 0} for k in months}
    for inc, amt, st in db.execute(select(Claim.incident_date, Claim.claim_amount, Claim.status).where(Claim.incident_date >= start)):
        key = f"{inc.year:04d}-{inc.month:02d}"
        if key in agg:
            a = agg[key]
            a["claims"] += 1
            a["amount"] += amt
            a["approved"] += st == ClaimStatus.APPROVED
            a["rejected"] += st == ClaimStatus.REJECTED

    cats: dict[str, list] = defaultdict(lambda: [0, Decimal(0)])
    for cat, n, amt in db.execute(select(Claim.category, func.count(), func.coalesce(func.sum(Claim.claim_amount), 0)).group_by(Claim.category)):
        cats[cat.value] = [n, amt]

    claim_numbers = dict(db.execute(select(Claim.id, Claim.claim_number)).all())
    by_str = {str(k): v for k, v in claim_numbers.items()}
    activity = []
    for log in db.scalars(select(AuditLog).where(AuditLog.action != "document_processed")
                          .order_by(AuditLog.created_at.desc()).limit(15)):
        num = by_str.get(log.entity_id)
        text = ACTION_TEXT.get(log.action, log.action.replace("_", " "))
        if log.action == "ai_assessment_completed" and log.data.get("recommendation"):
            text += f": {log.data['recommendation'].replace('_', ' ')}"
        activity.append(ActivityItem(id=str(log.id), created_at=log.created_at, action=log.action, entity_type=log.entity_type,
                                     entity_id=log.entity_id, claim_number=num, actor_name=log.actor_name,
                                     message=f"{log.actor_name} {text}" if log.actor_name != "system" else text.capitalize()))

    return DashboardOut(
        kpis=kpis,
        monthly=[MonthlyStat(month=k, **v) for k, v in agg.items()],
        categories=[CategoryStat(category=k, claims=v[0], amount=v[1]) for k, v in sorted(cats.items(), key=lambda x: -x[1][0])],
        recent_activity=activity,
    )
