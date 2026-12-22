"""Applicants, applicant documents and medical assessments."""
from __future__ import annotations

import uuid

from fastapi import APIRouter, BackgroundTasks, Depends, File, Form, HTTPException, Query, UploadFile, status
from fastapi.responses import JSONResponse, Response
from pydantic import BaseModel
from sqlalchemy.orm import Session

from app.core.security import Permission, has_permission, require
from app.database.session import get_db
from app.models import ClaimDocument, User
from app.models.enums import (
    IDENTITY_DOCUMENT_TYPES,
    ApplicationStatus,
    DataQualityIssueType,
    DocumentType,
    Severity,
    ReviewStatus,
    TestFailureType,
    TestValidationStatus,
)
from app.repositories.claims import AuditRepository
from app.schemas.claim import DocumentOut
from app.schemas.common import Page
from app.schemas.medical import (
    ApplicantCreate,
    ApplicantIdentityItem,
    ApplicantIdentityOut,
    ApplicationDetail,
    ApplicationOut,
    DataQualityIssueOut,
    DataQualitySummary,
    MedicalAssessmentCreate,
    MedicalAssessmentOut,
    MedicalRequirementsUpdate,
    ProductOut,
    TestResultOut,
    ValidationFindingOut,
    ValidationSummary,
)
from app.services import documents as doc_service
from app.services import applicant_identity as identity_service
from app.services.applicant_identity import ApplicantIdentityService
from app.services.applications import ApplicationService
from app.services.medical import MedicalService
from app.services.storage import get_storage

router = APIRouter(tags=["medical"])

MAX_FILES_PER_UPLOAD = 10


# ---------------------------------------------------------------- products and applicants
@router.get("/insurance-products", response_model=list[ProductOut])
def list_products(db: Session = Depends(get_db), _: User = Depends(require(Permission.CUSTOMER_READ))):
    return ApplicationService(db).products()


@router.get("/insurance-products/{code}", response_model=ProductOut)
def get_product(code: str, db: Session = Depends(get_db), _: User = Depends(require(Permission.CUSTOMER_READ))):
    return ApplicationService(db).product_or_404(code)


@router.put("/insurance-products/{code}/medical-requirements", response_model=ProductOut)
def set_medical_requirements(code: str, data: MedicalRequirementsUpdate, db: Session = Depends(get_db),
                             user: User = Depends(require(Permission.RULES_MANAGE))):
    """Configure the medical tests a product requires (test codes, optionally ``ecg``), with the source
    of the requirement. Used by the data-quality check to report missing tests; never inferred."""
    return ApplicationService(db).set_medical_requirements(code, data, user)


@router.post("/applicants", response_model=ApplicationDetail, status_code=status.HTTP_201_CREATED)
def register_applicant(data: ApplicantCreate, db: Session = Depends(get_db),
                       user: User = Depends(require(Permission.CUSTOMER_WRITE))):
    svc = ApplicationService(db)
    return svc.to_detail(svc.register(data, user))


@router.get("/applicants", response_model=Page[ApplicationOut])
def list_applications(q: str | None = Query(default=None, max_length=100), status_: ApplicationStatus | None = Query(default=None, alias="status"),
                      page: int = Query(default=1, ge=1), page_size: int = Query(default=20, ge=1, le=100),
                      db: Session = Depends(get_db), _: User = Depends(require(Permission.CUSTOMER_READ))):
    items, total = ApplicationService(db).search(q, status_, page, page_size)
    return Page(items=items, total=total, page=page, page_size=page_size)


@router.get("/applicants/{application_id}", response_model=ApplicationDetail)
def get_application(application_id: uuid.UUID, db: Session = Depends(get_db),
                    _: User = Depends(require(Permission.CUSTOMER_READ))):
    svc = ApplicationService(db)
    return svc.to_detail(svc.get_or_404(application_id))


# ---------------------------------------------------------------- applicant identity verification
def _identity_out(iv, user: User, reused: bool = False) -> ApplicantIdentityOut:
    data = identity_service.visible(iv, user)
    return ApplicantIdentityOut(**data, reused=reused, discrepancy_count=len(data["discrepancies"] or []),
                                missing_required=sum(1 for m in data["missing"] or [] if m.get("required")))


@router.post("/applicants/{application_id}/identity-verifications", response_model=ApplicantIdentityOut,
             status_code=status.HTTP_201_CREATED)
def run_applicant_identity(application_id: uuid.UUID, db: Session = Depends(get_db),
                           user: User = Depends(require(Permission.ASSESSMENT_RUN, Permission.MEDICAL_READ))):
    """Compare the registered identity with identity documents, medical and laboratory reports.
    Unchanged inputs return the existing run with 200 instead of creating a duplicate."""
    application = ApplicationService(db).get_or_404(application_id)
    iv, created = ApplicantIdentityService(db).verify(application, user)
    out = _identity_out(iv, user, reused=not created)
    if not created:
        return JSONResponse(out.model_dump(mode="json"), status_code=status.HTTP_200_OK)
    return out


@router.get("/applicants/{application_id}/identity-verifications", response_model=list[ApplicantIdentityItem])
def applicant_identity_history(application_id: uuid.UUID, db: Session = Depends(get_db),
                               user: User = Depends(require(Permission.MEDICAL_READ))):
    application = ApplicationService(db).get_or_404(application_id)
    return [ApplicantIdentityItem(**{k: getattr(iv, k) for k in ApplicantIdentityItem.model_fields
                                     if k not in ("discrepancy_count", "missing_required")},
                                  discrepancy_count=len(iv.discrepancies or []),
                                  missing_required=sum(1 for m in iv.missing or [] if m.get("required")))
            for iv in ApplicantIdentityService(db).history(application)]


def _audit_identity_view(db: Session, application_id: uuid.UUID, iv, user: User, what: str) -> None:
    AuditRepository(db).log("application", application_id, "applicant_identity_viewed", user,
                            identity_verification_id=iv.id, view=what)
    db.commit()


@router.get("/applicants/{application_id}/identity-verifications/latest", response_model=ApplicantIdentityOut | None)
def latest_applicant_identity(application_id: uuid.UUID, db: Session = Depends(get_db),
                              user: User = Depends(require(Permission.MEDICAL_READ))):
    application = ApplicationService(db).get_or_404(application_id)
    iv = ApplicantIdentityService(db).latest(application)
    if iv is None:
        return None
    _audit_identity_view(db, application_id, iv, user, "latest")
    return _identity_out(iv, user)


@router.get("/applicants/{application_id}/identity-verifications/{verification_id}", response_model=ApplicantIdentityOut)
def get_applicant_identity(application_id: uuid.UUID, verification_id: uuid.UUID, db: Session = Depends(get_db),
                           user: User = Depends(require(Permission.MEDICAL_READ))):
    application = ApplicationService(db).get_or_404(application_id)
    iv = ApplicantIdentityService(db).get_or_404(application, verification_id)
    _audit_identity_view(db, application_id, iv, user, "detail")
    return _identity_out(iv, user)


@router.get("/applicants/{application_id}/identity-verifications/{verification_id}/comparisons")
def applicant_identity_comparisons(application_id: uuid.UUID, verification_id: uuid.UUID, db: Session = Depends(get_db),
                                   user: User = Depends(require(Permission.MEDICAL_READ))) -> list[dict]:
    """Per field (name, date of birth, gender, age, address, identity number): registered value, the
    values on each source with document, page and OCR confidence, and the calculated result."""
    application = ApplicationService(db).get_or_404(application_id)
    iv = ApplicantIdentityService(db).get_or_404(application, verification_id)
    _audit_identity_view(db, application_id, iv, user, "comparisons")
    return identity_service.visible(iv, user)["field_results"]


@router.get("/applicants/{application_id}/identity-verifications/{verification_id}/discrepancies")
def applicant_identity_discrepancies(application_id: uuid.UUID, verification_id: uuid.UUID, db: Session = Depends(get_db),
                                     user: User = Depends(require(Permission.MEDICAL_READ))) -> dict:
    """Mismatches, items needing review, unverifiable reads and missing identity evidence."""
    application = ApplicationService(db).get_or_404(application_id)
    iv = ApplicantIdentityService(db).get_or_404(application, verification_id)
    _audit_identity_view(db, application_id, iv, user, "discrepancies")
    data = identity_service.visible(iv, user)
    return {"outcome": iv.outcome, "discrepancies": data["discrepancies"], "missing": data["missing"]}


# ---------------------------------------------------------------- documents
@router.post("/medical/documents/upload", response_model=list[DocumentOut], status_code=status.HTTP_201_CREATED)
async def upload_medical_documents(
    background: BackgroundTasks,
    application_id: uuid.UUID = Form(...),
    document_type: DocumentType = Form(DocumentType.MEDICAL_REPORT),
    files: list[UploadFile] = File(...),
    db: Session = Depends(get_db),
    user: User = Depends(require(Permission.DOCUMENT_UPLOAD)),
):
    """Upload one or more PDF/JPEG/PNG files. Each file is size- and type-checked, malware-scanned
    (when a scanner is configured) and then processed in the background (OCR, page classification)."""
    if len(files) > MAX_FILES_PER_UPLOAD:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, f"At most {MAX_FILES_PER_UPLOAD} files per upload")
    application = ApplicationService(db).get_or_404(application_id)
    docs = []
    for f in files:
        data = await f.read()
        doc = doc_service.upload_application_document(db, application, data=data, filename=f.filename or "document",
                                                      declared_type=f.content_type or "", document_type=document_type, user=user)
        db.refresh(application)
        docs.append(doc)
    for doc in docs:
        background.add_task(doc_service.process_document, doc.id)
    return docs


def _app_doc_or_404(db: Session, application_id: uuid.UUID, doc_id: uuid.UUID) -> ClaimDocument:
    doc = db.get(ClaimDocument, doc_id)
    if doc is None or doc.application_id != application_id:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Document not found")
    return doc


def _identity_types() -> set[str]:
    return {t.value for t in IDENTITY_DOCUMENT_TYPES}


@router.get("/applicants/{application_id}/documents/{doc_id}/content")
def application_document_content(application_id: uuid.UUID, doc_id: uuid.UUID, db: Session = Depends(get_db),
                                 user: User = Depends(require(Permission.MEDICAL_READ))):
    """The original file. Combined PDFs often contain ID cards and photographs, so a file with any
    identity page also requires biometric:view. Every access is audited."""
    doc = _app_doc_or_404(db, application_id, doc_id)
    has_identity = (doc.document_type in IDENTITY_DOCUMENT_TYPES or doc.detected_type in IDENTITY_DOCUMENT_TYPES
                    or any(m.get("detected_type") in _identity_types() for m in (doc.page_meta or [])))
    if has_identity and not has_permission(user, Permission.BIOMETRIC_VIEW):
        raise HTTPException(status.HTTP_403_FORBIDDEN, "This file contains identity pages; biometric:view is required")
    AuditRepository(db).log("application", application_id, "medical_document_viewed", user, document_id=doc.id)
    db.commit()
    return Response(get_storage().load(doc.storage_key), media_type=doc.content_type,
                    headers={"Content-Disposition": f'inline; filename="{doc.original_filename}"',
                             "X-Content-Type-Options": "nosniff", "Cache-Control": "private, no-store"})


class DocumentTypeUpdate(BaseModel):
    document_type: DocumentType


@router.patch("/applicants/{application_id}/documents/{doc_id}", response_model=DocumentOut)
def update_application_document(application_id: uuid.UUID, doc_id: uuid.UUID, data: DocumentTypeUpdate,
                                db: Session = Depends(get_db), user: User = Depends(require(Permission.DOCUMENT_UPLOAD))):
    """Change the declared document type (e.g. Aadhaar, geo-tagged photograph) of an uploaded file."""
    application = ApplicationService(db).get_or_404(application_id)
    return doc_service.set_application_document_type(db, application, _app_doc_or_404(db, application_id, doc_id),
                                                     data.document_type, user)


@router.delete("/applicants/{application_id}/documents/{doc_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_application_document(application_id: uuid.UUID, doc_id: uuid.UUID, db: Session = Depends(get_db),
                                user: User = Depends(require(Permission.DOCUMENT_UPLOAD))):
    """Remove an uploaded file. 409 if the application is closed or the file is still being processed.
    Earlier assessment and verification versions are kept; re-run them to exclude the file. Audited."""
    application = ApplicationService(db).get_or_404(application_id)
    doc_service.delete_application_document(db, application, _app_doc_or_404(db, application_id, doc_id), user)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.get("/applicants/{application_id}/documents/{doc_id}/pages")
def application_document_pages(application_id: uuid.UUID, doc_id: uuid.UUID, db: Session = Depends(get_db),
                               user: User = Depends(require(Permission.MEDICAL_READ))):
    """Per-page extracted text and metadata for the document viewer. Text of identity pages is
    withheld unless the user holds biometric:view."""
    doc = _app_doc_or_404(db, application_id, doc_id)
    can_see_identity = has_permission(user, Permission.BIOMETRIC_VIEW)
    meta = {m.get("page"): m for m in (doc.page_meta or [])}
    pages = []
    for i, text in enumerate(doc.page_texts or [], start=1):
        m = meta.get(i, {})
        withheld = m.get("detected_type") in _identity_types() and not can_see_identity
        pages.append({"page": i, "source": m.get("source"), "confidence": m.get("confidence"),
                      "detected_type": m.get("detected_type"), "type_confidence": m.get("type_confidence"),
                      "text": None if withheld else text, "withheld": withheld})
    AuditRepository(db).log("application", application_id, "medical_document_text_viewed", user, document_id=doc.id)
    db.commit()
    return {"document_id": doc.id, "page_count": doc.page_count, "pages": pages}


# ---------------------------------------------------------------- assessments
@router.post("/medical/assessments", response_model=MedicalAssessmentOut, status_code=status.HTTP_201_CREATED)
def create_assessment(data: MedicalAssessmentCreate, db: Session = Depends(get_db),
                      user: User = Depends(require(Permission.ASSESSMENT_RUN))):
    """Runs the medical workflow on the application's processed documents. Identical inputs return
    the existing assessment with 200 instead of creating a new one."""
    application = ApplicationService(db).get_or_404(data.application_id)
    svc = MedicalService(db)
    assessment, created = svc.create(application, user)
    out = svc.to_out(assessment, reused=not created)
    if not created:
        return JSONResponse(out.model_dump(mode="json"), status_code=status.HTTP_200_OK)
    return out


@router.get("/medical/assessments/{assessment_id}", response_model=MedicalAssessmentOut)
def get_assessment(assessment_id: uuid.UUID, db: Session = Depends(get_db), _: User = Depends(require(Permission.MEDICAL_READ))):
    svc = MedicalService(db)
    return svc.to_out(svc.get_or_404(assessment_id))


@router.get("/medical/assessments/{assessment_id}/test-results", response_model=Page[TestResultOut])
def list_test_results(assessment_id: uuid.UUID,
                      validation_status: TestValidationStatus | None = Query(default=None, alias="status"),
                      not_validated: bool = False, section: str | None = Query(default=None, pattern="^(lab|vital|derived)$"),
                      test_code: str | None = Query(default=None, max_length=64), document_id: uuid.UUID | None = None,
                      page_number: int | None = Query(default=None, ge=1, alias="document_page"),
                      failure_type: TestFailureType | None = None,
                      validation_code: str | None = Query(default=None, max_length=32, alias="code"),
                      review_status: ReviewStatus | None = None,
                      page: int = Query(default=1, ge=1), page_size: int = Query(default=100, ge=1, le=500),
                      db: Session = Depends(get_db), user: User = Depends(require(Permission.MEDICAL_READ))):
    """All results, or a subset: ``status=PASS|FAIL|UNABLE_TO_VALIDATE``,
    ``failure_type=BELOW_REFERENCE_RANGE|ABOVE_REFERENCE_RANGE``, ``code`` (e.g. MISSING_VALUE,
    UNIT_MISMATCH), ``review_status``, ``section``, ``test_code``, ``document_id``, ``document_page``."""
    svc = MedicalService(db)
    a = svc.get_or_404(assessment_id)
    items, total = svc.test_results(a, validation_status=validation_status, not_validated=not_validated, section=section,
                                    test_code=test_code, document_id=document_id, page=page_number,
                                    failure_type=failure_type, validation_code=validation_code, review_status=review_status,
                                    page_no=page, page_size=page_size)
    AuditRepository(db).log("application", a.application_id, "medical_results_viewed", user, assessment_id=a.id)
    db.commit()
    return Page(items=items, total=total, page=page, page_size=page_size)


@router.get("/medical/assessments/{assessment_id}/validation-summary", response_model=ValidationSummary)
def validation_summary(assessment_id: uuid.UUID, db: Session = Depends(get_db),
                       _: User = Depends(require(Permission.MEDICAL_READ))):
    """Counts of PASS / FAIL (below, above) / UNABLE_TO_VALIDATE results and pending reviews."""
    svc = MedicalService(db)
    return svc.summary(svc.get_or_404(assessment_id))


@router.get("/medical/assessments/{assessment_id}/findings", response_model=Page[ValidationFindingOut])
def list_findings(assessment_id: uuid.UUID, failure_type: TestFailureType | None = None,
                  review_status: ReviewStatus | None = None,
                  page: int = Query(default=1, ge=1), page_size: int = Query(default=100, ge=1, le=500),
                  db: Session = Depends(get_db), user: User = Depends(require(Permission.MEDICAL_READ))):
    """Registered failures (one per FAIL result) with the exact failure reason and review status."""
    svc = MedicalService(db)
    a = svc.get_or_404(assessment_id)
    items, total = svc.findings(a, failure_type=failure_type, review_status=review_status, page_no=page, page_size=page_size)
    AuditRepository(db).log("application", a.application_id, "medical_findings_viewed", user, assessment_id=a.id)
    db.commit()
    return Page(items=items, total=total, page=page, page_size=page_size)


@router.get("/medical/assessments/{assessment_id}/data-quality", response_model=DataQualitySummary)
def data_quality_summary(assessment_id: uuid.UUID, db: Session = Depends(get_db),
                         _: User = Depends(require(Permission.MEDICAL_READ))):
    """Data-quality status (ACCEPTABLE / MANUAL_REVIEW_REQUIRED / INSUFFICIENT_DATA), issue counts and the
    check against the product's configured medical requirements."""
    svc = MedicalService(db)
    return svc.data_quality_summary(svc.get_or_404(assessment_id))


@router.get("/medical/assessments/{assessment_id}/data-quality/issues", response_model=Page[DataQualityIssueOut])
def list_data_quality_issues(assessment_id: uuid.UUID, issue_type: DataQualityIssueType | None = Query(default=None, alias="type"),
                             severity: Severity | None = None, review_status: ReviewStatus | None = None,
                             document_id: uuid.UUID | None = None,
                             page_number: int | None = Query(default=None, ge=1, alias="document_page"),
                             page: int = Query(default=1, ge=1), page_size: int = Query(default=100, ge=1, le=500),
                             db: Session = Depends(get_db), user: User = Depends(require(Permission.MEDICAL_READ))):
    """Data-quality issues, most severe first, each with its source document and page."""
    svc = MedicalService(db)
    a = svc.get_or_404(assessment_id)
    items, total = svc.data_quality_issues(a, issue_type=issue_type, severity=severity, review_status=review_status,
                                           document_id=document_id, page=page_number, page_no=page, page_size=page_size)
    AuditRepository(db).log("application", a.application_id, "medical_data_quality_viewed", user, assessment_id=a.id)
    db.commit()
    return Page(items=items, total=total, page=page, page_size=page_size)
