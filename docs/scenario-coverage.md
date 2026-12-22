# InsureVerify AI — Scenario Coverage

What each required scenario's status is today, which automated tests prove it, and what is still missing.
Generated from the actual test suite on 2026-12-22 (backend **258 passed**, frontend unit **28 passed**; updated 2026-12-23).

**Status legend**

| Status | Meaning |
|---|---|
| **Covered** | Implemented and verified by an automated test |
| **Partial** | Part of the behaviour is implemented and tested; the rest is scheduled (phase noted) |
| **Not yet** | Not implemented. Phase in which it is planned is noted |

Test references: `file::test_name`. Backend tests are in `backend/tests/`, frontend tests in `frontend/tests/`.

---

## 1. Medical verification — spec testing requirements (20 cases)

Phase numbers follow the development strategy of 2026-12-22. Phase 2 (extraction), 3 (reference-range
validation), 4 (data quality) and 5 (applicant identity) are done. Tests: `test_medical_validation.py` (`val::`),
`test_medical_data_quality.py` (`dq::`) and `test_applicant_identity.py` (`aid::`). The remaining **Partial** cases depend on:
- medical analysis (Phase 8);
- eligibility (Phase 9);
- underwriter review (Phase 11);
- LangGraph orchestration (Stage 2).

| # | Scenario | Status | What is verified today | Automated tests | Remaining |
|---|---|---|---|---|---|
| 1 | All values within range | **Covered** | Creatinine 0.94 vs 0.2–1.2 → PASS, "Current value is within the supplied reference interval."; persisted with `review_status = not_required` | `val::test_within_range_is_pass_creatinine_example`, `val::test_successful_results_are_persisted`, `val::test_synthetic_pdf_end_to_end` | — |
| 2 | Value equal to minimum | **Covered** | Equal to an inclusive minimum → PASS; equal to an exclusive minimum → FAIL BELOW with an explicit reason | `val::test_equal_to_minimum_is_pass`, `val::test_exclusive_and_inclusive_boundaries` | — |
| 3 | Value equal to maximum | **Covered** | Inclusive maximum → PASS; synthetic LDL 100 vs `<100` → FAIL ABOVE ("equals the exclusive upper reference limit") | `val::test_equal_to_maximum_is_pass`, `val::test_exclusive_and_inclusive_boundaries`, `val::test_exclusive_boundary_reason` | — |
| 4 | Value above maximum | **Covered** | 1.5 vs 0.2–1.2 → FAIL / ABOVE_REFERENCE_RANGE, "Current value 1.5 mg/dL exceeds the upper reference limit of 1.2 mg/dL."; HbA1c 6.1 in the synthetic PDF | `val::test_above_maximum_reason_matches_spec`, `val::test_synthetic_pdf_end_to_end` | — |
| 5 | Value below minimum | **Covered** | FAIL / BELOW_REFERENCE_RANGE with the exact reason; synthetic HDL 38 and albumin 3.1 | `val::test_below_minimum_reason`, `val::test_synthetic_pdf_end_to_end` | — |
| 6 | Missing reference interval | **Covered** | UNABLE_TO_VALIDATE / MISSING_REFERENCE; no range invented (serum potassium, vitals, BMI) | `val::test_missing_reference_range`, `val::test_summary_and_filters` | — |
| 7 | Missing current value | **Covered** | A test row printed with no value is stored as a `missing` result → UNABLE_TO_VALIDATE, "Current test value is missing from the submitted report."; headings produce no rows (synthetic Triglycerides) | `val::test_missing_current_value`, `val::test_missing_value_row_is_extracted_but_headings_are_not` | — |
| 8 | Incorrect / incompatible units | **Covered** | mmol/L value vs mg/dl range → UNABLE_TO_VALIDATE / UNIT_MISMATCH; never converted or compared | `val::test_incompatible_units`, `test_cell_row_unit_mismatch_keeps_both_units` | — |
| 9 | OCR extraction failure | Partial | Pages without text reported as `unreadable_pages`; assessment refused until documents are processed | `test_pages_are_classified_and_reported`, `test_assessment_requires_processed_documents`, `val::test_low_confidence_extraction` | Done in Phase 4: unreadable pages, low-OCR-confidence pages and unreadable values become data-quality issues with page references; no readable data → `INSUFFICIENT_DATA` (`dq::test_low_ocr_confidence_page_is_flagged_with_page_and_threshold`, `dq::test_unreadable_page_is_reported_with_source`, `dq::test_unreadable_value_is_kept_as_printed`, `dq::test_no_medical_document_gives_insufficient_data`). INSUFFICIENT_INFORMATION eligibility outcome (Phase 9) |
| 10 | Applicant name mismatch | **Covered** | Applicants: registration vs identity document, medical and lab report pages; initials/spelling → PARTIAL_MATCH, genuine difference → MISMATCH with file and page; low-confidence read never a mismatch (claims matching also still covered) | `aid::test_genuine_name_discrepancy_is_a_mismatch_with_source_reference`, `aid::test_initials_are_a_partial_match_not_a_mismatch`, `aid::test_minor_spelling_variation_is_a_partial_match`, `aid::test_low_confidence_ocr_name_is_not_a_mismatch`, `aid::test_api_changed_inputs_create_new_version_and_keep_history`, `test_identity_verification::test_name_matching` | — |
| 11 | Date of birth mismatch | **Covered** | Applicants: DOB mismatch → MISMATCH; day/month swap → MANUAL_REVIEW_REQUIRED; printed age checked against the DOB | `aid::test_dob_mismatch`, `aid::test_day_month_ambiguity_needs_manual_review`, `aid::test_dob_match_in_different_formats`, `aid::test_printed_age_far_from_dob_needs_review_and_declared_age_is_checked`, `test_dob_mismatch_and_swap` | — |
| 12 | Missing identity document | **Covered** | Applicants: no ID document → UNABLE_TO_VERIFY; a scanned ID is reported as unreadable with its pages, not as absent | `aid::test_missing_identity_document_is_unable_to_verify`, `aid::test_scanned_identity_document_is_reported_as_unreadable_not_absent`, `aid::test_api_missing_identity_document`, `test_missing_identity_documents` | — |
| 13 | Missing photograph | Partial | No face / multiple faces / no reference photo handled | `test_photo_verification::test_no_face_multiple_faces_poor_quality_and_no_comparator` | Applicants (Phase 6) |
| 14 | Incomplete medical report | **Covered** | Page-numbering gaps → `INCOMPLETE_REPORT`; unreadable pages, documents with no results, and tests missing from the product's configured requirement list are reported with document and page (never assumed without configuration) | `dq::test_page_numbering_gap_marks_report_incomplete`, `dq::test_incomplete_synthetic_lab_report_end_to_end`, `dq::test_configured_required_tests_are_checked`, `dq::test_required_tests_configuration_and_missing_tests`, `dq::test_missing_tests_are_not_assumed_without_configuration` | Eligibility use of incompleteness (Phase 9) |
| 15 | ECG findings requiring review | Partial | ECG measurements and interpretation extracted; disclaimers excluded | `test_ecg_measurements_and_interpretation` | "Requires clinical correlation" flag (Phase 8) |
| 16 | Multiple abnormal lab results | Partial | Six FAILs in the synthetic PDF each get their own finding; none rejects the applicant | `val::test_failed_results_are_registered_as_findings`, `val::test_validation_does_not_change_extracted_values_or_decide_eligibility` | Medical analysis (Phase 8) |
| 17 | Missing underwriting rules | Not yet | Demo product `HEALTH-DEMO` intentionally has no rules | — | INSUFFICIENT_RULES (Phase 9) |
| 18 | Human reviewer decision | Partial | Claims: decision only by an authorised officer, four-eyes rule, reason required | `test_api::test_four_eyes_rule`, `test_final_decision_requires_assessment`, e2e `analyst cannot record a decision`, frontend `requires a justification` | Underwriter decisions on applications (Phase 11) |
| 19 | Duplicate assessment execution | **Covered** | Same inputs return the same assessment (HTTP 200); failed run retried in place; re-run creates no duplicate rows; new document → new version | `test_medical_api::test_same_inputs_return_the_existing_assessment`, `test_failed_assessment_is_retried_in_place_without_duplicates`, `test_new_document_creates_a_new_version` | — (findings idempotency: `val::test_retry_does_not_duplicate_results_or_findings`) |
| 20 | End-to-end synthetic medical PDF | Partial | Upload → malware status → OCR → page classification → extraction → validation → findings → data quality via the API, on two synthetic PDFs | `test_upload_validation`, `test_assessment_persists_results`, `val::test_synthetic_pdf_end_to_end`, `dq::test_incomplete_synthetic_lab_report_end_to_end`, `dq::test_combined_synthetic_pack_issues_keep_sources` | Pipeline to final status (Phase 12), then LangGraph (Stage 2) |

### Required verifications

| Requirement | Status | Notes |
|---|---|---|
| Every failed medical test creates a persisted finding with the correct reason | **Covered** | `val::test_failed_results_are_registered_as_findings`, `val::test_summary_and_filters` (6 FAIL = 6 findings) |
| PASS results are also persisted | **Covered** | `val::test_successful_results_are_persisted` |
| Abnormal results do not automatically reject an applicant | Partial | `val::test_validation_does_not_change_extracted_values_or_decide_eligibility`: FAILs leave the application status unchanged. Data-quality issues also leave it unchanged (`dq::test_data_quality_does_not_change_values_or_decide_eligibility`). Eligibility-level test with Phase 9 |

---

### Phase 4 — medical data quality (requirements of the 2026-12-22 strategy)

| Requirement | Status | Automated tests |
|---|---|---|
| Validate OCR confidence | **Covered** | `dq::test_low_ocr_confidence_page_is_flagged_with_page_and_threshold`, `dq::test_text_layer_pages_are_not_flagged_for_ocr_confidence`, `val::test_low_confidence_extraction` |
| Identify unreadable values | **Covered** | `dq::test_unreadable_value_is_kept_as_printed` (5 variants), `dq::test_grouped_and_plain_numbers_are_read_not_flagged`, `dq::test_garbled_cells_without_a_recognisable_test_row_are_ignored`, `dq::test_incomplete_synthetic_lab_report_end_to_end` |
| Identify incompatible units | **Covered** | `dq::test_incompatible_unit_message_names_both_units`, `dq::test_combined_synthetic_pack_issues_keep_sources` |
| Identify incomplete laboratory reports | **Covered** | `dq::test_page_numbering_gap_marks_report_incomplete`, `dq::test_unreadable_pages_are_mentioned_as_possible_missing_pages`, `dq::test_complete_or_unnumbered_reports_are_not_flagged`, `dq::test_medical_document_without_any_result` |
| Identify missing test results | **Covered** | `val::test_missing_current_value`, `dq::test_configured_required_tests_are_checked`, `dq::test_required_tests_configuration_and_missing_tests`, `dq::test_missing_tests_are_not_assumed_without_configuration` |
| Maintain source document and page references | **Covered** | `dq::test_uncertain_results_become_issues_with_source`, `dq::test_combined_synthetic_pack_issues_keep_sources` (every UNABLE result has exactly one linked issue) |
| Route uncertain results to manual review | **Covered** | All issues `pending`; status `MANUAL_REVIEW_REQUIRED` / `INSUFFICIENT_DATA` (`dq::test_low_severity_issues_alone_are_acceptable`, `dq::test_no_medical_document_is_insufficient_data`) |
| No duplicates on re-run; reviewed issues kept | **Covered** | `dq::test_rerun_does_not_duplicate_and_keeps_reviewed_issues`, `dq::test_issue_keys_are_unique` |
| Access restricted; audit has counts only | **Covered** | `dq::test_data_quality_is_restricted_to_medical_readers`, `dq::test_data_quality_does_not_change_values_or_decide_eligibility` |

### Phase 5 — applicant identity verification

| Requirement | Status | Automated tests |
|---|---|---|
| Exact name match | **Covered** | `aid::test_exact_match_across_all_sources`, `aid::test_api_run_retry_history_and_details` |
| Initials | **Covered** | `aid::test_initials_are_a_partial_match_not_a_mismatch` |
| Name ordering | **Covered** | `aid::test_name_order_difference_is_a_match` |
| Spelling variations | **Covered** | `aid::test_minor_spelling_variation_is_a_partial_match` |
| DOB match (format variations) | **Covered** | `aid::test_dob_match_in_different_formats`, `aid::test_dob_from_identity_document_anchors_comparison_when_not_registered` |
| DOB mismatch | **Covered** | `aid::test_dob_mismatch` |
| Day/month ambiguity | **Covered** | `aid::test_day_month_ambiguity_needs_manual_review` |
| Gender and address | **Covered** | `aid::test_gender_discrepancy_is_a_mismatch`, `aid::test_gender_without_registration_compares_documents`, `aid::test_address_overlap_scoring` |
| Missing identity document | **Covered** | `aid::test_missing_identity_document_is_unable_to_verify`, `aid::test_scanned_identity_document_is_reported_as_unreadable_not_absent`, `aid::test_api_missing_identity_document` |
| Low-confidence OCR is not a mismatch | **Covered** | `aid::test_low_confidence_ocr_name_is_not_a_mismatch`, `aid::test_prose_containing_patient_name_is_not_read_as_a_name` |
| Incomplete medical report | **Covered** | `aid::test_incomplete_medical_report_without_name_is_reported`, `aid::test_no_medical_report_is_noted_but_not_required`, `aid::test_no_dob_anywhere_is_unable_to_verify` |
| Multiple identity documents | **Covered** | `aid::test_multiple_identity_documents_are_all_compared`, `aid::test_conflicting_numbers_across_identity_documents_are_a_mismatch` |
| Identity numbers masked; fingerprint comparison; format only | **Covered** | `aid::test_identity_numbers_are_masked_and_compared_by_fingerprint`, `aid::test_malformed_identity_number_needs_review`, `aid::test_summary_states_format_only_checks` |
| Reason and document/page reference on every outcome | **Covered** | `aid::test_every_comparison_keeps_document_page_confidence_and_original_value`, `aid::test_genuine_name_discrepancy_is_a_mismatch_with_source_reference` |
| Retry without duplicate records; history preserved | **Covered** | `aid::test_api_run_retry_history_and_details`, `aid::test_api_changed_inputs_create_new_version_and_keep_history` |
| Integrated with the medical assessment | **Covered** | `aid::test_medical_assessment_runs_identity_stage_and_links_it` |
| Permissions, number withholding, audit without values | **Covered** | `aid::test_api_permissions`, `aid::test_identity_numbers_withheld_without_biometric_view`, `aid::test_audit_records_outcome_without_identity_values` |
| Claims identity unaffected | **Covered** | `aid::test_claims_identity_rows_are_unaffected` and the unchanged claims identity suite |

---
### Applicant document management

| Requirement | Status | Automated tests |
|---|---|---|
| Delete an applicant document; history kept, re-upload allowed, audited | **Covered** | `test_medical_api::test_delete_document_keeps_history_and_allows_reupload` |
| Deletion refused while processing or when the application is closed; RBAC | **Covered** | `test_medical_api::test_delete_document_refused_while_processing_or_when_closed` |
| Applicant face verification / Aadhaar vs geo photo | Removed | Removed at the user's request (2026-12-23) |

## 2. Security and privacy

| Requirement | Status | Evidence | Gap |
|---|---|---|---|
| Role-based access control | **Covered** | `test_medical_results_are_restricted`, `test_viewer_cannot_register`, `test_only_policy_managers_can_create`, `test_photo_verification_requires_consent_and_permission`, e2e analyst-decision test | — |
| Encryption in transit | Not yet (deployment) | `infrastructure/azure/README.md`: TLS terminated at ingress | Not enforced by the app; no HTTPS redirect / HSTS |
| Encryption at rest | Not yet (deployment) | — | Local storage and SQLite are unencrypted. Requires encrypted storage/DB in deployment |
| Secure document storage | Partial | Files served with `Cache-Control: private, no-store` and `nosniff`, behind permission checks (`test_document_pages_and_content_are_audited`) | Encryption at rest, as above |
| Sensitive information masking | **Covered** | `test_customer_identifiers_are_masked_and_validated`, `test_extraction_masks_aadhaar_and_keeps_page` | — |
| File type and size validation | Partial | Type, empty file and file count: `test_upload_validation`, `test_rejects_unsupported_file` | No test for the maximum file size (`MAX_UPLOAD_MB`) |
| Malware scanning integration | Partial | Infected file rejected; no scanner → `not_scanned`, never "clean" (`test_upload_rejects_infected_file`, `test_upload_validation`) | Tested with a stub only; real ClamAV not exercised |
| Audit logging | **Covered** | Audit entries for registration, upload, assessment and every view; no medical values in the log (`test_document_pages_and_content_are_audited`) | — |
| Medical data access restrictions | Partial | Analyst and viewer blocked from results, summary, findings, pages and files (`test_medical_results_are_restricted`, `val::test_findings_and_summary_are_restricted`) | Hiding ID-page text from users without `biometric:view` has no test, because no current role has medical read without biometric view |
| Retention and deletion | Partial | Biometric images purged after retention and on consent withdrawal (`test_retention_purge`, `test_photo_verification_flow_review_access_and_erasure`) | `MEDICAL_RETENTION_DAYS` is configured but **not enforced** |
| Biometric consent and safeguards | **Covered** | `test_consent_requires_attestation_and_is_single_active`, `test_photo_verification_requires_consent_and_permission`, `test_public_output_contains_no_pixels_or_embeddings` | — |
| No sensitive data to external LLMs | Covered by design | Medical extraction contains no LLM call; `MEDICAL_LLM_ALLOWED=false` | No automated test |

---

## 3. Identity and photo verification (earlier requirements)

| Requirement | Status | Tests |
|---|---|---|
| Face similarity is never conclusive proof | **Covered** | `test_threshold_bands`, `test_low_detection_confidence_forces_review_even_on_match` |
| No pixels or embeddings exposed or stored | **Covered** | `test_public_output_contains_no_pixels_or_embeddings` |
| Spelling variations / OCR errors are not mismatches | **Covered** | `test_minor_variation_is_not_a_mismatch`, `test_low_confidence_read_is_unverified_not_mismatch`, `test_identifier_formatting_differences_still_match` |
| Automated checks distinguished from issuer verification | **Covered** | Identifiers carry `verification_level: format_only` (`test_customer_identifiers_are_masked_and_validated`) |
| Identifier formats (Aadhaar Verhoeff, PAN, DL, passport, voter ID) | **Covered** | `test_aadhaar_verhoeff`, `test_pan`, `test_other_numbers` |
| Conflicting identifiers across documents | **Covered** | `test_conflicting_aadhaar_numbers_across_documents`, `test_customer_record_identifier_mismatch` |
| Expired identity document | **Covered** | `test_expired_identity_document` |
| Four-eyes review of photo verification | **Covered** | `test_photo_verification_flow_review_access_and_erasure` |

---

## 4. Claims and policies

| Scenario | Status | Tests |
|---|---|---|
| Clean claim → recommended for approval (AI advisory only) | **Covered** | `test_workflow::test_clean_claim_recommended_for_approval` |
| Missing documents → additional documents required | **Covered** | `test_missing_documents`, `test_no_documents_takes_short_path` |
| Waiting period → documented rejection ground; accident exempt | **Covered** | `test_waiting_period_is_documented_rejection`, `test_accident_exempt_from_waiting_period` |
| Conflicting documents → investigation, not rejection | **Covered** | `test_conflicting_documents_route_to_investigation_not_rejection` |
| Never labelled "fraudulent" | **Covered** | `test_summary_never_calls_claim_fraudulent`, `test_forensics_flags_editor_but_never_certain` |
| Low-confidence OCR mismatch is a data-quality issue | **Covered** | `test_low_confidence_mismatch_is_data_quality_not_inconsistency` |
| Unknown policy / outside policy period | **Covered** | `test_unknown_policy_requires_investigation`, `test_outside_policy_period` |
| Duplicate document is an indicator | **Covered** | `test_duplicate_document_is_indicator` |
| Create policy and claim on it | **Covered** | `test_policies_api::test_create_policy_and_claim_on_it`, `test_duplicate_policy_number_is_rejected_case_insensitively`, `test_policy_validation`, frontend `policy-schema.test.ts` |
| Edit / delete a policy | Not yet | No endpoint exists |

---

## 5. Frontend screens (spec)

| Screen | Status |
|---|---|
| Claims dashboard, list, detail, decision panel | **Covered** (e2e `claims.spec.ts`) |
| Policy list and creation | Implemented; schema unit-tested; no e2e test yet |
| Applicant list, registration, medical upload | Implemented (verified in a browser); no e2e test yet |
| Medical document viewer (PDF + extracted data) | Not yet (Phase 10) |
| Data-quality panel (status, issues with source page, requirement check, severity filters) | Implemented; helpers unit-tested; verified in a browser; no e2e test yet |
| Test validation table (colours, filters, summary cards) | Implemented; helpers unit-tested (`medical.test.ts`); verified in a browser; no e2e test yet |
| Findings with comments and correction history | Findings are persisted and exposed by the API (Phase 3); review screen and corrections in Phase 11 |
| Eligibility screen | Not yet (Phases 9 + 10) |
| Underwriter review (approve, reject, request tests/documents, escalate) | Not yet (Phase 11) |
| Applicant identity verification (comparison table, discrepancies, missing information, versions) | Implemented; helpers unit-tested (`medical.test.ts`); verified in a browser on three synthetic applicants; no e2e test yet |
| Customer / photo screens | Not yet (API client and hooks exist; Phases 6, 10) |

---

## 6. Gaps found while preparing this document

1. `MEDICAL_RETENTION_DAYS` is not enforced; no purge job for medical documents and results.
2. No test for the maximum upload size.
3. Hiding ID-page text without `biometric:view` is implemented but untested.
4. Encryption at rest and in transit are deployment responsibilities and are not enforced by the application.
5. The policy creation, applicant, test-results, data-quality and identity screens have no end-to-end test.
8. Identity verifications awaiting review cannot yet be confirmed or overridden by a reviewer (Phase 11); scanned ID cards need OCR before they can be compared.
6. Data-quality issues and findings cannot be reviewed or resolved yet (Phase 11).
7. No seeded product has a configured required-test list, so missing tests show "not configured" until one is recorded.

---

## 7. How to re-run the checks

```bat
cd backend
.venv\Scripts\activate
python -m pytest -q                                   :: all backend tests
python -m pytest -q tests/test_medical_extraction.py tests/test_medical_api.py tests/test_medical_validation.py tests/test_medical_data_quality.py   :: medical only
```
```bat
cd frontend
npm test                                              :: unit tests (run from a D:\ PowerShell prompt)
npm run test:e2e                                      :: Playwright; needs backend + seed running
```

### Manual check with the synthetic medical pack

`sample_documents/synthetic_medical_combined.pdf` is fictitious and contains every edge case above:
scanned page, ID page, ECG, examination report, lab tables with boundary, below/above range, missing
range, unit mismatch, qualitative and range results, interpretation tables and prose.

1. Start the backend and open http://localhost:8000/docs with header `X-Dev-User: underwriter@insureverify.dev`.
2. `POST /api/v1/applicants` with `{"customer": {"full_name": "Kavya Rao", "date_of_birth": "1985-09-03"}, "product_code": "TERM-LIFE-DEMO"}`.
3. `POST /api/v1/medical/documents/upload` with the application id and the PDF.
4. `POST /api/v1/medical/assessments` → expect 201. Repeat → expect 200 with the same id (case 19).
5. `GET /api/v1/medical/assessments/{id}/test-results` → expect 25 results: creatinine 0.94 (0.2–1.2) PASS, serum potassium UNABLE (no range), fasting glucose UNABLE (unit mismatch), triglycerides UNABLE (missing value), and no "Non diabetic" / "Prediabetes" rows.
   `GET …/validation-summary` → 9 passed, 6 failed, 10 unable, 16 pending review; `GET …/findings` → 6.
   Or open http://localhost:3000/applicants and follow the same flow in the UI.
6. Switch to `analyst@insureverify.dev` → the same request returns 403.
