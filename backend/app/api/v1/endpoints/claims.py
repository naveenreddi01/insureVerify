from __future__ import annotations

import uuid
from datetime import date

from fastapi import APIRouter, BackgroundTasks, Depends, File, Form, HTTPException, Query, UploadFile, status
from fastapi.responses import Response
from sqlalchemy.orm import Session

from app.core.security import Permission, has_permission, require
from app.database.session import get_db
from app.models import ClaimDocument, User
from app.models.enums import IDENTITY_DOCUMENT_TYPES, ClaimStatus, DocumentType, InsuranceCategory, Recommendation
from app.repositories.claims import AuditRepository
from app.schemas.claim import (
    AssessmentOut,
    AuditLogOut,
    ClaimCreate,
    ClaimDetail,
    ClaimListItem,
    ClaimUpdate,
    DecisionCreate,
    DecisionOut,
    DocumentOut,
)
from app.schemas.common import Page
from app.services import documents as doc_service
from app.services.claims import ClaimService
from app.services.storage import get_storage

router = APIRouter(prefix="/claims", tags=["claims"])


@router.get("", response_model=Page[ClaimListItem])
def list_claims(
    q: str | None = Query(default=None, max_length=100),
    category: InsuranceCategory | None = None,
    status_: ClaimStatus | None = Query(default=None, alias="status"),
    recommendation: Recommendation | None = None,
    date_from: date | None = None,
    date_to: date | None = None,
    sort: str = "-created_at",
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=20, ge=1, le=100),
    db: Session = Depends(get_db),
    _: User = Depends(require(Permission.CLAIM_READ)),
):
    rows, total = ClaimService(db).repo.search(q=q, category=category, status=status_, recommendation=recommendation,
                                               date_from=date_from, date_to=date_to, sort=sort, page=page, page_size=page_size)
    items = [ClaimListItem.model_validate(c).model_copy(update={"document_count": n}) for c, n in rows]
    return Page(items=items, total=total, page=page, page_size=page_size)


@router.post("", response_model=ClaimDetail, status_code=status.HTTP_201_CREATED)
def create_claim(data: ClaimCreate, db: Session = Depends(get_db), user: User = Depends(require(Permission.CLAIM_WRITE))):
    svc = ClaimService(db)
    claim = svc.create(data, user)
    return svc.to_detail(svc.get_or_404(claim.id), user)


@router.get("/{claim_id}", response_model=ClaimDetail)
def get_claim(claim_id: uuid.UUID, db: Session = Depends(get_db), user: User = Depends(require(Permission.CLAIM_READ))):
    svc = ClaimService(db)
    return svc.to_detail(svc.get_or_404(claim_id), user)


@router.patch("/{claim_id}", response_model=ClaimDetail)
def update_claim(claim_id: uuid.UUID, data: ClaimUpdate, db: Session = Depends(get_db),
                 user: User = Depends(require(Permission.CLAIM_WRITE))):
    svc = ClaimService(db)
    svc.update(svc.get_or_404(claim_id), data, user)
    return svc.to_detail(svc.get_or_404(claim_id), user)


# ---------------------------------------------------------------- documents
@router.post("/{claim_id}/documents", response_model=DocumentOut, status_code=status.HTTP_201_CREATED)
async def upload_document(
    claim_id: uuid.UUID,
    background: BackgroundTasks,
    file: UploadFile = File(...),
    document_type: DocumentType = Form(...),
    db: Session = Depends(get_db),
    user: User = Depends(require(Permission.DOCUMENT_UPLOAD)),
):
    claim = ClaimService(db).get_or_404(claim_id)
    data = await file.read()
    doc = doc_service.upload_document(db, claim, data=data, filename=file.filename or "document",
                                      declared_type=file.content_type or "", document_type=document_type, user=user)
    background.add_task(doc_service.process_document, doc.id)
    return doc


def _doc_or_404(db: Session, claim_id: uuid.UUID, doc_id: uuid.UUID) -> ClaimDocument:
    doc = db.get(ClaimDocument, doc_id)
    if doc is None or doc.claim_id != claim_id:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Document not found")
    return doc


@router.get("/{claim_id}/documents/{doc_id}/content")
def document_content(claim_id: uuid.UUID, doc_id: uuid.UUID, db: Session = Depends(get_db),
                     user: User = Depends(require(Permission.CLAIM_READ))):
    doc = _doc_or_404(db, claim_id, doc_id)
    if doc.document_type in IDENTITY_DOCUMENT_TYPES or doc.detected_type in IDENTITY_DOCUMENT_TYPES:
        # Identity documents and photographs carry face images and government identifiers.
        if not has_permission(user, Permission.BIOMETRIC_VIEW):
            raise HTTPException(status.HTTP_403_FORBIDDEN, "Identity documents require the biometric:view permission")
        AuditRepository(db).log("claim", claim_id, "identity_document_viewed", user, document_id=doc.id,
                                document_type=doc.document_type)
        db.commit()
    return Response(get_storage().load(doc.storage_key), media_type=doc.content_type,
                    headers={"Content-Disposition": f'inline; filename="{doc.original_filename}"',
                             "X-Content-Type-Options": "nosniff", "Cache-Control": "private, no-store"})


@router.get("/{claim_id}/documents/{doc_id}/text")
def document_text(claim_id: uuid.UUID, doc_id: uuid.UUID, db: Session = Depends(get_db),
                  user: User = Depends(require(Permission.CLAIM_READ))):
    doc = _doc_or_404(db, claim_id, doc_id)
    if doc.document_type in IDENTITY_DOCUMENT_TYPES and not has_permission(user, Permission.BIOMETRIC_VIEW):
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Identity documents require the biometric:view permission")
    return {"text": doc.extracted_text or ""}


@router.post("/{claim_id}/documents/{doc_id}/reprocess", response_model=DocumentOut)
def reprocess_document(claim_id: uuid.UUID, doc_id: uuid.UUID, background: BackgroundTasks, db: Session = Depends(get_db),
                       _: User = Depends(require(Permission.DOCUMENT_UPLOAD))):
    doc = _doc_or_404(db, claim_id, doc_id)
    background.add_task(doc_service.process_document, doc.id)
    return doc


@router.delete("/{claim_id}/documents/{doc_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_document(claim_id: uuid.UUID, doc_id: uuid.UUID, db: Session = Depends(get_db),
                    user: User = Depends(require(Permission.DOCUMENT_UPLOAD))):
    svc = ClaimService(db)
    doc_service.delete_document(db, svc.get_or_404(claim_id), _doc_or_404(db, claim_id, doc_id), user)


# ---------------------------------------------------------------- assessment & decisions
@router.post("/{claim_id}/assessments", response_model=AssessmentOut, status_code=status.HTTP_201_CREATED)
def run_assessment(claim_id: uuid.UUID, db: Session = Depends(get_db), user: User = Depends(require(Permission.ASSESSMENT_RUN))):
    svc = ClaimService(db)
    return svc.run_assessment(svc.get_or_404(claim_id), user)


@router.get("/{claim_id}/assessments", response_model=list[AssessmentOut])
def list_assessments(claim_id: uuid.UUID, db: Session = Depends(get_db), _: User = Depends(require(Permission.CLAIM_READ))):
    return ClaimService(db).get_or_404(claim_id).assessments


@router.post("/{claim_id}/decisions", response_model=DecisionOut, status_code=status.HTTP_201_CREATED)
def decide(claim_id: uuid.UUID, data: DecisionCreate, db: Session = Depends(get_db),
           user: User = Depends(require(Permission.DECISION_MAKE))):
    svc = ClaimService(db)
    return svc.decide(svc.get_or_404(claim_id), data, user)


@router.get("/{claim_id}/audit", response_model=list[AuditLogOut])
def claim_audit(claim_id: uuid.UUID, db: Session = Depends(get_db), _: User = Depends(require(Permission.CLAIM_READ))):
    return AuditRepository(db).for_entity(str(claim_id))
