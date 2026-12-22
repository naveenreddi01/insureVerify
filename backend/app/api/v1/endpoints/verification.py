from __future__ import annotations

import uuid
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, status
from fastapi.responses import Response
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.security import Permission, require
from app.database.session import get_db
from app.models import IdentityVerification, PhotoVerification, User
from app.schemas.customer import IdentityVerificationOut, PhotoReview, PhotoVerificationOut, PhotoVerificationRequest
from app.services import biometrics
from app.services.claims import ClaimService

router = APIRouter(prefix="/claims/{claim_id}", tags=["verification"])


# ---------------------------------------------------------------- identity
@router.post("/identity-verifications", response_model=IdentityVerificationOut, status_code=status.HTTP_201_CREATED)
def run_identity(claim_id: uuid.UUID, db: Session = Depends(get_db), user: User = Depends(require(Permission.ASSESSMENT_RUN))):
    return biometrics.run_identity_verification(db, ClaimService(db).get_or_404(claim_id), user)


@router.get("/identity-verifications/latest", response_model=IdentityVerificationOut | None)
def latest_identity(claim_id: uuid.UUID, db: Session = Depends(get_db), _: User = Depends(require(Permission.CLAIM_READ))):
    return biometrics.latest_identity(db, claim_id)


@router.get("/identity-verifications", response_model=list[IdentityVerificationOut])
def identity_history(claim_id: uuid.UUID, db: Session = Depends(get_db), _: User = Depends(require(Permission.CLAIM_READ))):
    return list(db.scalars(select(IdentityVerification).where(IdentityVerification.claim_id == claim_id)
                           .order_by(IdentityVerification.version.desc())))


# ---------------------------------------------------------------- photo
@router.post("/photo-verifications", response_model=PhotoVerificationOut, status_code=status.HTTP_201_CREATED)
def run_photo(claim_id: uuid.UUID, req: PhotoVerificationRequest, db: Session = Depends(get_db),
              user: User = Depends(require(Permission.BIOMETRIC_REVIEW))):
    pv = biometrics.run_photo_verification(db, ClaimService(db).get_or_404(claim_id), req, user)
    return biometrics.photo_out(pv, user)


@router.get("/photo-verifications", response_model=list[PhotoVerificationOut])
def list_photo(claim_id: uuid.UUID, db: Session = Depends(get_db), user: User = Depends(require(Permission.CLAIM_READ))):
    rows = db.scalars(select(PhotoVerification).where(PhotoVerification.claim_id == claim_id)
                      .order_by(PhotoVerification.created_at.desc()))
    return [biometrics.photo_out(pv, user) for pv in rows]


def _pv(db: Session, claim_id: uuid.UUID, pv_id: uuid.UUID) -> PhotoVerification:
    pv = db.get(PhotoVerification, pv_id)
    if pv is None or pv.claim_id != claim_id:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Photo verification not found")
    return pv


@router.post("/photo-verifications/{pv_id}/review", response_model=PhotoVerificationOut)
def review_photo(claim_id: uuid.UUID, pv_id: uuid.UUID, data: PhotoReview, db: Session = Depends(get_db),
                 user: User = Depends(require(Permission.BIOMETRIC_REVIEW))):
    return biometrics.photo_out(biometrics.review_photo(db, _pv(db, claim_id, pv_id), data, user), user)


@router.get("/photo-verifications/{pv_id}/images/{which}")
def photo_image(claim_id: uuid.UUID, pv_id: uuid.UUID, which: Literal["reference", "photo"], db: Session = Depends(get_db),
                user: User = Depends(require(Permission.BIOMETRIC_VIEW))):
    data = biometrics.load_crop(db, _pv(db, claim_id, pv_id), which, user)
    return Response(data, media_type="image/jpeg",
                    headers={"Cache-Control": "no-store", "X-Content-Type-Options": "nosniff"})
