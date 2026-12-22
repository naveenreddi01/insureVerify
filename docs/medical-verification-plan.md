# Medical Verification & Eligibility Assessment — Architecture Review and Plan

Status: **Phases 1–4 complete** (phase numbering per the development strategy of 2026-12-22) (see the status table at the end).

## 1. What already exists (reused, not rebuilt)

| Area | Existing component | Reuse for the medical workflow |
|---|---|---|
| Backend layering | FastAPI `api/v1/endpoints` → `services` → `repositories` → SQLAlchemy `models`; Pydantic `schemas`; Alembic (`0001`, `0002`) | Same layering for every new module |
| Auth / RBAC | `core/security.py`: `Permission`, `ROLE_PERMISSIONS`, `require()`, dev header + Entra ID JWT | Add medical/underwriting permissions and an `underwriter` role |
| Audit | `audit_logs` + `AuditRepository.log()` | Every medical read/decision/correction is audited |
| People | `customers` (+ `consents`, masked identifiers, biometric consent) | **Applicant = customer** (add gender; age derived from DOB) |
| Upload & storage | `services/documents.py`: type/size/MIME sniffing, SHA-256 duplicate detection, local/Azure Blob storage | Same upload path for applicant documents |
| OCR | `document_processing/ocr.py`: PyMuPDF text layer, Tesseract, Azure Document Intelligence, per-page text | Medical reports go through the same OCR |
| Classification | `document_processing/classifier.py` keyword scoring + confidence | Add lab report, ECG, medical examination report, photo types |
| Field extraction | `field_extraction.py` with page references, confidence, Aadhaar masking | Applicant fields; new **lab-test table parser** alongside it |
| Forensics | `document_processing/forensics.py` (metadata, incremental saves, producer anomalies) | Basis of the document-authenticity agent |
| Identity | `verification/identity.py` (`IdentityVerifier`: name/DOB/ID-number matching, spelling variants, page refs) | Extended with gender and age consistency; outcome mapped to MATCH / PARTIAL_MATCH / … |
| Photo | `verification/photo.py` (YuNet + SFace, quality, thresholds, consent, retention, no embeddings stored) | Reused as is |
| Orchestration | `workflows/claim_verification.py` LangGraph `StateGraph` + sequential fallback | Pattern for a second graph `workflows/medical_assessment.py` |
| LLM | `llm/` provider abstraction (Groq/OpenAI/Azure/none) with grounding guardrails | **Not used on medical data by default** (see §6) |
| Frontend | Next.js 15, shell + nav, primitives, TanStack Query hooks, typed API client, document panel | New "Underwriting" section reusing these |

Gaps found: documents can only attach to a **claim** (`claim_documents.claim_id` is NOT NULL); identity/photo verification rows are keyed by `claim_id`; there is no product/rules model, no lab-value extraction and no per-stage execution log.

Unfinished from the previous request: the customer / policy / identity / photo **frontend** screens. Their API and hooks are written. The screens are folded into Phase 7 below, where they double as the applicant screens.

## 2. Domain model decisions

* **Applicant** → existing `customers` table (+ `gender`). Age is always derived from date of birth; ages printed on documents are compared with it.
* **Application** (new, `applications`) = one underwriting case: customer, insurance product, optional policy number, reference `APP-YYYY-NNNNNN`, optional link to a claim. Documents, assessments and decisions hang off it.
* **Documents**: `claim_documents` is generalised (`claim_id` nullable, new `application_id`, CHECK exactly one set). Upload, OCR, classification, forensics and duplicate detection are reused unchanged. The table name is kept to avoid breaking the claims module; the API calls them "documents".
* **Identity / photo verifications**: add nullable `application_id` (CHECK one of claim/application).

New tables (spec names; one table per spec entity unless noted):

| Table | Purpose / key constraints |
|---|---|
| `insurance_products` | code, name, category, active |
| `underwriting_rules` | rule-set header per product |
| `underwriting_rule_versions` | immutable versioned JSON rule set; `status` draft/published/retired; one published version per product (partial unique index) |
| `applications` | see above; index on (customer_id), unique reference |
| `medical_assessments` | application, version, status, `input_fingerprint` (documents' SHA-256 + rule version) for idempotency, stage status JSON, started/finished |
| `medical_test_results` | test code/name, value (Decimal) + raw text, unit, reference min/max + raw range text, source document + page, extraction confidence, `validation_status` PASS/FAIL/UNABLE_TO_VALIDATE, failure type, reason, validated_at. **Unique (assessment_id, document_id, page, test_code)** |
| `medical_validation_findings` | one per FAIL result; **unique (test_result_id)**; review status, reviewer, comments |
| `medical_findings` | analysis-level findings (ECG needs clinical correlation, missing tests, several abnormal values, incomplete report) |
| `medical_value_corrections` | append-only correction history; the original extracted value is never overwritten |
| `document_authenticity_checks` | per document per assessment: completeness, pages, duplicates, readability, metadata, QR/signature presence, issuer verification, result |
| `eligibility_assessments` | final result JSON (shape of spec §5), rule version used |
| `underwriting_decisions` | human decision, reason, requested tests/documents, decided_by, four-eyes |
| `assessment_execution_logs` | per node: status, started_at, finished_at, error, summary |

## 3. Deterministic logic (no LLM decisions)

**Reference-range validation** (pure Python, `medical/reference_ranges.py`):

* PASS when `min <= value <= max`. FAIL BELOW when `value < min`; FAIL ABOVE when `value > max`. Boundaries are inclusive.
* One-sided ranges printed on reports (`< 200`, `> 40`, `Up to 1.2`) validate against the printed bound only. The other side is recorded as "not stated", never assumed.
* UNABLE_TO_VALIDATE in these cases:
  * the value or the range is missing;
  * the value is not numeric (e.g. "Reactive");
  * OCR confidence is below the threshold;
  * the unit of the value and of the range differ after spelling normalisation only (`mg/dl` = `mg/dL`). There are no unit conversions unless a conversion is explicitly configured.
* Decimal arithmetic avoids float boundary errors.

**Medical analysis** lists in-range, below-range and above-range values. It also flags missing expected tests for the product, several abnormal values, and ECG text. Abnormal or borderline ECG wording becomes "requires clinical correlation"; "within normal limits" or "normal sinus rhythm" is not flagged. **No diagnosis** is produced.

**Eligibility** is a rule-set interpreter over a small JSON DSL. Supported rule types:
* age band;
* required tests or documents;
* a test-result condition ("if HbA1c FAIL ABOVE → ADDITIONAL_TESTS_REQUIRED or MEDICAL_REVIEW_REQUIRED");
* ECG review;
* identity or document status gates.

Rules come only from a **published rule version** for the product. Without one, the result is `INSUFFICIENT_RULES`. Universal clinical thresholds are never used as eligibility rules. The seeded demo product carries a rule set explicitly labelled *synthetic demo – not real underwriting guidance*. A second demo product has no rules, which shows `INSUFFICIENT_RULES`.

Abnormal results can lead at most to MEDICAL_REVIEW_REQUIRED or ADDITIONAL_TESTS_REQUIRED. **Only a configured rule can produce NOT_ELIGIBLE_UNDER_CONFIGURED_RULES, and even then the final decision is a human underwriter's.**

**Identity outcome mapping** (existing verifier statuses → spec outcomes):

| Verifier status | Spec outcome | Manual review |
|---|---|---|
| verified | MATCH | no |
| verified_with_variations | PARTIAL_MATCH | no |
| mismatch | MISMATCH | yes (`MANUAL_REVIEW_REQUIRED` routing) |
| insufficient | UNABLE_TO_VERIFY | — |

**Document authenticity results:**
* `VERIFIED` only when an issuer-verification adapter actually confirmed the document. None is configured, so automated checks top out at `UNVERIFIED` ("technical checks passed; issuer not verified").
* `SUSPICIOUS` when forensic signals or inconsistent details are present.
* `MANUAL_REVIEW_REQUIRED` when a page is unreadable or missing.
* QR codes and digital signatures are **detected and reported**. They are not claimed as validated unless the payload or signature is actually verified.

## 4. Orchestration (LangGraph, `workflows/medical_assessment.py`)

```
applicant_validation → document_classification → medical_extraction
      ├─► identity_verification → photo_verification → document_authenticity ─┐
      └─► reference_range_validation → register_findings ─────────────────────┤
                                                                               ▼
                    medical_analysis → underwriting_rules → final_eligibility → human_review_routing
```

* Real fan-out and fan-in. List state keys use reducers so the two branches merge safely.
* Each node writes an `assessment_execution_logs` row (status, timestamps, error, summary). A failed node is recorded and the workflow continues to a `MANUAL_REVIEW_REQUIRED` outcome instead of crashing.
* A sequential fallback is used if LangGraph is unavailable, as in the claims workflow.
* **Trigger:** when all documents on an application are processed and one of them is a medical examination report, an assessment starts automatically. It can also be started manually (`POST /medical/assessments`).
* **Idempotency:** the same documents plus the same rule version give the same `input_fingerprint`, and the existing assessment is returned. Unique constraints also prevent duplicate results or findings on retry.

## 5. API (spec §8, existing conventions)

New endpoints:
* `POST /api/v1/applicants`, which creates a customer plus an application.
* `GET /applicants`, `GET /applicants/{id}`.
* `POST /medical/documents/upload`.
* `POST /medical/assessments`, `GET /medical/assessments/{id}`.
* Sub-resources of an assessment: `test-results` (filters and pagination), `findings`, `eligibility`, `review`, `decision`, `execution-logs`.
* Products and rule versions.

Correction API: `POST /medical/test-results/{id}/corrections`.

## 6. Security and privacy

* **New permissions:** `medical:read`, `medical:review`, `underwriting:decide`, `rules:manage`.
* **New role:** `underwriter`. The roles that get medical access are admin, underwriter and claims officer (read and review). Investigators can read. Auditors see the audit trail only, and viewers have no medical access.
* **Masking:** Aadhaar is masked and fingerprinted, as already done. Medical values are returned only to users with `medical:read`.
* **Encryption at rest:**
  * Optional application-level encryption of stored files (AES-GCM, key from environment or Key Vault): `STORAGE_ENCRYPTION_KEY`.
  * PostgreSQL / Azure Blob server-side encryption is a deployment setting and is documented.
  * **In transit:** TLS at the reverse proxy or Azure Front Door, documented.
* **Malware scanning:**
  * `MALWARE_SCANNER=clamav|none` with a ClamAV (clamd) adapter.
  * With `none` (development), documents are marked *not scanned*. They are never marked *clean* without a scan.
* **Retention:** `MEDICAL_RETENTION_DAYS` plus a purge command, mirroring the biometric purge.
* **External LLM:** no medical or identity data goes to an external LLM. `MEDICAL_LLM_ALLOWED=false` by default; enabling it is an explicit, documented decision that requires contractual safeguards. All PASS/FAIL and eligibility logic is deterministic in any case.

## 7. Phases

Development strategy of 2026-12-22: Stage 1 completes and tests the medical pipeline as independent services;
Stage 2 integrates them into LangGraph (nodes call the tested services, no duplicated logic); Stage 3 connects
them to the claims workflow. One phase at a time, each stopping for confirmation.

| Phase | Scope | Tests |
|---|---|---|
| 2 | Migration `0003`: applications, products, generalised documents, medical tables; synthetic medical PDF; lab parser and medical extraction with persistence and page references | parser and persistence tests |
| 3 | Reference-range validator; PASS/FAIL/UNABLE persistence; finding registration; idempotency | spec cases 1–8, 19 |
| 4 | Medical data quality: OCR confidence, unreadable values and pages, incompatible units, incomplete reports, missing (required) results, source references, routing to manual review | spec cases 7–9, 14 |
| 5 | Applicant identity verification (registration vs medical reports vs ID documents): MATCH / PARTIAL_MATCH / MISMATCH / UNABLE_TO_VERIFY / MANUAL_REVIEW_REQUIRED with evidence | spec cases 10–12 |
| 6 | Applicant photo verification APIs and UI on the existing consent-based biometric services | spec case 13 |
| 7 | Document authenticity: missing pages, duplicates, consistency, metadata, QR / signatures, issuer verification where available | authenticity tests |
| 8 | Medical analysis: abnormal values, ECG observations requiring clinical correlation, missing information, additional tests only from configured requirements | spec cases 15–16 |
| 9 | Insurance eligibility engine: versioned rules per product, 8 statuses, `INSUFFICIENT_RULES` | spec case 17 |
| 10 | Medical verification frontend (dashboard, details, upload, PDF viewer, extracted data, validation table, findings, identity, photo, authenticity, analysis, eligibility) | Vitest + Playwright |
| 11 | Underwriter review: comments, requests for tests and documents, escalation, decisions with reasons, correction history, audit | spec case 18 |
| 12 | Medical pipeline testing end to end on synthetic documents, independent of LangGraph | spec case 20, full list |
| Stage 2 | LangGraph: typed state, conditional routing, parallel branches, retries, checkpoints, idempotency, execution logs, human-in-the-loop | workflow tests |
| Stage 3 | Claims workflow integration (policy coverage, claim verification, fraud indicators, human decision routing) | claims tests |

## 8. Phase status

| Phase | Status |
|---|---|
| 1 — Inspection & plan | Done |
| 2 — Applicants, documents, medical extraction & persistence | Done: migration 0003, `/applicants`, `/medical/documents/upload`, `/medical/assessments` (+ `/test-results`), synthetic combined medical PDF; 56 new tests (131 backend tests pass) |
| 3 — Reference-range validation & findings | Done: migration 0004, `app/medical/validation.py`, `/validation-summary`, `/findings`, new test-result filters, applicant and results screens; 32 new backend tests (167 pass), 6 new frontend tests (22 pass) |
| 4 — Medical data quality | Done: migration 0005, `app/medical/data_quality.py`, `data_quality` assessment stage, `/data-quality`, `/data-quality/issues`, `PUT /insurance-products/{code}/medical-requirements`, unreadable-value extraction, data-quality panel, `synthetic_lab_report_incomplete.pdf`; 47 new backend tests (214 pass), 3 new frontend tests (25 pass) |
| 5 — Applicant identity verification | Done: migration 0006 (`identity_verifications` reused for applicants), `app/verification/applicant_identity.py`, `app/services/applicant_identity.py`, `identity` assessment stage (`medical-pipeline/4`), `/applicants/{id}/identity-verifications` (run, history, latest, detail, comparisons, discrepancies), identity section on `/applicants/[id]`; 42 new backend tests (256 pass), 2 new frontend tests (27 pass) |
| 6 — Applicant photo verification | Built, then **removed at the user's request** (2026-12-23), together with the later Aadhaar vs geo-tagged photograph comparison: migrations 0007/0008 rolled back, code, tests and screens deleted. The claims photo verification is unchanged. Kept from that work: delete and re-type applicant documents (`DELETE` / `PATCH /applicants/{id}/documents/{doc}`, "Upload as"), and local Tesseract OCR detection (`TESSERACT_CMD`) |
| 6–12, Stages 2–3 | Not started |

### Phase 2 notes

- Parser verified locally against two real insurer medical packs supplied by the user (not stored in the
  repository). It handles column tables rebuilt from the PDF text layer (`layout_text`), category reference
  intervals ("Desirable : <200"), `>/=`, exponent units (`10^3/uL`), range-valued and qualitative results, and
  ignores interpretation tables, age tables and explanatory prose.
- In those packs the medical-examination form, ID cards and photographs are scanned images. Without an OCR engine
  they yield no text: height, weight, blood pressure and identity details from those pages are unavailable until
  Tesseract or Azure Document Intelligence is configured.
- Test results are stored with `validation_status = NULL` until the Phase 3 validator runs.

### Phase 3 notes

- `validate()` is pure, deterministic Python using `Decimal`; no LLM. Order of checks: missing value → low
  extraction confidence → qualitative → missing reference → unit compatibility → range/bound result → numeric
  comparison honouring inclusive/exclusive bounds.
- Outcomes: `PASS`; `FAIL` with `BELOW_REFERENCE_RANGE` / `ABOVE_REFERENCE_RANGE`; `UNABLE_TO_VALIDATE` with a
  `validation_code` (`MISSING_VALUE`, `MISSING_REFERENCE`, `LOW_CONFIDENCE`, `UNIT_MISMATCH`, `NON_NUMERIC`,
  `QUALITATIVE_REVIEW`). No unit conversion is attempted: incompatible units are never compared.
- Every FAIL gets one row in `medical_validation_findings` (unique on `test_result_id`) with the value, interval,
  reason, source document, page and `review_status = pending`. PASS rows are persisted with
  `review_status = not_required`; UNABLE rows are `pending`.
- Re-validation never duplicates rows or findings and never touches the extracted value. A reviewer's review
  status is not overwritten; a finding that a reviewer has already handled is never deleted.
- Rows that name a test but print no value ("---", "Pending", empty) are now stored as `result_type = missing`
  and become `UNABLE_TO_VALIDATE / MISSING_VALUE`. Headings and interpretation rows are still ignored.
- `PIPELINE_VERSION` is now `medical-pipeline/2`, so re-running an assessment created before Phase 3 creates a
  new, validated version rather than returning the old unvalidated one.
- Validation is not eligibility: a FAIL only creates a finding for review. Nothing rejects an applicant.
- Part of Phase 7 was brought forward so results can be reviewed: applicants list and registration,
  applicant detail with upload and assessment runs, and the test-results table with summary cards and filters.

### Phase 4 notes

- `app/medical/data_quality.py` is a pure function over documents, page metadata and validated results. The
  service persists its output as `medical_data_quality_issues` (upserted by dedupe key) and sets
  `medical_assessments.data_quality_status` (`ACCEPTABLE` / `MANUAL_REVIEW_REQUIRED` / `INSUFFICIENT_DATA`).
- Result-level issues come from the Phase 3 validation causes, so validation and data quality never disagree.
  Every UNABLE_TO_VALIDATE result has exactly one linked issue.
- Incomplete reports are detected from printed page numbering only. Reports without numbering are not
  flagged, and no "expected layout" is assumed.
- Missing tests are reported only against a requirement list that an authorised user (`rules:manage`) has
  configured for the product, with its source. No seeded product has one. In Phase 9 the list can move into the
  versioned underwriting rules; the requirements version already takes part in the assessment fingerprint.
- Unreadable values (`1O.4`) are stored as printed, with `value = NULL`, and are never corrected. Digit-grouped
  numbers (`1,50,000`) are now read correctly in values and reference intervals.
- Checked locally on the two real packs (counts only): extraction and validation counts unchanged; the only
  issues are the scanned (unreadable) pages and the tests printed without a reference interval.

### Phase 5 notes

- **Reuse, not duplication.** The claims identity code supplies the field extractor, `match_names`, `match_dob`, the Aadhaar/PAN validators and the number fingerprint. The applicant verifier only adds:
  - per-page source attribution (identity document, medical report, laboratory report);
  - registration as the reference;
  - the five outcomes and evidence rows.
- **Same table.** Applicant runs are `identity_verifications` rows owned by an application instead of a claim (CHECK constraint), so claims identity behaviour and data are untouched.
- **Precedence of the overall outcome:**
  1. MISMATCH;
  2. MANUAL_REVIEW_REQUIRED;
  3. UNABLE_TO_VERIFY, when required evidence is missing or the name is not confirmed on any document;
  4. PARTIAL_MATCH;
  5. MATCH.

  None of these changes the application status or decides eligibility.
- **OCR uncertainty.** Reads below `EXTRACTION_MIN_CONFIDENCE` become UNABLE_TO_VERIFY rows, never mismatches.
- **False reads from prose.** The real packs exposed a false read: a "patient name" label inside printed terms produced a sentence as a name. Name reads must now come from a labelled field, have 1–6 words, and contain no digits, "/" or "@".
- **Idempotency.** The fingerprint covers:
  - verifier version;
  - document hashes;
  - confidence threshold;
  - the registration snapshot (name, DOB, gender, address, declared age, policy holder, identifier fingerprints).

  Changing any of them creates a new version; earlier versions are kept.
- **Not in this phase:**
  - reviewer confirmation or override of identity results (Phase 11);
  - OCR of photographed ID cards (needs Tesseract / Azure);
  - verification with the issuing authority (format checks only).
