# InsureVerify AI — Implementation Status

What is implemented and working in the repository **as of 2026-12-22**, how it fits together, and
what is not built yet. Everything listed as implemented has automated tests; per-scenario test
evidence is in [scenario-coverage.md](scenario-coverage.md). The forward plan is in
[medical-verification-plan.md](medical-verification-plan.md).

**Test status:** backend 258 passed · frontend unit 28 passed · TypeScript type-check clean.
**Database revision:** `0006`.

**Development strategy** (from 2026-12-22): Stage 1 completes and tests the medical verification pipeline as independent
services (Phases 3–12); Stage 2 integrates those services into LangGraph; Stage 3 connects them to the claims workflow.
**Progress:** Phases 3, 4 and 5 done. Applicant face verification (Phase 6) and the Aadhaar vs geo-photo comparison were built and then removed at the user's request (2026-12-23); the claims photo verification is unchanged. Next: Phase 7 (document authenticity), on confirmation.

---

## 1. Principles applied throughout

- **AI recommends; people decide.** No code path approves, rejects or declares an applicant ineligible on its own. Final claim decisions require an authorised claims officer (four-eyes rule on own claims).
- **Deterministic logic for decisions.** Policy checks, identity matching, recommendations and medical extraction are rule-based Python. The LLM (Groq by default, optional) only enriches extracted fields and writes the narrative summary for claims. It is never used for medical data (`MEDICAL_LLM_ALLOWED=false`).
- **Nothing invented.** Missing values, reference ranges and policy conditions stay missing. A low-confidence OCR read is a data-quality issue, never a mismatch or fraud.
- **Never "fraudulent".** Forensic and consistency checks produce *indicators* for human review.
- **Privacy by default.** Identifiers are stored masked plus a hash. Biometric processing requires recorded consent and has a retention limit. Medical values are never copied into the audit log.

---

## 2. Architecture

| Layer | Technology | Location |
|---|---|---|
| Frontend | Next.js 15 (App Router), React 19, TanStack Query, react-hook-form + zod, Tailwind | `frontend/` |
| API | FastAPI, Pydantic v2 | `backend/app/api/v1/endpoints/` |
| Services | Business logic per domain | `backend/app/services/` |
| Persistence | SQLAlchemy 2, Alembic (SQLite locally, PostgreSQL in Docker/Azure) | `backend/app/models/`, `backend/migrations/` |
| Workflow | LangGraph (sequential fallback if unavailable) | `backend/app/workflows/claim_verification.py` |
| Documents | PyMuPDF text layer + layout reconstruction, Tesseract or Azure Document Intelligence for images | `backend/app/document_processing/` |
| Auth | Dev user switcher (`AUTH_MODE=dev`) or Microsoft Entra ID with app roles | `backend/app/core/security.py` |
| Storage | Local disk or Azure Blob | `backend/app/services/storage.py` |

---

## 3. Implemented modules

### 3.1 Claims verification (original scope)

- **Claim registration and editing** for six categories: health, vehicle, life, travel, property, other. Category-specific detail fields are included.
- **Document upload and processing.** Uploads are type-sniffed (PDF/JPEG/PNG/TIFF/text), size-limited (25 MB), duplicate-checked by SHA-256 and malware-scanned. Processing runs in the background: OCR, document classification (31 document types), field extraction with confidence and page reference, and forensic heuristics such as editing-software metadata or a corrupt structure.
- **LangGraph workflow:**
  `intake → extraction → cross_validation → fraud_screening → policy → risk → decide → narrate`.
  A claim with no documents takes a short path to `policy`.
  - **Cross-validation** compares names, dates, amounts and identifiers across documents. It tolerates formatting differences.
  - **Policy engine** (`policy_engine/engine.py`) checks the policy against its `terms`: policy found, active, premium paid, within period, sum insured, reporting window, waiting periods (accidents exempt), condition-specific waiting periods, exclusions, co-pay, vehicle registration, suicide exclusion, contestability, nominee, trip dates and covered perils.
  - **Required documents** per category and cause are listed as missing documents.
  - **Recommendation** is one of: recommended for approval, recommended for rejection (only with a cited policy ground), manual investigation required, or additional documents required. Each comes with a risk score, confidence and payable amount.
- **Decisions.** Only users with `decision:make` can decide. A decision on a claim you registered yourself is blocked (four-eyes). A reason is mandatory, and overriding the AI recommendation needs explicit acknowledgement.
- **Audit trail** for every action, with per-claim timeline and global audit log.
- **Dashboard** with KPIs and claim lists, filterable by category and status.

### 3.2 Policies

- `POST /policies` creates a policy:
  - the number is stored in upper case and must be unique;
  - end date must be after start date;
  - sum insured must be above 0;
  - an optional link to a customer;
  - structured `terms`.
- `GET /policies` provides search by number or holder, plus category and customer filters.
- **UI:** policy list with cover status (in force, expired, not started, premium due, inactive). The creation form includes:
  - number suggestion and a live duplicate warning;
  - customer search to link the holder;
  - category-specific term fields limited to the keys the policy engine reads;
  - a live preview of the terms JSON.

  After creation, **Register a claim on this policy** opens the claim form with the number and category already filled in.
- Not implemented: editing or deleting policies.

### 3.3 Customers, identity and photo verification (Phase 1 of the identity requirements)

- **Customers** carry a customer number (CUS-YYYY-NNNNNN), demographics and gender. Aadhaar/PAN are validated (Aadhaar Verhoeff checksum, PAN structure) and stored **masked plus a SHA-256 fingerprint only**, labelled `verification_level: format_only`. That label means an automated format check, not verification with the issuing authority.
- **Consent records** have a purpose, method and notice version. Only one active consent is allowed per purpose. Withdrawing biometric consent erases stored face images immediately.
- **Identity verification** compares the customer record and all identity-bearing documents:
  - name matching tolerates initials, reordering and spelling variants, and catches genuinely different names;
  - date-of-birth matching detects day/month swaps;
  - identifiers are compared across documents;
  - expired documents are flagged;
  - page references are kept.

  Outcomes: verified, verified with variations, unverified (low confidence), mismatch or insufficient.
- **Photo verification** uses OpenCV YuNet for face detection and SFace for comparison:
  - it runs only with active consent and the `biometric:view`/`biometric:review` permissions;
  - outcomes are threshold bands, never "proof of identity"; low detection confidence forces review;
  - face embeddings are never stored, and API output contains no pixels;
  - review requires a second person;
  - images are purged after `BIOMETRIC_RETENTION_DAYS` (30) and every image access is audited.
- **UI status:** API client, hooks and labels exist. **The screens are not built yet.**

### 3.4 Medical verification — Phases 1 and 2

- **Applicants and applications.** An applicant is a customer. An application (APP-YYYY-NNNNNN) ties the applicant to an insurance product and, optionally, a policy or claim. Registration either creates the customer or links an existing one. It validates the product, and checks the policy's category and owner.
- **Insurance products:** `TERM-LIFE-DEMO` and `HEALTH-DEMO`, both synthetic and labelled as demo products. No underwriting rules exist yet.
- **Applicant document upload:**
  - up to 10 files per request; PDF, JPEG or PNG only; size-checked;
  - malware-scan status is recorded: `not_scanned` without a scanner, never "clean", and infected files are rejected;
  - background processing with **page-level classification**, because one insurer medical pack bundles photo, ID, ECG, examination form and lab report in a single PDF.
- **Medical extraction** (`app/medical/extraction.py`) is deterministic, with no LLM:
  - It rebuilds lab-table rows from the PDF text layer by column position. Every result keeps the test name, value, unit, the reference interval exactly as printed (with inclusive/exclusive bounds), page, source line, confidence and notes.
  - **Category reference ranges** such as "Desirable : <200 / Borderline: 200-239": only the desirable/optimal/normal band is used, and a note records this. `>/=` is read as `>=`. Exponent units such as `10^3/uL` are supported.
  - **Non-numeric results:** qualitative ("Negative", "Non Reactive"), range-valued ("1-2 /HPF") and bound ("<5.7") results are stored with no numeric value and an explaining note.
  - **Ignored text:** interpretation tables, eGFR age tables, explanatory prose and administrative header rows.
  - **Known tests** are mapped across spellings: creatinine, eGFR, HbA1c, fasting glucose (random glucose is kept separate), cholesterol panel and haemoglobin.
  - **Vitals** (height, weight, BP, pulse) are read when present. BMI is calculated only from metric units and given no reference range.
  - **ECG:** measurements (rates, QRS, QT, QTc, PR and axes) and the printed interpretation line are read; disclaimers are excluded.
  - **Pages not parsed:** pages without text are reported as `unreadable_pages`, and ID pages inside a medical PDF are reported as `non_medical_pages` and skipped.
- **Medical assessments:**
  - **Idempotent.** A fingerprint over document hashes, pipeline version and rule version means identical inputs return the existing assessment (HTTP 200).
  - **Retries in place.** A failed run is retried in place, and test results are upserted on a dedupe key, so retries never duplicate rows.
  - **Versioned.** New documents create a new version.
  - **Recorded per stage.** Stage status and timings are kept.
- **Access control:**
  - medical results, page text and original files require `medical:read`; claims analysts and viewers are refused;
  - files containing ID pages additionally require `biometric:view`;
  - every view is audited, with counts only and no medical values.
- **Verified against real documents.** The parser was tested locally on two real insurer medical packs supplied by the user, which were not stored or committed. Automated tests use `sample_documents/synthetic_medical_combined.pdf`, a fictitious replica of that structure.

### 3.5 Medical verification — Phase 3: reference-range validation

- **Validator** (`app/medical/validation.py`): deterministic Python using `Decimal`, no LLM. Each extracted result gets one outcome:

  | Status | Cause (`validation_code`) | Example reason |
  |---|---|---|
  | `PASS` | within range, matching qualitative result, range result inside the interval | "Current value is within the supplied reference interval." |
  | `FAIL` / `BELOW_REFERENCE_RANGE` | value under the lower limit | "Current value 0.1 mg/dL is below the lower reference limit of 0.2 mg/dL." |
  | `FAIL` / `ABOVE_REFERENCE_RANGE` | value over the upper limit, or equal to an exclusive limit | "Current value 1.5 mg/dL exceeds the upper reference limit of 1.2 mg/dL." |
  | `UNABLE_TO_VALIDATE` | `MISSING_VALUE`, `UNREADABLE_VALUE`, `MISSING_REFERENCE`, `UNUSABLE_REFERENCE`, `LOW_CONFIDENCE`, `UNIT_MISMATCH`, `NON_NUMERIC`, `QUALITATIVE_REVIEW` | "Current test value is missing from the submitted report." |

  Inclusive and exclusive bounds are respected. Category ranges use the desirable band and keep the printed note. Units are never converted, and no range is ever invented.
- **Missing values.** A row that names a test but prints no value ("---", "Pending", blank) is stored as a `missing` result and becomes UNABLE_TO_VALIDATE. Headings and interpretation rows still produce no rows.
- **Findings.** Every FAIL creates one persisted row in `medical_validation_findings`: applicant, application, assessment, test result, test, value, unit, interval, status, failure type, reason, source document, page, review status (`pending`) and timestamps. PASS results are persisted with review status `not_required`.
- **Idempotent.** Re-validation never duplicates results or findings, never changes the extracted value, and never overwrites a reviewer's review status.
- **Not eligibility.** A FAIL creates a finding for review only. Nothing rejects or declines an applicant.
- **Assessment summary:** total, passed, failed (below / above), unable to validate, pending review, counts by cause and findings. The validation stage and an audit entry (counts only) are recorded on each run.
- **UI:**
  - `/applicants` lists applicants and registers new ones.
  - `/applicants/[id]` handles document upload with processing status, and lets you run an assessment and see its versions.
  - `/medical/assessments/[id]` shows the results table (Test, Current value, Reference range, Unit, Status, Reason, Source with page). Rows are green for PASS, red for FAIL and amber for UNABLE. It has summary cards (Total, Passed, Failed, Unable to validate, Pending review), filters (all, pass, fail, below, above, unable, pending review), expandable row details and the ECG interpretation.
- **Not yet:** reviewer actions on findings and correction history (Phase 11).

### 3.6 Medical verification — Phase 4: data quality

- **Checker** (`app/medical/data_quality.py`): deterministic, no LLM. It runs as the `data_quality` stage after validation and records every item that cannot be relied on as read:

  | Issue | Severity | Raised when |
  |---|---|---|
  | `NO_MEDICAL_DOCUMENT` | high | no processed document is a medical report |
  | `NO_RESULTS_EXTRACTED` | medium | a medical document yields no test result and no ECG finding |
  | `UNREADABLE_PAGE` | medium | a page of a medical document has no readable text (scanned form, photograph) |
  | `LOW_OCR_CONFIDENCE_PAGE` | medium | an OCR-read page is below `MEDICAL_MIN_EXTRACTION_CONFIDENCE` (0.6); text-layer pages are exempt |
  | `INCOMPLETE_REPORT` | medium | printed page numbering ("Page 1 of 3", "Page 3 of 3") shows pages that are not present; several reports bundled in one PDF are checked separately |
  | `REQUIRED_TEST_MISSING` | medium | a test in the product's **configured** requirement list is absent |
  | `UNREADABLE_VALUE` | high | a printed value cannot be read as a number (e.g. `1O.4`); kept exactly as printed, never corrected |
  | `LOW_CONFIDENCE_VALUE`, `MISSING_VALUE`, `INCOMPATIBLE_UNIT` | medium | from the validation cause of the result |
  | `MISSING_REFERENCE`, `NON_NUMERIC_RESULT`, `QUALITATIVE_REVIEW` | low | from the validation cause of the result |

- **Sources kept.** Every issue carries the source document and page; result issues also link to the test result. Every issue is created with review status `pending` (routed to manual review).
- **Data-quality status** on the assessment:
  - `INSUFFICIENT_DATA`: no medical document, or no usable result and no ECG.
  - `MANUAL_REVIEW_REQUIRED`: any high- or medium-severity issue.
  - `ACCEPTABLE`: otherwise.

  This is not an eligibility outcome.
- **Missing tests only from configuration.** `PUT /insurance-products/{code}/medical-requirements` (`rules:manage`, audited) records the required test codes (optionally `ecg`) together with their source and a version number. Without a configured list the check reports "not configured" and never assumes required tests. A new requirements version is part of the assessment fingerprint, so the same documents are re-assessed as a new version.
- **Extraction improvements made for this phase:**
  - printed values that are unreadable are kept as `unreadable` results (previously the row was dropped);
  - digit grouping such as `1,50,000` is read in both values and reference ranges;
  - a printed reference that cannot be interpreted gets the cause `UNUSABLE_REFERENCE` instead of "missing".
- **Idempotent.** Issues are upserted by a dedupe key. Re-running never duplicates them, and issues already reviewed are never deleted or reset.
- **Pipeline version** is now `medical-pipeline/3`. Re-running an assessment made before Phase 4 creates a new version with data quality.
- **Verified against the real packs.** Both packs were checked locally, with counts only and no data copied. Results were unchanged at 73 and 45, with no false unreadable-value or incomplete-report issues. The scanned photo, ID and examination pages (8 per pack) are reported as unreadable pages.
- **UI.** The assessment page shows:
  - the data-quality status in the header;
  - a **Data quality** panel with:
    - status, issue counts and the configured-requirements check;
    - an issues table (Severity, Issue, Description, Source with page, Review) with severity filters;
  - unreadable values exactly as printed, marked with "?".

### 3.7 Medical verification — Phase 5: applicant identity verification

- **Verifier** (`app/verification/applicant_identity.py`, version `applicant-identity/1`). It is deterministic and runs on this server only; no identity data is sent to an LLM. It compares the **applicant registration** (customer record and application: declared age, holder of the linked policy) with every page of the submitted documents. Each page is attributed by its classified type:
  - identity document (Aadhaar, PAN, voter ID, passport, driving licence);
  - medical report (examination, ECG, discharge, medical report);
  - laboratory report.

  A combined medical pack is therefore read page by page.
- **Reuses the claims identity code:**
  - the field extractor (`document_processing/field_extraction.py`, which gained the "Name of the Life to be Assured" label);
  - `match_names` (exact, initials, reordered, spelling variant) and `match_dob` (date formats, day/month swap);
  - the offline Aadhaar/PAN validators and the number fingerprint.

  Nothing was duplicated.
- **Attributes compared:**
  - name;
  - date of birth, with or without a registered value (without one, the first confident ID or medical read anchors the comparison);
  - printed age, plus the declared age (±1 year allowed);
  - gender;
  - address (token overlap; informational when no address is registered);
  - identity numbers (masked; matched by fingerprint against the registered number; conflicting numbers across ID documents are flagged).
- **Outcomes:**

  | Outcome | When |
  |---|---|
  | `MATCH` | every compared attribute agrees |
  | `PARTIAL_MATCH` | agreement with variations (initials, spelling) or some low-confidence reads |
  | `MISMATCH` | a confidently read value genuinely differs (for review; never a rejection) |
  | `MANUAL_REVIEW_REQUIRED` | ambiguous evidence: day/month swap, printed age far from the DOB, different address, malformed ID number, documents disagreeing without a registered value |
  | `UNABLE_TO_VERIFY` | required evidence missing: no identity document (or only a scanned, unreadable one), no name on the medical/lab reports, no date of birth anywhere |

- **OCR uncertainty.** A read below `EXTRACTION_MIN_CONFIDENCE` (0.55) is never a mismatch; it becomes `UNABLE_TO_VERIFY` for that row. Name reads that are really sentences (for example "…the patient name is…" in printed terms) are ignored by a plausibility check.
- **Evidence.** Every comparison row keeps:
  - the source;
  - document id, file name and page;
  - the value as extracted and the original text snippet;
  - OCR confidence;
  - the value it was compared with;
  - its result and reason.

  The overall outcome's reason names the field, document and page.
- **Storage.** The verifier reuses `identity_verifications` (migration 0006). A row belongs to a claim **or** an application, enforced by a CHECK constraint. Applicant rows add:
  - `outcome`, `reason`;
  - `field_results`, `discrepancies`;
  - `assessment_id`, `review_status` (`not_required` only for MATCH, otherwise `pending`);
  - `input_fingerprint`.

  Runs are versioned and earlier versions are kept. The same inputs (documents, registration, verifier version, threshold) return the existing row, so a retry never duplicates.
- **Pipeline.** The medical assessment (`medical-pipeline/4`) runs it as the `identity` stage after data quality and links the verification to the assessment. A direct run with unchanged inputs reuses that row.
- **Security:**
  - Running requires `assessment:run` **and** `medical:read`; reading requires `medical:read` (the analyst and viewer get 403).
  - Identity numbers are stored masked only. Users without `biometric:view` see `withheld` instead of even the masked value.
  - Runs are audited as `applicant_identity_verified` with outcome and counts only, never names, dates or numbers. Every read is audited as `applicant_identity_viewed`.
- **UI.** The **Applicant identity verification** section on `/applicants/[id]` shows:
  - the outcome badge, reason and summary, with a version selector for earlier runs;
  - a table: Field | Applicant registration | Identity document | Medical report | Laboratory report | Result. Each value carries its result, file, page and OCR confidence;
  - discrepancies and uncertain reads, with their sources;
  - missing information, required or optional;
  - a "Verify identity" action.
- **Checked against the real packs** locally, with counts only and no data copied. Every name read now matches, or is a spelling variant. Both packs come out `UNABLE_TO_VERIFY`, because their ID pages are scanned images (no text) and no date of birth is printed in text.

### 3.7a Applicant document management

- **Delete** an uploaded file: `DELETE /applicants/{id}/documents/{doc}` (`document:upload`). Refused while the file is still processing or when the application is closed. Earlier assessment and identity versions are kept with their link to the file cleared; run them again to exclude it. Audited (`document_deleted`).
- **Correct the type** of an uploaded file without re-uploading it: `PATCH /applicants/{id}/documents/{doc}` with `{"document_type": …}`. Audited with the previous and new type.
- **Choose the type when uploading** ("Upload as" on the applicant page); the documents table has a type selector and a delete button for users who may upload.
- **Local OCR:** Tesseract is found through `TESSERACT_CMD`, PATH or the usual Windows install folders (`Program Files`, `%LOCALAPPDATA%\Programs`).

### 3.8 Security and roles

| Role | Highlights |
|---|---|
| Admin | Everything |
| Claims officer | Claims, policies, decisions (not on own claims), biometric view/review, medical read/review, underwriting decide |
| Underwriter | Applicants, medical uploads and assessments, medical read/review, underwriting decide, biometric view/review, audit |
| Claims analyst | Claims, policies, customers, uploads, assessments. **No medical results** |
| Fraud investigator | Read, run assessments, audit, biometric, medical read |
| Auditor | Read and audit log |
| Viewer | Read only |

Permissions: `claim:read/write`, `document:upload`, `assessment:run`, `decision:make`, `policy:manage`,
`audit:read`, `user:manage`, `customer:read/write`, `biometric:view/review`, `medical:read/review`,
`underwriting:decide`, `rules:manage`. Entra ID app roles map to these roles (`InsureVerify.<Role>`).

Other controls:
- documents are served `private, no-store` and `nosniff`;
- the malware scanner integration (ClamAV `clamd`) fails closed by default;
- identifiers are masked;
- biometric consent and retention are enforced.

---

## 4. API reference (implemented)

| Area | Endpoints |
|---|---|
| Session | `GET /me`, `GET /dev/users`, `GET /meta`, `GET /health` |
| Dashboard and audit | `GET /dashboard`, `GET /audit` |
| Policies | `GET /policies`, `POST /policies` |
| Customers | `GET/POST /customers`, `GET/PATCH /customers/{id}`, `POST /customers/{id}/consents`, `POST /customers/{id}/consents/{cid}/withdraw` |
| Claims | `GET/POST /claims`, `GET/PATCH /claims/{id}`, `GET /claims/{id}/audit` |
| Claim documents | `POST /claims/{id}/documents`, `GET …/{doc}/content`, `GET …/{doc}/text`, `POST …/{doc}/reprocess`, `DELETE …/{doc}` |
| Claim assessment and decision | `POST/GET /claims/{id}/assessments`, `POST /claims/{id}/decisions` |
| Identity | `POST/GET /claims/{id}/identity-verifications`, `GET …/latest` |
| Applicant identity | `POST /applicants/{id}/identity-verifications` (201 new, 200 reused; `assessment:run` + `medical:read`), `GET /applicants/{id}/identity-verifications` (history), `GET …/latest`, `GET …/{vid}`, `GET …/{vid}/comparisons`, `GET …/{vid}/discrepancies` |
| Photo | `POST/GET /claims/{id}/photo-verifications`, `POST …/{pv}/review`, `GET …/{pv}/images/{which}` |
| Products and applicants | `GET /insurance-products`, `GET /insurance-products/{code}`, `PUT /insurance-products/{code}/medical-requirements` (`rules:manage`), `POST/GET /applicants`, `GET /applicants/{id}` |
| Applicant documents | `POST /medical/documents/upload`, `GET /applicants/{id}/documents/{doc}/content`, `GET …/{doc}/pages` |
| Medical assessments | `POST /medical/assessments`, `GET /medical/assessments/{id}` (includes `validation_summary`, `data_quality_status`, `data_quality`), `GET /medical/assessments/{id}/test-results` (filters: `status`, `failure_type`, `code`, `review_status`, `not_validated`, `section`, `test_code`, `document_id`, `document_page`; paginated) |
| Medical validation | `GET /medical/assessments/{id}/validation-summary`, `GET /medical/assessments/{id}/findings` (filters: `failure_type`, `review_status`; paginated) |
| Medical data quality | `GET /medical/assessments/{id}/data-quality`, `GET /medical/assessments/{id}/data-quality/issues` (filters: `type`, `severity`, `review_status`, `document_id`, `document_page`; paginated, most severe first) |

All paths are under `/api/v1` except `/health`. Interactive documentation: http://localhost:8000/docs.

---

## 5. Database

| Migration | Tables / changes |
|---|---|
| `0001` | `users`, `insurance_policies`, `claims`, `claim_documents`, `assessments`, `findings`, `claim_decisions`, `audit_logs` |
| `0002` | `customers`, `consents`, `identity_verifications`, `photo_verifications`; customer links on policies and claims |
| `0003` | `insurance_products`, `applications`, `medical_assessments`, `medical_test_results`. `claim_documents` now belongs to exactly one owner (claim **or** application, enforced by a CHECK constraint) and stores per-page text and metadata. `customers.gender` added |
| `0004` | `medical_validation_findings` (one per FAIL, unique on test result); `medical_test_results.validation_code` and `review_status` |
| `0005` | `medical_data_quality_issues` (unique on assessment + dedupe key); `medical_assessments.data_quality_status`; `insurance_products.medical_requirements` |
| `0006` | `identity_verifications` reused for applicants: `claim_id` nullable, `application_id` (cascade), `assessment_id` (set null), `outcome`, `reason`, `field_results`, `discrepancies`, `input_fingerprint`, `review_status`; CHECK one owner (claim **or** application); unique (`application_id`, `input_fingerprint`). Downgrade removes applicant rows first |


Every migration has been tested for upgrade and downgrade on SQLite, and `alembic check` reports no drift.

---

## 6. Frontend (implemented screens)

| Route | Screen |
|---|---|
| `/` | Dashboard: KPIs and recent claims |
| `/claims` | Claim list with search and filters |
| `/claims/new` | Claim registration; accepts `?policy=&category=` prefill; live policy lookup with a "create policy" link |
| `/claims/[id]` | Claim detail: documents (upload, extracted fields, forensics), AI assessment, decision panel, audit timeline |
| `/claims/[id]/edit` | Edit claim |
| `/policies` | Policy list with cover status and "New claim" per policy |
| `/policies/new` | Policy creation with structured terms |
| `/applicants` | Applicant list, search and registration |
| `/applicants/[id]` | Applicant documents (upload, processing status, pages), medical assessment runs, applicant identity verification (comparison table, discrepancies, missing information, version history) |
| `/medical/assessments/[id]` | Test validation table with summary cards and filters; data-quality panel |
| `/audit` | Global audit log |

The sidebar shows only the items the current user's permissions allow. In dev mode, the header has a user switcher.

---

## 7. Configuration (main settings, `backend/.env`)

| Setting | Default | Purpose |
|---|---|---|
| `DATABASE_URL` | PostgreSQL URL | Use `sqlite:///./insureverify.db` locally |
| `AUTH_MODE` | `dev` | `entra` for Microsoft Entra ID |
| `STORAGE_BACKEND` | `local` | or `azure_blob` |
| `MAX_UPLOAD_MB` | 25 | Upload size limit |
| `OCR_PROVIDER` | `auto` | `azure` (Document Intelligence) or `local` (PyMuPDF + Tesseract) |
| `TESSERACT_CMD` | unset | Path to `tesseract.exe`; auto-detected when unset |
| `LLM_PROVIDER` | `groq` | `none` works fully with deterministic templates |
| `FACE_PROVIDER` | `opencv_sface` | or `disabled` |
| `BIOMETRIC_RETENTION_DAYS` | 30 | Face image retention |
| `MALWARE_SCANNER` | `none` | `clamav` with `CLAMAV_HOST` / `CLAMAV_PORT` |
| `MALWARE_SCAN_FAIL_OPEN` | false | Refuse uploads when the scanner is down |
| `MEDICAL_LLM_ALLOWED` | false | No medical data to external LLMs |
| `MEDICAL_RETENTION_DAYS` | 3650 | Configured; **not enforced yet** |

---

## 8. Demo data (`python -m app.database.seed`)

- **Users** (dev mode): `admin@`, `officer@`, `underwriter@`, `analyst@`, `investigator@`, `auditor@` and `viewer@insureverify.dev`.
- **Data:** 4 fictitious customers, 7 policies and 50 claims (46 historical plus demo claims run through the real pipeline), and 2 demo insurance products.
- **Sample documents:** `sample_documents/` contains synthetic, clearly labelled documents, including `synthetic_medical_combined.pdf`. Regenerate them with `python sample_documents/generate.py`.
- **Re-running the seed** on an existing database only adds missing products and users.

---

## 9. Not implemented yet

| Phase | Scope |
|---|---|
| 7 | Document authenticity: missing pages, duplicates, consistency, metadata, QR codes / signatures, issuer verification where available |
| 8 | Medical analysis: abnormal values, ECG observations needing clinical correlation, missing information, additional tests only from configured requirements |
| 9 | Insurance eligibility engine: versioned underwriting rules per product, the 8 statuses, `INSUFFICIENT_RULES` when no rules exist |
| 10 | Medical verification frontend: PDF viewer, extracted information, findings, photo, authenticity, analysis, eligibility (applicants, upload, validation table, data quality and identity are done) |
| 11 | Underwriter review: comments, requests for tests or documents, escalation, decisions with reasons, correction history, audit |
| 12 | Medical pipeline testing end to end on synthetic documents, independent of LangGraph |
| Stage 2 | LangGraph orchestration of the tested services: typed state, parallel branches, retries, checkpoints, execution logs, human-in-the-loop |
| Stage 3 | Claim workflow integration, keeping underwriting and claims separate |

Known gaps and limitations:
- **Scanned pages.** Pages without a text layer (handwritten examination forms, ID cards, photographs) need Tesseract or Azure Document Intelligence. Without either, height, weight, blood pressure and identity details from those pages are not available.
- **No printed range.** Vitals, BMI and tests printed without a reference interval are UNABLE_TO_VALIDATE (by design, ranges are never invented).
- **Older assessments.** Assessments created before migrations 0004 / 0005 have no validation or data-quality status until the assessment is run again.
- **Required tests.** No product has a configured requirement list in the seed data, so missing tests are reported as "not configured" until an authorised user records one.
- **Identity from scanned ID cards.** Identity documents that are photographs need OCR (Tesseract / Azure); until then the outcome is `UNABLE_TO_VERIFY` with the unreadable pages listed. Identity numbers are checked for format only, never with UIDAI / the Income Tax Department.
- **Identity review.** Identity verifications awaiting review (`review_status` pending) cannot yet be confirmed or overridden by a reviewer (Phase 11).
- **Issue review.** Data-quality issues and findings can be listed but not yet reviewed or resolved in the UI or API (Phase 11).
- **Medical retention.** No purge job exists for medical documents and results.
- **Encryption.** Encryption at rest and in transit is a deployment responsibility; the app does not enforce it.
- **Policies.** Policies cannot be edited or deleted.
- **Background processing.** Document processing runs as FastAPI background tasks; production volumes need a queue worker.

---

## 10. Running it

```bat
:: backend
cd backend
python -m venv .venv
.venv\Scripts\activate
python -m pip install -r requirements.txt
echo DATABASE_URL=sqlite:///./insureverify.db> .env
python -m alembic upgrade head
python -m app.database.seed
python main.py                      :: http://localhost:8000  (API docs at /docs)

:: frontend (second terminal)
cd frontend
npm install
copy .env.local.example .env.local
npm run dev                         :: http://localhost:3000
```

After pulling new code, always run `python -m alembic upgrade head`.

Tests: `cd backend && python -m pytest -q` · `cd frontend && npm test` · `cd frontend && npm run test:e2e`.
