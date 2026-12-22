"""Claim lifecycle: create/update, AI assessment, and human decisions."""
from __future__ import annotations

import uuid
from decimal import Decimal

from fastapi import HTTPException, status
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.agents.llm import llm_identity
from app.core.security import Permission, has_permission
from app.models import Assessment, Claim, ClaimDecision, Customer, Finding, User
from app.models.enums import (
    FINAL_STATUSES,
    ClaimStatus,
    DocumentStatus,
    OfficerDecision,
    Recommendation,
    UserRole,
)
from app.repositories.claims import AuditRepository, ClaimRepository
from app.schemas.claim import (
    AssessmentOut,
    ClaimCreate,
    ClaimDetail,
    ClaimUpdate,
    CustomerSummary,
    DecisionCreate,
    DocumentOut,
    PolicyOut,
)
from app.workflows.claim_verification import run_verification


class ClaimService:
    def __init__(self, db: Session):
        self.db = db
        self.repo = ClaimRepository(db)
        self.audit = AuditRepository(db)

    # ------------------------------------------------------------------ CRUD
    def get_or_404(self, claim_id: uuid.UUID, full: bool = True) -> Claim:
        claim = self.repo.get(claim_id, full=full)
        if claim is None:
            raise HTTPException(status.HTTP_404_NOT_FOUND, "Claim not found")
        return claim

    def create(self, data: ClaimCreate, user: User) -> Claim:
        policy = self.repo.policy_by_number(data.policy_number)
        if policy and policy.category != data.category:
            raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT,
                                f"Policy {policy.policy_number} is a {policy.category.value} policy, not {data.category.value}")
        if data.customer_id and self.db.get(Customer, data.customer_id) is None:
            raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, "Customer not found")
        if policy and data.customer_id and policy.customer_id and policy.customer_id != data.customer_id:
            raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, "This policy belongs to a different customer")
        claim = Claim(**data.model_dump(), claim_number=self.repo.next_claim_number(), status=ClaimStatus.SUBMITTED,
                      policy_id=policy.id if policy else None, created_by_id=user.id)
        claim.policy_number = data.policy_number.strip().upper()
        self.db.add(claim)
        self.db.flush()
        self.audit.log("claim", claim.id, "claim_created", user, claim_number=claim.claim_number,
                       amount=data.claim_amount, category=data.category, policy_found=policy is not None)
        self.db.commit()
        return claim

    def update(self, claim: Claim, data: ClaimUpdate, user: User) -> Claim:
        if claim.status in FINAL_STATUSES:
            raise HTTPException(status.HTTP_409_CONFLICT, "A decided claim cannot be edited")
        changes = {}
        for k, v in data.model_dump(exclude_unset=True).items():
            if k == "customer_id" and v and self.db.get(Customer, v) is None:
                raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, "Customer not found")
            if k == "policy_number" and v:
                v = v.strip().upper()
                policy = self.repo.policy_by_number(v)
                claim.policy_id = policy.id if policy else None
            old = getattr(claim, k)
            if old != v:
                changes[k] = {"from": old, "to": v}
                setattr(claim, k, v)
        if changes:
            self.audit.log("claim", claim.id, "claim_updated", user, changes=changes)
            if claim.latest_recommendation:  # material data changed - previous assessment is stale
                self.audit.log("claim", claim.id, "assessment_marked_stale", user)
        self.db.commit()
        return claim

    # ------------------------------------------------------------------ AI assessment
    def snapshot(self, claim: Claim) -> tuple[dict, dict | None, list[dict]]:
        c = {"id": str(claim.id), "claim_number": claim.claim_number, "category": claim.category.value,
             "policy_number": claim.policy_number, "claimant_name": claim.claimant_name,
             "incident_date": claim.incident_date.isoformat(), "claim_amount": str(claim.claim_amount),
             "currency": claim.currency, "description": claim.description or "", "details": claim.details or {},
             "created_at": claim.created_at.isoformat()}
        p = None
        if claim.policy:
            pol = claim.policy
            p = {"policy_number": pol.policy_number, "category": pol.category.value, "product_name": pol.product_name,
                 "holder_name": pol.holder_name, "sum_insured": str(pol.sum_insured), "deductible": str(pol.deductible),
                 "start_date": pol.start_date.isoformat(), "end_date": pol.end_date.isoformat(),
                 "is_active": pol.is_active, "premium_paid": pol.premium_paid, "terms": pol.terms or {}}
        docs = [{"id": str(d.id), "filename": d.original_filename, "document_type": d.document_type.value,
                 "detected_type": d.detected_type.value if d.detected_type else None, "status": d.status.value,
                 "ocr_confidence": d.ocr_confidence, "extracted_fields": d.extracted_fields or {},
                 "forensics": d.forensics or {}, "processing_error": d.processing_error,
                 "text": (d.extracted_text or "")[:20000]}
                for d in claim.documents]
        return c, p, docs

    def run_assessment(self, claim: Claim, user: User) -> Assessment:
        if claim.status in FINAL_STATUSES:
            raise HTTPException(status.HTTP_409_CONFLICT, "Claim is already decided")
        pending = [d.original_filename for d in claim.documents if d.status in (DocumentStatus.UPLOADED, DocumentStatus.PROCESSING)]
        if pending:
            raise HTTPException(status.HTTP_409_CONFLICT, f"Documents still processing: {', '.join(pending)}")

        claim.status = ClaimStatus.UNDER_VERIFICATION
        self.db.commit()

        c, p, docs = self.snapshot(claim)
        result = run_verification(c, p, docs, self.repo.history(claim))

        # Persist LLM-enriched fields so reviewers see what was used.
        by_id = {str(d.id): d for d in claim.documents}
        for d in result["documents"]:
            if d.get("llm_added_fields") and d["id"] in by_id:
                by_id[d["id"]].extracted_fields = d["extracted_fields"]

        version = (self.db.scalar(select(func.max(Assessment.version)).where(Assessment.claim_id == claim.id)) or 0) + 1
        provider, model = llm_identity()
        rec = Recommendation(result["recommendation"])
        a = Assessment(
            claim_id=claim.id, version=version, recommendation=rec, confidence=result["confidence"],
            risk_score=result["risk_score"], summary=result["summary"], rationale=result["rationale"],
            policy_checks=result.get("policy_checks", []),
            required_documents=[m["document_type"] for m in result.get("missing_documents", [])],
            recommended_payable_amount=Decimal(result["payable_amount"]) if result.get("payable_amount") and rec == Recommendation.APPROVE else None,
            llm_provider=provider if result.get("summary_source") == "llm" else "rules",
            llm_model=model if result.get("summary_source") == "llm" else "deterministic-v1",
            workflow_trace=result["trace"], triggered_by_id=user.id,
        )
        a.findings = [Finding(kind=f["kind"], severity=f["severity"], code=f["code"], title=f["title"][:255],
                              detail=f["detail"], evidence=f["evidence"], source=f["source"]) for f in result["findings"]]
        self.db.add(a)
        claim.latest_recommendation = rec
        claim.risk_score = result["risk_score"]
        claim.status = ClaimStatus.AWAITING_DOCUMENTS if rec == Recommendation.MORE_DOCUMENTS else ClaimStatus.AI_ASSESSED
        self.db.flush()
        self.audit.log("claim", claim.id, "ai_assessment_completed", user, assessment_id=a.id, version=version,
                       recommendation=rec, risk_score=a.risk_score, confidence=a.confidence)
        self.db.commit()
        self.db.refresh(a)
        return a

    # ------------------------------------------------------------------ human decision
    def decide(self, claim: Claim, data: DecisionCreate, user: User) -> ClaimDecision:
        if not has_permission(user, Permission.DECISION_MAKE):
            raise HTTPException(status.HTTP_403_FORBIDDEN, "Only authorised claims officers can record decisions")
        if claim.status in FINAL_STATUSES:
            raise HTTPException(status.HTTP_409_CONFLICT, "Claim already has a final decision")
        if claim.created_by_id == user.id and user.role != UserRole.ADMIN:
            raise HTTPException(status.HTTP_403_FORBIDDEN, "Four-eyes rule: you cannot decide a claim you registered")

        latest = claim.assessments[0] if claim.assessments else None
        final = data.decision in (OfficerDecision.APPROVE, OfficerDecision.REJECT)
        if final:
            if latest is None:
                raise HTTPException(status.HTTP_409_CONFLICT, "Run the AI verification before a final decision")
            newest_doc = max((d.created_at for d in claim.documents), default=None)
            if newest_doc and newest_doc > latest.created_at:
                raise HTTPException(status.HTTP_409_CONFLICT, "Documents were added after the last assessment; re-run verification")

        ai = latest.recommendation if latest else None
        overrides = (data.decision == OfficerDecision.APPROVE and ai in (Recommendation.REJECT, Recommendation.INVESTIGATE, Recommendation.MORE_DOCUMENTS)) or \
                    (data.decision == OfficerDecision.REJECT and ai == Recommendation.APPROVE)
        if overrides and not data.acknowledge_ai_override:
            raise HTTPException(status.HTTP_409_CONFLICT,
                                "This decision differs from the AI recommendation; confirm the override and document the reason")

        amount = None
        if data.decision == OfficerDecision.APPROVE:
            amount = data.approved_amount if data.approved_amount is not None else (latest.recommended_payable_amount or claim.claim_amount)
            cap = claim.policy.sum_insured if claim.policy else claim.claim_amount
            if amount > min(cap, claim.claim_amount):
                raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, "Approved amount exceeds the claimed amount or sum insured")

        decision = ClaimDecision(claim_id=claim.id, assessment_id=latest.id if latest else None, decision=data.decision,
                                 approved_amount=amount, reason=data.reason, ai_recommendation=ai, overrides_ai=overrides,
                                 decided_by_id=user.id)
        self.db.add(decision)
        claim.status = {OfficerDecision.APPROVE: ClaimStatus.APPROVED, OfficerDecision.REJECT: ClaimStatus.REJECTED,
                        OfficerDecision.REQUEST_DOCUMENTS: ClaimStatus.AWAITING_DOCUMENTS,
                        OfficerDecision.REFER_INVESTIGATION: ClaimStatus.UNDER_INVESTIGATION}[data.decision]
        if amount is not None:
            claim.approved_amount = amount
        self.db.flush()
        self.audit.log("claim", claim.id, f"officer_{data.decision.value}", user, decision_id=decision.id,
                       ai_recommendation=ai, overrides_ai=overrides, approved_amount=amount, reason=data.reason)
        self.db.commit()
        self.db.refresh(decision)
        return decision

    # ------------------------------------------------------------------ presentation
    def to_detail(self, claim: Claim, user: User) -> ClaimDetail:
        latest = claim.assessments[0] if claim.assessments else None
        actions = []
        open_ = claim.status not in FINAL_STATUSES
        if open_ and has_permission(user, Permission.CLAIM_WRITE):
            actions.append("edit")
        if open_ and has_permission(user, Permission.DOCUMENT_UPLOAD):
            actions.append("upload")
        if open_ and has_permission(user, Permission.ASSESSMENT_RUN) and claim.documents:
            actions.append("assess")
        if open_ and has_permission(user, Permission.DECISION_MAKE) and (claim.created_by_id != user.id or user.role == UserRole.ADMIN):
            actions.append("decide")
        from app.services.customers import active_biometric_consent

        cust = None
        if claim.customer:
            cust = CustomerSummary.model_validate(claim.customer).model_copy(
                update={"biometric_consent": active_biometric_consent(claim.customer) is not None})
        return ClaimDetail(
            customer=cust,
            **{k: getattr(claim, k) for k in ("id", "claim_number", "category", "status", "policy_number", "claimant_name",
                                              "incident_date", "claim_amount", "currency", "latest_recommendation",
                                              "risk_score", "created_at", "updated_at", "claimant_email", "claimant_phone",
                                              "description", "details", "approved_amount")},
            document_count=len(claim.documents),
            policy=PolicyOut.model_validate(claim.policy) if claim.policy else None,
            documents=[DocumentOut.model_validate(d) for d in claim.documents],
            latest_assessment=AssessmentOut.model_validate(latest) if latest else None,
            decisions=claim.decisions,
            allowed_actions=actions,
        )
