"""Document upload and processing pipeline (OCR -> classify -> extract -> forensics)."""
from __future__ import annotations

import hashlib
import logging
import uuid

from fastapi import HTTPException, status
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.database.session import SessionLocal
from app.document_processing.classifier import category_hint, detect_document_type
from app.document_processing.field_extraction import extract_fields
from app.document_processing.ocr import IMAGE_TYPES, PDF_TYPES, OCRService
from app.fraud_detection.forensics import analyze_document
from app.models import Application, Claim, ClaimDocument, User
from app.models.enums import FINAL_STATUSES, ApplicationStatus, DocumentStatus, DocumentType
from app.repositories.claims import AuditRepository
from app.services.malware import scan_for_malware
from app.services.storage import get_storage

log = logging.getLogger(__name__)

ALLOWED_TYPES = PDF_TYPES | IMAGE_TYPES | {"text/plain"}
MAGIC = {b"%PDF": "application/pdf", b"\x89PNG": "image/png", b"\xff\xd8\xff": "image/jpeg",
         b"II*\x00": "image/tiff", b"MM\x00*": "image/tiff"}


def sniff_content_type(data: bytes, declared: str) -> str:
    for magic, ctype in MAGIC.items():
        if data.startswith(magic):
            return ctype
    if declared == "text/plain":
        return declared
    raise HTTPException(status.HTTP_415_UNSUPPORTED_MEDIA_TYPE, "Only PDF, JPEG, PNG, TIFF or text files are accepted")


def _validate_file(data: bytes, declared_type: str) -> str:
    s = get_settings()
    if len(data) == 0:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "Empty file")
    if len(data) > s.max_upload_mb * 1024 * 1024:
        raise HTTPException(status.HTTP_413_CONTENT_TOO_LARGE, f"File exceeds {s.max_upload_mb} MB")
    return sniff_content_type(data, declared_type)


def _store(db: Session, *, owner: str, owner_id: uuid.UUID, existing: list[ClaimDocument], data: bytes, filename: str,
           declared_type: str, document_type: DocumentType, user: User, allowed: set[str] | None = None) -> ClaimDocument:
    ctype = _validate_file(data, declared_type)
    if allowed is not None and ctype not in allowed:
        raise HTTPException(status.HTTP_415_UNSUPPORTED_MEDIA_TYPE, "Only PDF, JPEG and PNG files are accepted")
    scan = scan_for_malware(data, filename)
    if scan["status"] == "infected":
        AuditRepository(db).log(owner, owner_id, "document_rejected_malware", user, filename=filename, scanner=scan["scanner"],
                                signature=scan.get("signature"))
        db.commit()
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, "The file was rejected by the malware scanner")

    sha = hashlib.sha256(data).hexdigest()
    if any(d.sha256 == sha for d in existing):
        raise HTTPException(status.HTTP_409_CONFLICT, f"This exact file is already attached to the {owner}")

    doc_id = uuid.uuid4()
    safe_name = "".join(c for c in filename if c.isalnum() or c in "._- ")[:200] or "document"
    key = f"{owner}s/{owner_id}/{doc_id}/{safe_name}"
    get_storage().save(key, data, ctype)

    doc = ClaimDocument(id=doc_id, document_type=document_type, original_filename=filename[:512],
                        storage_key=key, content_type=ctype, size_bytes=len(data), sha256=sha,
                        status=DocumentStatus.UPLOADED, uploaded_by_id=user.id, forensics={"malware_scan": scan},
                        **{f"{owner}_id": owner_id})
    db.add(doc)
    AuditRepository(db).log(owner, owner_id, "document_uploaded", user, document_id=doc_id, filename=filename,
                            document_type=document_type, sha256=sha, malware_scan=scan["status"])
    db.commit()
    return doc


def upload_document(db: Session, claim: Claim, *, data: bytes, filename: str, declared_type: str,
                    document_type: DocumentType, user: User) -> ClaimDocument:
    if claim.status in FINAL_STATUSES:
        raise HTTPException(status.HTTP_409_CONFLICT, "Claim is closed; documents can no longer be added")
    return _store(db, owner="claim", owner_id=claim.id, existing=list(claim.documents), data=data, filename=filename,
                  declared_type=declared_type, document_type=document_type, user=user)


# Applicant uploads: the medical workflow accepts PDF, JPG/JPEG and PNG only.
APPLICATION_TYPES = {"application/pdf", "image/jpeg", "image/png"}


def upload_application_document(db: Session, application: Application, *, data: bytes, filename: str, declared_type: str,
                                document_type: DocumentType, user: User) -> ClaimDocument:
    if application.status in (ApplicationStatus.DECIDED, ApplicationStatus.WITHDRAWN):
        raise HTTPException(status.HTTP_409_CONFLICT, "Application is closed; documents can no longer be added")
    return _store(db, owner="application", owner_id=application.id, existing=list(application.documents), data=data,
                  filename=filename, declared_type=declared_type, document_type=document_type, user=user,
                  allowed=APPLICATION_TYPES)


def delete_application_document(db: Session, application: Application, doc: ClaimDocument, user: User) -> None:
    """Remove an uploaded file from an application. Earlier results (assessment versions, identity
    verifications, findings, data-quality issues) are kept as history; their link to the deleted file is
    cleared here so it works the same on databases that do not enforce ON DELETE SET NULL (SQLite).
    Running the assessment or a verification again creates a new version without the file."""
    from sqlalchemy import update

    from app.models import MedicalDataQualityIssue, MedicalTestResult, MedicalValidationFinding

    if application.status in (ApplicationStatus.DECIDED, ApplicationStatus.WITHDRAWN):
        raise HTTPException(status.HTTP_409_CONFLICT, "Application is closed; documents can no longer be removed")
    if doc.status == DocumentStatus.PROCESSING:
        raise HTTPException(status.HTTP_409_CONFLICT, "The document is still being processed; try again when it has finished")
    for model, col in ((MedicalTestResult, MedicalTestResult.document_id),
                       (MedicalValidationFinding, MedicalValidationFinding.document_id),
                       (MedicalDataQualityIssue, MedicalDataQualityIssue.document_id)):
        db.execute(update(model).where(col == doc.id).values({col.key: None}).execution_options(synchronize_session=False))
    get_storage().delete(doc.storage_key)
    AuditRepository(db).log("application", application.id, "document_deleted", user, document_id=doc.id,
                            filename=doc.original_filename, document_type=doc.document_type)
    db.delete(doc)
    db.commit()
    db.refresh(application)


def set_application_document_type(db: Session, application: Application, doc: ClaimDocument, document_type: DocumentType,
                                  user: User) -> ClaimDocument:
    """Correct the declared type of an uploaded file (e.g. mark a photo as Aadhaar or geo-tagged photograph) without
    uploading it again. The automatically detected type is kept alongside. Audited."""
    if application.status in (ApplicationStatus.DECIDED, ApplicationStatus.WITHDRAWN):
        raise HTTPException(status.HTTP_409_CONFLICT, "Application is closed; documents can no longer be changed")
    old = doc.document_type
    if old != document_type:
        doc.document_type = document_type
        AuditRepository(db).log("application", application.id, "document_type_changed", user, document_id=doc.id,
                                previous=old, new=document_type)
        db.commit()
        db.refresh(doc)
    return doc


def process_document(document_id: uuid.UUID) -> None:
    """Run in a background task with its own session."""
    db = SessionLocal()
    try:
        doc = db.get(ClaimDocument, document_id)
        if doc is None:
            return
        doc.status = DocumentStatus.PROCESSING
        db.commit()
        try:
            data = get_storage().load(doc.storage_key)
            ocr = OCRService().extract(data, doc.content_type)
            detected, score = detect_document_type(ocr.text)
            if detected is None and doc.content_type in IMAGE_TYPES and len(ocr.text.strip()) < 40:
                detected, score = _photo_classification(data, doc.content_type)
            doc.extracted_text = ocr.text
            doc.page_texts = list(ocr.pages)
            # Page-level classification: one PDF often bundles several documents (ID, ECG, lab report).
            doc.page_meta = []
            for m, ptxt in zip(ocr.page_meta, ocr.pages):
                ptype, pscore = detect_document_type(ptxt) if ptxt.strip() else (None, 0.0)
                doc.page_meta.append({**m, "detected_type": ptype.value if ptype and pscore >= 0.34 else None,
                                      "type_confidence": round(pscore, 3) if ptype else None})
            doc.page_count = ocr.page_count
            doc.ocr_provider = ocr.provider
            doc.ocr_confidence = round(ocr.confidence, 3)
            doc.detected_type = detected if score >= 0.34 else None
            doc.classification_confidence = round(score, 3) if detected else None
            doc.category_hint = category_hint(doc.detected_type or doc.document_type, ocr.text)
            doc.extracted_fields = extract_fields(ocr.text, ocr.confidence, ocr.key_values, pages=ocr.pages)
            doc.forensics = {**analyze_document(data, doc.content_type), "ocr_warnings": ocr.warnings,
                             "malware_scan": (doc.forensics or {}).get("malware_scan")}
            doc.status = DocumentStatus.PROCESSED
            doc.processing_error = "; ".join(ocr.warnings) or None
        except Exception as exc:
            log.exception("Processing failed for document %s", document_id)
            doc.status = DocumentStatus.FAILED
            doc.processing_error = str(exc)[:2000]
        owner, owner_id = ("claim", doc.claim_id) if doc.claim_id else ("application", doc.application_id)
        AuditRepository(db).log(owner, owner_id, "document_processed", None, document_id=doc.id,
                                status=doc.status, ocr_provider=doc.ocr_provider, ocr_confidence=doc.ocr_confidence,
                                fields=sorted(doc.extracted_fields or {}))
        db.commit()
    finally:
        db.close()


def delete_document(db: Session, claim: Claim, doc: ClaimDocument, user: User) -> None:
    if claim.status in FINAL_STATUSES:
        raise HTTPException(status.HTTP_409_CONFLICT, "Claim is closed")
    get_storage().delete(doc.storage_key)
    AuditRepository(db).log("claim", claim.id, "document_deleted", user, document_id=doc.id, filename=doc.original_filename)
    db.delete(doc)
    db.commit()


def _photo_classification(data: bytes, content_type: str) -> tuple[DocumentType | None, float]:
    """An image with almost no text and exactly one face is most likely a customer photograph."""
    try:
        from app.verification.photo import get_face_provider, load_candidate_images

        provider = get_face_provider()
        if provider is None:
            return None, 0.0
        faces = [f for _, img in load_candidate_images(data, content_type) for f in provider.detect(img)]
        return (DocumentType.CUSTOMER_PHOTO, 0.6) if len(faces) == 1 else (None, 0.0)
    except Exception as exc:  # classification is best-effort
        log.info("Photo classification skipped: %s", exc)
        return None, 0.0
