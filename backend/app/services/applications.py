"""Applicant registration: an applicant is a customer; an application ties the applicant to an
insurance product for one underwriting case."""
from __future__ import annotations

import uuid
from datetime import date, datetime, timezone

from fastapi import HTTPException, status
from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session, selectinload

from app.models import Application, Claim, Customer, InsurancePolicy, InsuranceProduct, User
from app.models.enums import ApplicationStatus
from app.repositories.claims import AuditRepository
from app.schemas.claim import DocumentOut
from app.schemas.medical import (
    ApplicantCreate,
    ApplicationDetail,
    ApplicationOut,
    AssessmentSummary,
    MedicalRequirementsUpdate,
)
from app.services.customers import CustomerService


class ApplicationService:
    def __init__(self, db: Session):
        self.db = db
        self.audit = AuditRepository(db)

    # ------------------------------------------------------------------ products
    def products(self, active_only: bool = True) -> list[InsuranceProduct]:
        stmt = select(InsuranceProduct).order_by(InsuranceProduct.name)
        if active_only:
            stmt = stmt.where(InsuranceProduct.is_active.is_(True))
        return list(self.db.scalars(stmt).all())

    def product_or_404(self, code: str) -> InsuranceProduct:
        p = self.db.scalar(select(InsuranceProduct).where(InsuranceProduct.code == code.strip().upper()))
        if p is None:
            raise HTTPException(status.HTTP_404_NOT_FOUND, "Insurance product not found")
        return p

    def set_medical_requirements(self, code: str, data: MedicalRequirementsUpdate, user: User) -> InsuranceProduct:
        """Record the product's required medical tests as entered by an authorised person, with their
        source. Each change gets a new version (part of the assessment fingerprint) and is audited."""
        product = self.product_or_404(code)
        old = product.medical_requirements or {}
        version = int(old.get("version", 0)) + 1
        # required_tests None = not configured; the version keeps counting so fingerprints never repeat.
        product.medical_requirements = {
            "version": version, "required_tests": data.required_tests, "source": data.source,
            "updated_at": datetime.now(timezone.utc).isoformat(), "updated_by_id": str(user.id)}
        self.audit.log("insurance_product", product.id, "medical_requirements_updated", user, product_code=product.code,
                       version=version,
                       previous_version=old.get("version"), previous_required_tests=old.get("required_tests"),
                       required_tests=data.required_tests, source=data.source)
        self.db.commit()
        self.db.refresh(product)
        return product

    # ------------------------------------------------------------------ applications
    def get_or_404(self, application_id: uuid.UUID) -> Application:
        a = self.db.scalar(select(Application).where(Application.id == application_id).options(
            selectinload(Application.customer), selectinload(Application.product),
            selectinload(Application.documents), selectinload(Application.assessments)))
        if a is None:
            raise HTTPException(status.HTTP_404_NOT_FOUND, "Application not found")
        return a

    def _next_reference(self) -> str:
        prefix = f"APP-{date.today().year}-"
        last = self.db.scalar(select(func.max(Application.reference)).where(Application.reference.like(f"{prefix}%")))
        return f"{prefix}{(int(last.rsplit('-', 1)[1]) + 1) if last else 1:06d}"

    def register(self, data: ApplicantCreate, user: User) -> Application:
        product = self.db.scalar(select(InsuranceProduct).where(func.upper(InsuranceProduct.code) == data.product_code.upper()))
        if product is None or not product.is_active:
            raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, f"Unknown or inactive insurance product '{data.product_code}'")

        if data.customer_id is not None:
            customer = self.db.get(Customer, data.customer_id)
            if customer is None:
                raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, "Customer not found")
        else:
            customer = CustomerService(self.db).create(data.customer, user)  # validates and masks identifiers

        policy_number = data.policy_number.strip().upper() if data.policy_number else None
        if policy_number:
            policy = self.db.scalar(select(InsurancePolicy).where(func.upper(InsurancePolicy.policy_number) == policy_number))
            if policy is None:
                raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, f"Policy {policy_number} not found")
            if policy.category != product.category:
                raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT,
                                    f"Policy {policy_number} is a {policy.category} policy; the product is {product.category}")
            if policy.customer_id and policy.customer_id != customer.id:
                raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, f"Policy {policy_number} belongs to another customer")
        if data.claim_id is not None and self.db.get(Claim, data.claim_id) is None:
            raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, "Claim not found")

        app = Application(reference=self._next_reference(), customer_id=customer.id, product_id=product.id,
                          policy_number=policy_number, claim_id=data.claim_id, declared_age=data.declared_age,
                          created_by_id=user.id)
        self.db.add(app)
        self.db.flush()
        self.audit.log("application", app.id, "application_registered", user, reference=app.reference,
                       customer_id=customer.id, product=product.code)
        self.db.commit()
        return self.get_or_404(app.id)

    def search(self, q: str | None, status_: ApplicationStatus | None, page: int, page_size: int) -> tuple[list[ApplicationOut], int]:
        stmt = select(Application).join(Customer, Application.customer_id == Customer.id)
        if q:
            like = f"%{q.strip()}%"
            stmt = stmt.where(or_(Application.reference.ilike(like), Customer.full_name.ilike(like),
                                  Customer.customer_number.ilike(like), Application.policy_number.ilike(like)))
        if status_:
            stmt = stmt.where(Application.status == status_)
        total = self.db.scalar(select(func.count()).select_from(stmt.subquery())) or 0
        rows = self.db.scalars(stmt.order_by(Application.created_at.desc()).offset((page - 1) * page_size).limit(page_size)
                               .options(selectinload(Application.customer), selectinload(Application.product),
                                        selectinload(Application.documents), selectinload(Application.assessments))).all()
        return [self.to_out(a) for a in rows], total

    @staticmethod
    def to_out(a: Application) -> ApplicationOut:
        latest = a.assessments[0] if a.assessments else None
        return ApplicationOut.model_validate(a).model_copy(update={
            "document_count": len(a.documents),
            "latest_assessment": AssessmentSummary.model_validate(latest) if latest else None})

    def to_detail(self, a: Application) -> ApplicationDetail:
        out = self.to_out(a)
        return ApplicationDetail(**out.model_dump(), documents=[DocumentOut.model_validate(d) for d in a.documents],
                                 assessments=[AssessmentSummary.model_validate(x) for x in a.assessments])
