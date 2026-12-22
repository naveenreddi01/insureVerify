"""Medical assessments: extraction of test values from an application's processed documents.

Idempotency: an assessment is keyed by ``input_fingerprint`` = SHA-256 over the documents' SHA-256
values, the pipeline version and the underwriting rule version. Submitting identical inputs again
returns the existing assessment; a failed assessment is re-run in place. Test results are upserted
by ``dedupe_key`` (document:page:test_code:occurrence), so a retry never duplicates rows.

Stages: extraction (Phase 2), reference-range validation (Phase 3), data quality (Phase 4) and
applicant identity verification (Phase 5, ``app.services.applicant_identity``; unchanged inputs reuse
the existing identity run).
Every result gets a validation outcome; every FAIL is registered as a ``MedicalValidationFinding``
(one per result, upserted, so retries never duplicate). Data quality records every unreliable or
incomplete item as a ``MedicalDataQualityIssue`` for manual review (also upserted) and sets the
assessment's ``data_quality_status``. None of this is eligibility: nothing here accepts or rejects
an applicant.
"""
from __future__ import annotations

import hashlib
import json
import logging
import uuid
from collections import Counter
from datetime import datetime, timezone
from typing import Any

from fastapi import HTTPException, status
from sqlalchemy import case, func, select
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.medical import data_quality as dq
from app.medical.extraction import ExtractedTest, extract_medical
from app.medical.validation import ValidationInput, validate
from app.models import (
    Application,
    MedicalAssessment,
    MedicalDataQualityIssue,
    MedicalTestResult,
    MedicalValidationFinding,
    User,
)
from app.models.enums import (
    ApplicationStatus,
    DataQualityIssueType,
    Severity,
    DocumentStatus,
    MedicalAssessmentStatus,
    ReviewStatus,
    TestFailureType,
    TestValidationStatus,
)
from app.repositories.claims import AuditRepository
from app.schemas.medical import DataQualitySummary, MedicalAssessmentOut, ValidationSummary

log = logging.getLogger(__name__)

# Part of the input fingerprint: a new pipeline version re-assesses the same documents as a new version.
# 1 = extraction only; 2 = + reference-range validation; 3 = + data quality, unreadable values;
# 4 = + applicant identity verification stage
PIPELINE_VERSION = "medical-pipeline/4"
NO_RULES = "rules:none"  # replaced by the published underwriting rule version (eligibility phase)


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _cut(v: str | None, n: int) -> str | None:
    return None if v is None else v[:n]


def input_fingerprint(document_hashes: list[str], rule_version: str = NO_RULES, requirements_version: int | None = None) -> str:
    payload = json.dumps({"pipeline": PIPELINE_VERSION, "rules": rule_version, "requirements": requirements_version,
                          "documents": sorted(document_hashes)})
    return hashlib.sha256(payload.encode()).hexdigest()


def product_requirements(application: Application) -> dict[str, Any] | None:
    return application.product.medical_requirements if application.product else None


def dedupe_key(t: ExtractedTest) -> str:
    return f"{t.document_id}:{t.page}:{t.test_code}:{t.occurrence}"[:160]


class MedicalService:
    def __init__(self, db: Session):
        self.db = db
        self.audit = AuditRepository(db)

    def get_or_404(self, assessment_id: uuid.UUID) -> MedicalAssessment:
        a = self.db.get(MedicalAssessment, assessment_id)
        if a is None:
            raise HTTPException(status.HTTP_404_NOT_FOUND, "Assessment not found")
        return a

    # ------------------------------------------------------------------ create / run
    def create(self, application: Application, user: User | None) -> tuple[MedicalAssessment, bool]:
        """Returns (assessment, created). ``created`` is False when identical inputs were already assessed."""
        if application.status in (ApplicationStatus.DECIDED, ApplicationStatus.WITHDRAWN):
            raise HTTPException(status.HTTP_409_CONFLICT, "Application is closed")
        docs = list(application.documents)
        pending = [d for d in docs if d.status in (DocumentStatus.UPLOADED, DocumentStatus.PROCESSING)]
        if pending:
            raise HTTPException(status.HTTP_409_CONFLICT,
                                f"{len(pending)} document(s) are still being processed; try again when processing finishes")
        processed = [d for d in docs if d.status == DocumentStatus.PROCESSED]
        if not processed:
            raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, "The application has no processed documents")

        req = product_requirements(application)
        fp = input_fingerprint([d.sha256 for d in processed], requirements_version=req.get("version") if req else None)
        existing = self.db.scalar(select(MedicalAssessment).where(MedicalAssessment.application_id == application.id,
                                                                  MedicalAssessment.input_fingerprint == fp))
        if existing is not None and existing.status != MedicalAssessmentStatus.FAILED:
            return existing, False

        if existing is None:
            version = (self.db.scalar(select(func.max(MedicalAssessment.version))
                                      .where(MedicalAssessment.application_id == application.id)) or 0) + 1
            assessment = MedicalAssessment(application_id=application.id, version=version, input_fingerprint=fp,
                                           triggered_by_id=user.id if user else None, stages={}, extraction={})
            self.db.add(assessment)
            self.db.flush()
            self.audit.log("application", application.id, "medical_assessment_started", user, assessment_id=assessment.id,
                           version=version, documents=len(processed))
        else:  # a failed run with the same inputs is retried in place
            assessment = existing
            assessment.status, assessment.error, assessment.finished_at = MedicalAssessmentStatus.RUNNING, None, None
            assessment.started_at = _now()
            self.audit.log("application", application.id, "medical_assessment_retried", user, assessment_id=assessment.id,
                           version=assessment.version)
        application.status = ApplicationStatus.UNDER_ASSESSMENT
        self.db.commit()

        self.run(assessment, application, processed, user)
        return assessment, True

    def run(self, assessment: MedicalAssessment, application: Application, documents: list, user: User | None) -> None:
        stages: dict[str, Any] = dict(assessment.stages or {})
        stages.pop("validation", None)
        stages.pop("data_quality", None)
        stages.pop("identity", None)
        current = "extraction"
        stages["extraction"] = {"status": "running", "started_at": _now().isoformat()}
        try:
            result = extract_medical([{
                "id": str(d.id), "document_type": d.document_type.value,
                "detected_type": d.detected_type.value if d.detected_type else None,
                "page_texts": d.page_texts or [], "text": d.extracted_text or "", "page_meta": d.page_meta or [],
                "ocr_confidence": d.ocr_confidence, "extracted_fields": d.extracted_fields or {},
                "original_filename": d.original_filename} for d in documents])
            counts = self._persist_tests(assessment, result["tests"])
            assessment.extraction = {
                "pipeline_version": PIPELINE_VERSION,
                "applicant_fields": result["applicant_fields"],
                "ecg": result["ecg"],
                "documents": result["documents"],
            }
            stages["extraction"] |= {"status": "completed", "finished_at": _now().isoformat(), **counts}

            current = "validation"
            stages["validation"] = {"status": "running", "started_at": _now().isoformat()}
            summary = self.validate_results(assessment, application)
            stages["validation"] |= {"status": "completed", "finished_at": _now().isoformat(),
                                     "min_extraction_confidence": get_settings().medical_min_extraction_confidence,
                                     **{k: summary[k] for k in ("total", "passed", "failed", "unable_to_validate", "findings")}}

            current = "data_quality"
            stages["data_quality"] = {"status": "running", "started_at": _now().isoformat()}
            report = self.assess_data_quality(assessment, application, documents)
            stages["data_quality"] |= {"status": "completed", "finished_at": _now().isoformat(),
                                       "data_quality_status": report.status.value, "issues": len(report.issues),
                                       "by_severity": report.by_severity, "by_type": report.by_type,
                                       "min_ocr_confidence": get_settings().medical_min_extraction_confidence,
                                       "requirements": report.requirements}

            current = "identity"
            stages["identity"] = {"status": "running", "started_at": _now().isoformat()}
            from app.services.applicant_identity import ApplicantIdentityService  # avoid an import cycle

            iv, created = ApplicantIdentityService(self.db).verify(application, user, assessment=assessment, commit=False)
            stages["identity"] |= {"status": "completed", "finished_at": _now().isoformat(),
                                   "identity_verification_id": str(iv.id), "version": iv.version,
                                   "outcome": iv.outcome.value if iv.outcome else None, "reused": not created}
            assessment.status = MedicalAssessmentStatus.COMPLETED
            application.status = ApplicationStatus.ASSESSED
        except Exception as exc:  # recorded on the assessment; the same inputs can be retried
            log.exception("Medical assessment %s failed in stage %s", assessment.id, current)
            self.db.rollback()
            assessment = self.db.get(MedicalAssessment, assessment.id)
            stages[current] = {**stages.get(current, {}), "status": "failed", "finished_at": _now().isoformat(),
                               "error": str(exc)[:500]}
            assessment.status, assessment.error = MedicalAssessmentStatus.FAILED, str(exc)[:2000]
        assessment.stages = stages
        assessment.finished_at = _now()
        # Counts only: test values are medical data and are not copied into the audit log.
        self.audit.log("application", application.id, "medical_extraction_finished", user, assessment_id=assessment.id,
                       status=assessment.status, tests=stages["extraction"].get("tests", 0),
                       ecg_entries=stages["extraction"].get("ecg_entries", 0))
        if "validation" in stages:
            v = stages["validation"]
            self.audit.log("application", application.id, "medical_validation_finished", user, assessment_id=assessment.id,
                           status=v.get("status"), passed=v.get("passed", 0), failed=v.get("failed", 0),
                           unable_to_validate=v.get("unable_to_validate", 0), findings=v.get("findings", 0))
        if "data_quality" in stages:
            q = stages["data_quality"]
            self.audit.log("application", application.id, "medical_data_quality_finished", user, assessment_id=assessment.id,
                           status=q.get("status"), data_quality_status=q.get("data_quality_status"),
                           issues=q.get("issues", 0), by_severity=q.get("by_severity", {}))
        self.db.commit()

    # ------------------------------------------------------------------ validation (Phase 3)
    def validate_results(self, assessment: MedicalAssessment, application: Application) -> dict[str, Any]:
        """Validate every result of the assessment and register FAIL findings. Idempotent:
        the outcome columns are recomputed, findings are upserted by test result, and the
        extracted values themselves are never modified here."""
        min_conf = get_settings().medical_min_extraction_confidence
        now = _now()
        rows = self.db.scalars(select(MedicalTestResult).where(MedicalTestResult.assessment_id == assessment.id)
                               .order_by(MedicalTestResult.position)).all()
        for row in rows:
            out = validate(ValidationInput(
                test_name=row.test_name, value=row.value, value_text=row.value_text, unit=row.unit,
                result_type=row.result_type, reference_text=row.reference_text, reference_min=row.reference_min,
                reference_max=row.reference_max, reference_min_inclusive=row.reference_min_inclusive,
                reference_max_inclusive=row.reference_max_inclusive, reference_unit=row.reference_unit,
                confidence=row.extraction_confidence), min_conf)
            row.validation_status, row.failure_type, row.reason = out.status, out.failure_type, out.reason
            row.validation_code, row.validated_at = out.code, now
            if row.review_status in (None, ReviewStatus.NOT_REQUIRED, ReviewStatus.PENDING):
                row.review_status = ReviewStatus.PENDING if out.needs_review else ReviewStatus.NOT_REQUIRED
            self._register_finding(row, application)
        self.db.flush()
        return self.summary(assessment)

    def _register_finding(self, row: MedicalTestResult, application: Application) -> None:
        f = row.finding
        if row.validation_status != TestValidationStatus.FAIL:
            if f is not None and f.review_status == ReviewStatus.PENDING:
                self.db.delete(f)  # outcome changed before anyone reviewed it
                row.finding = None
            return
        if f is None:
            f = MedicalValidationFinding(test_result_id=row.id, application_id=row.application_id,
                                         applicant_id=application.customer_id, assessment_id=row.assessment_id,
                                         review_status=ReviewStatus.PENDING)
            self.db.add(f)
            row.finding = f
        f.document_id, f.page = row.document_id, row.page
        f.test_code, f.test_name = row.test_code, row.test_name
        f.value_text, f.value, f.unit = row.value_text, row.value, row.unit
        f.reference_text, f.reference_min, f.reference_max = row.reference_text, row.reference_min, row.reference_max
        f.validation_status, f.failure_type, f.failure_reason = row.validation_status, row.failure_type, row.reason

    # ------------------------------------------------------------------ data quality (Phase 4)
    def assess_data_quality(self, assessment: MedicalAssessment, application: Application,
                            documents: list) -> dq.QualityReport:
        """Run the data-quality checks and upsert the issues. Reviewed issues are never deleted or reset."""
        notes = {n["document_id"]: n for n in (assessment.extraction or {}).get("documents", [])}
        ecg_by_doc = Counter(e.get("document_id") for e in (assessment.extraction or {}).get("ecg", []))
        docs = []
        for d in documents:
            n = notes.get(str(d.id))
            meta = {m.get("page"): m for m in (d.page_meta or [])}
            docs.append(dq.DocumentInfo(
                id=str(d.id), filename=d.original_filename, medical=n is not None,
                pages=[dq.PageInfo(i, t or "", meta.get(i, {}).get("source"), meta.get(i, {}).get("confidence"))
                       for i, t in enumerate(d.page_texts or [], start=1)],
                unreadable_pages=list((n or {}).get("unreadable_pages", [])),
                non_medical_pages=list((n or {}).get("non_medical_pages", [])),
                tests_found=int((n or {}).get("tests_found", 0)), ecg_entries=ecg_by_doc.get(str(d.id), 0)))
        rows = self.db.scalars(select(MedicalTestResult).where(MedicalTestResult.assessment_id == assessment.id)
                               .order_by(MedicalTestResult.position)).all()
        results = [dq.ResultInfo(key=r.dedupe_key, id=str(r.id), test_code=r.test_code, test_name=r.test_name,
                                 result_type=r.result_type, validation_code=r.validation_code,
                                 document_id=str(r.document_id) if r.document_id else None, page=r.page,
                                 value_text=r.value_text, unit=r.unit, reference_unit=r.reference_unit,
                                 reference_text=r.reference_text, confidence=r.extraction_confidence) for r in rows]
        req = product_requirements(application)
        report = dq.assess(docs, results, min_confidence=get_settings().medical_min_extraction_confidence,
                           required_tests=req.get("required_tests") if req else None,
                           requirements_version=req.get("version") if req else None,
                           requirements_source=req.get("source") if req else None)

        existing = {i.dedupe_key: i for i in self.db.scalars(
            select(MedicalDataQualityIssue).where(MedicalDataQualityIssue.assessment_id == assessment.id)).all()}
        for issue in report.issues:
            row = existing.pop(issue.dedupe_key, None)
            if row is None:
                row = MedicalDataQualityIssue(application_id=application.id, assessment_id=assessment.id,
                                              dedupe_key=issue.dedupe_key, review_status=ReviewStatus.PENDING)
                self.db.add(row)
            row.issue_type, row.severity, row.message, row.details = issue.issue_type, issue.severity, issue.message, issue.details
            row.document_id = uuid.UUID(issue.document_id) if issue.document_id else None
            row.test_result_id = uuid.UUID(issue.test_result_id) if issue.test_result_id else None
            row.page, row.test_code, row.test_name = issue.page, issue.test_code, issue.test_name
        for stale in existing.values():
            if stale.review_status == ReviewStatus.PENDING:  # no longer produced and nobody reviewed it yet
                self.db.delete(stale)
        assessment.data_quality_status = report.status
        self.db.flush()
        return report

    def data_quality_summary(self, a: MedicalAssessment) -> dict[str, Any]:
        rows = self.db.execute(select(MedicalDataQualityIssue.issue_type, MedicalDataQualityIssue.severity,
                                      MedicalDataQualityIssue.review_status, func.count())
                               .where(MedicalDataQualityIssue.assessment_id == a.id)
                               .group_by(MedicalDataQualityIssue.issue_type, MedicalDataQualityIssue.severity,
                                         MedicalDataQualityIssue.review_status)).all()
        by_type: Counter[str] = Counter()
        by_sev: Counter[str] = Counter()
        pending = 0
        for t, sev, review, n in rows:
            by_type[t.value if hasattr(t, "value") else t] += n
            by_sev[sev.value if hasattr(sev, "value") else sev] += n
            pending += n if review == ReviewStatus.PENDING else 0
        stage = (a.stages or {}).get("data_quality", {})
        return {"status": a.data_quality_status, "total_issues": sum(by_type.values()),
                "high": by_sev.get(Severity.HIGH.value, 0), "medium": by_sev.get(Severity.MEDIUM.value, 0),
                "low": by_sev.get(Severity.LOW.value, 0), "pending_review": pending, "by_type": dict(by_type),
                "min_ocr_confidence": stage.get("min_ocr_confidence"), "requirements": stage.get("requirements")}

    def data_quality_issues(self, a: MedicalAssessment, *, issue_type: DataQualityIssueType | None = None,
                            severity: Severity | None = None, review_status: ReviewStatus | None = None,
                            document_id: uuid.UUID | None = None, page: int | None = None,
                            page_no: int = 1, page_size: int = 100) -> tuple[list[MedicalDataQualityIssue], int]:
        stmt = select(MedicalDataQualityIssue).where(MedicalDataQualityIssue.assessment_id == a.id)
        if issue_type:
            stmt = stmt.where(MedicalDataQualityIssue.issue_type == issue_type)
        if severity:
            stmt = stmt.where(MedicalDataQualityIssue.severity == severity)
        if review_status:
            stmt = stmt.where(MedicalDataQualityIssue.review_status == review_status)
        if document_id:
            stmt = stmt.where(MedicalDataQualityIssue.document_id == document_id)
        if page:
            stmt = stmt.where(MedicalDataQualityIssue.page == page)
        total = self.db.scalar(select(func.count()).select_from(stmt.subquery())) or 0
        severity_rank = case({Severity.HIGH: 0, Severity.MEDIUM: 1, Severity.LOW: 2},
                             value=MedicalDataQualityIssue.severity, else_=3)
        stmt = stmt.order_by(severity_rank, MedicalDataQualityIssue.page.is_(None), MedicalDataQualityIssue.page,
                             MedicalDataQualityIssue.dedupe_key)
        rows = self.db.scalars(stmt.offset((page_no - 1) * page_size).limit(page_size)).all()
        return list(rows), total

    def summary(self, a: MedicalAssessment) -> dict[str, Any]:
        rows = self.db.execute(select(MedicalTestResult.validation_status, MedicalTestResult.failure_type,
                                      MedicalTestResult.validation_code, MedicalTestResult.review_status, func.count())
                               .where(MedicalTestResult.assessment_id == a.id)
                               .group_by(MedicalTestResult.validation_status, MedicalTestResult.failure_type,
                                         MedicalTestResult.validation_code, MedicalTestResult.review_status)).all()
        out: dict[str, Any] = {"total": 0, "passed": 0, "failed": 0, "below_range": 0, "above_range": 0,
                               "unable_to_validate": 0, "not_validated": 0, "pending_review": 0, "by_code": {}}
        for st, ft, code, review, n in rows:
            out["total"] += n
            if st == TestValidationStatus.PASS:
                out["passed"] += n
            elif st == TestValidationStatus.FAIL:
                out["failed"] += n
                out["below_range" if ft == TestFailureType.BELOW_REFERENCE_RANGE else "above_range"] += n
            elif st == TestValidationStatus.UNABLE_TO_VALIDATE:
                out["unable_to_validate"] += n
            else:
                out["not_validated"] += n
            if review == ReviewStatus.PENDING:
                out["pending_review"] += n
            if code:
                out["by_code"][code] = out["by_code"].get(code, 0) + n
        out["findings"] = self.db.scalar(select(func.count()).select_from(MedicalValidationFinding)
                                         .where(MedicalValidationFinding.assessment_id == a.id)) or 0
        return out

    def findings(self, a: MedicalAssessment, *, failure_type: TestFailureType | None = None,
                 review_status: ReviewStatus | None = None, page_no: int = 1,
                 page_size: int = 100) -> tuple[list[MedicalValidationFinding], int]:
        stmt = (select(MedicalValidationFinding).join(MedicalTestResult, MedicalValidationFinding.test_result_id == MedicalTestResult.id)
                .where(MedicalValidationFinding.assessment_id == a.id))
        if failure_type:
            stmt = stmt.where(MedicalValidationFinding.failure_type == failure_type)
        if review_status:
            stmt = stmt.where(MedicalValidationFinding.review_status == review_status)
        total = self.db.scalar(select(func.count()).select_from(stmt.subquery())) or 0
        rows = self.db.scalars(stmt.order_by(MedicalTestResult.position).offset((page_no - 1) * page_size).limit(page_size)).all()
        return list(rows), total

    def _persist_tests(self, assessment: MedicalAssessment, tests: list[ExtractedTest]) -> dict[str, int]:
        existing = {r.dedupe_key: r for r in self.db.scalars(
            select(MedicalTestResult).where(MedicalTestResult.assessment_id == assessment.id)).all()}
        for pos, t in enumerate(tests):
            key = dedupe_key(t)
            row = existing.pop(key, None)
            if row is None:
                row = MedicalTestResult(assessment_id=assessment.id, application_id=assessment.application_id, dedupe_key=key)
                self.db.add(row)
            row.document_id = uuid.UUID(t.document_id) if t.document_id else None
            row.position, row.page, row.section = pos, t.page, t.section
            row.test_code, row.test_name = t.test_code[:64], t.test_name[:255]
            row.value_text, row.value, row.unit = _cut(t.value_text, 64), t.value, _cut(t.unit, 32)
            row.result_type, row.notes = t.result_type, list(t.notes)
            row.reference_text, row.reference_unit = _cut(t.reference_text, 128), _cut(t.reference_unit, 32)
            row.reference_min, row.reference_max = t.reference_min, t.reference_max
            row.reference_min_inclusive, row.reference_max_inclusive = t.reference_min_inclusive, t.reference_max_inclusive
            row.source_line, row.extraction_method, row.extraction_confidence = t.source_line, t.method, t.confidence
        for stale in existing.values():  # rows of a partial earlier run that the current inputs no longer produce
            self.db.delete(stale)
        self.db.flush()
        by_section = Counter(t.section for t in tests)
        return {"tests": len(tests), "lab": by_section.get("lab", 0), "vital": by_section.get("vital", 0),
                "derived": by_section.get("derived", 0)}

    # ------------------------------------------------------------------ read
    def to_out(self, a: MedicalAssessment, reused: bool = False) -> MedicalAssessmentOut:
        rows = self.db.execute(select(MedicalTestResult.validation_status, func.count())
                               .where(MedicalTestResult.assessment_id == a.id)
                               .group_by(MedicalTestResult.validation_status)).all()
        counts = {"total": sum(n for _, n in rows)}
        for st, n in rows:
            counts[(st.value if isinstance(st, TestValidationStatus) else st) or "not_validated"] = n
        return MedicalAssessmentOut.model_validate(a).model_copy(update={
            "test_counts": counts, "reused": reused, "validation_summary": ValidationSummary(**self.summary(a)),
            "data_quality": DataQualitySummary(**self.data_quality_summary(a))})

    def test_results(self, a: MedicalAssessment, *, validation_status: TestValidationStatus | None = None,
                     not_validated: bool = False, section: str | None = None, test_code: str | None = None,
                     document_id: uuid.UUID | None = None, page: int | None = None,
                     failure_type: TestFailureType | None = None, validation_code: str | None = None,
                     review_status: ReviewStatus | None = None,
                     page_no: int = 1, page_size: int = 100) -> tuple[list[MedicalTestResult], int]:
        stmt = select(MedicalTestResult).where(MedicalTestResult.assessment_id == a.id)
        if validation_status:
            stmt = stmt.where(MedicalTestResult.validation_status == validation_status)
        if failure_type:
            stmt = stmt.where(MedicalTestResult.failure_type == failure_type)
        if validation_code:
            stmt = stmt.where(MedicalTestResult.validation_code == validation_code)
        if review_status:
            stmt = stmt.where(MedicalTestResult.review_status == review_status)
        if not_validated:
            stmt = stmt.where(MedicalTestResult.validation_status.is_(None))
        if section:
            stmt = stmt.where(MedicalTestResult.section == section)
        if test_code:
            stmt = stmt.where(MedicalTestResult.test_code == test_code)
        if document_id:
            stmt = stmt.where(MedicalTestResult.document_id == document_id)
        if page:
            stmt = stmt.where(MedicalTestResult.page == page)
        total = self.db.scalar(select(func.count()).select_from(stmt.subquery())) or 0
        rows = self.db.scalars(stmt.order_by(MedicalTestResult.position).offset((page_no - 1) * page_size).limit(page_size)).all()
        return list(rows), total
