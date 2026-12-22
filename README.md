# InsureVerify AI

AI-assisted verification of **health, vehicle, life, travel, property and other** insurance claims.
Documents are read, cross-checked against each other and against the policy, screened for signs of
editing, and turned into an **advisory** recommendation:

| Recommendation | Produced when |
|---|---|
| Recommended for Approval | All evaluated policy conditions pass, claim details are verified across documents, low risk |
| Recommended for Rejection | A policy condition that is a documented contractual ground fails (cited with its clause) |
| Manual Investigation Required | High-severity inconsistencies or indicators, risk score ≥ threshold, unknown policy, conditions needing judgement, high-value claims |
| Additional Documents Required | Mandatory or situation-specific documents are missing |

**The AI never decides.** Only a user with the *claims officer* (or admin) role can approve or reject. Officers
cannot decide claims they registered themselves (four-eyes rule). A decision that contradicts the AI must be explicitly
acknowledged. Every action is written to an audit log.

### Facts vs. inconsistencies vs. fraud indicators

Findings are kept in separate classes and are never merged:

- **Verified fact**: confident reads that agree with the claim or policy.
- **Inconsistency**: confident reads that *disagree*. They need an explanation; they are not proof of wrongdoing.
- **Potential fraud indicator**: red flags (duplicate file on another claim, editing-software metadata, early claim…). Each forensic signal carries a caveat. Indicators raise the risk score and can route to investigation, but are **never** grounds for rejection on their own.
- **Data quality**: low-confidence OCR, unreadable files, type mismatch. These carry **zero** risk weight; an OCR misread is never treated as a discrepancy.

The LLM writes the explanation only. The recommendation is computed by explicit rules
([`workflows/claim_verification.py`](backend/app/workflows/claim_verification.py) → `decide`), and LLM output that calls a
claim "fraudulent", "forged" and similar is rejected by a guardrail and replaced with a template.

## Architecture

```
frontend/  Next.js 15 · React 19 · TypeScript · Tailwind v4 · shadcn-style UI · TanStack Query · RHF + Zod · Recharts · MSAL
backend/   FastAPI · SQLAlchemy 2 · Pydantic 2 · Alembic · PostgreSQL
  app/api/v1               HTTP layer only
  app/services             claim lifecycle, document pipeline, dashboard, storage (local / Azure Blob)
  app/repositories         queries
  app/document_processing  OCR abstraction (Azure Document Intelligence · PyMuPDF · Tesseract+OpenCV), classifier,
                           field extraction, cross-document validation
  app/fraud_detection      PDF/image forensics (metadata, revisions, ELA, noise), behavioural indicators
  app/policy_engine        per-category policy rules + required-document matrix
  app/agents               LLM factory (Groq / OpenAI / Azure OpenAI), extraction agent, narrative agent, ChromaDB knowledge
  app/workflows            LangGraph graph: intake → extraction → cross_validation → fraud_screening → policy → risk → decide → narrate
infrastructure/            Azure deployment & Entra ID notes
sample_documents/          generator for synthetic demo PDFs (fictitious data)
```

Document flow: upload (magic-byte type check, 25 MB cap, SHA-256 dedupe) → storage → background processing (OCR → classify
→ extract fields with confidence → forensics) → *Run AI verification* → assessment v*n* with findings, policy checks and a
workflow trace → officer decision.

## Run locally

### Option A: Docker (PostgreSQL)

```bash
cp .env.example .env          # add GROQ_API_KEY / Azure keys if you have them
docker compose up --build
docker compose exec backend python -m app.database.seed
```

Open http://localhost:3000 (API docs at http://localhost:8000/docs).

### Option B: without Docker (SQLite)

Windows (Command Prompt):

```bat
cd backend
python -m venv .venv
.venv\Scripts\activate
python -m pip install -r requirements.txt
echo DATABASE_URL=sqlite:///./insureverify.db> .env
python -m alembic upgrade head
python -m app.database.seed
python main.py
```

PowerShell: activate with `.venv\Scripts\Activate.ps1`. macOS/Linux: `source .venv/bin/activate`.
Using `python -m alembic` (rather than `alembic`) works even when the venv's Scripts folder isn't on PATH.

**After pulling new code, always run `python -m alembic upgrade head`** (then `python -m app.database.seed`,
which only adds missing demo products/users to an already-seeded database). A database at an older
revision fails with HTTP 500 on endpoints that touch new columns.

Then, in a second terminal:

```bat
cd frontend
npm install
copy .env.local.example .env.local
npm run dev
```

**Dev users.** In `AUTH_MODE=dev`, switch user from the header dropdown. Seeded users:
`admin@`, `officer@`, `underwriter@`, `analyst@`, `investigator@`, `auditor@`, `viewer@insureverify.dev`.
The seed creates 46 historical claims plus three demo claims run through the real pipeline:

| Claim | Outcome |
|---|---|
| Health – appendicitis (Priya Sharma) | Recommended for approval; payable ₹76,050 after 10 % co-pay |
| Vehicle – collision (Arjun Mehta) | Manual investigation: repair estimate shows a different registration and the claim exceeds the bills |
| Life – death claim, no documents | Additional documents required |

Without an LLM key the platform works fully; narratives use the deterministic template and the
assessment shows "narrative by deterministic template".

## Roles

| Role | Read | Create/edit, upload, run AI | Final decision | Audit log |
|---|---|---|---|---|
| Admin | ✓ | ✓ | ✓ | ✓ |
| Claims officer | ✓ | ✓ | ✓ (not on own claims) | ✓ |
| Underwriter | ✓ incl. medical results | ✓ (applicants, medical uploads, assessments) | underwriting decisions (Phase 8) | ✓ |
| Claims analyst | ✓ (no medical results) | ✓ | – | – |
| Fraud investigator | ✓ | run AI only | – | ✓ |
| Auditor | ✓ | – | – | ✓ |
| Viewer | ✓ | – | – | – |

With `AUTH_MODE=entra` roles come from Entra ID App Roles; see [infrastructure/azure/README.md](infrastructure/azure/README.md).

## Policy terms

Each policy has a `terms` JSON document read by the policy engine, for example
`initial_waiting_days`, `specific_waiting`, `exclusions`, `copay_percent`, `reporting_window_days`,
`insured_vehicle_registration`, `suicide_exclusion_days`, `contestability_days`, `nominee_name`,
`trip_start`/`trip_end`, `insured_address`, `covered_perils`. See the docstring in
[`policy_engine/engine.py`](backend/app/policy_engine/engine.py).

## Tests

```bash
cd backend && pytest                 # policy engine, extraction, cross-validation, forensics, workflow, API & RBAC
cd frontend && npm test              # Vitest: schemas, decision-override logic, badges
cd frontend && npm run test:e2e      # Playwright (needs backend + seed running)
```

## Notes and known limits

- Python 3.15: every dependency installs except ChromaDB (no current wheels), so `requirements.txt` skips it on
  Python ≥ 3.14 and retrieval falls back to built-in guidelines. The Docker image uses Python 3.12 and includes it.
- Local image OCR needs the Tesseract binary; otherwise configure Azure Document Intelligence. Digital PDFs are
  read exactly with PyMuPDF.
- Document processing runs as FastAPI background tasks; move it to a queue worker for production volume.
- Forensic checks are heuristics that flag files for human review. They are not forensic proof.
- Medical extraction (`app/medical/extraction.py`) is deterministic: no LLM. It reads lab tables from PDF text
  layers and records the reference interval exactly as printed; a missing interval stays missing. Pages without a
  text layer (scanned/handwritten examination forms, ID cards, photographs) need Tesseract or Azure Document
  Intelligence; without one they are listed as `unreadable_pages` on the assessment, never guessed.
- Malware scanning: set `MALWARE_SCANNER=clamav` (+ `CLAMAV_HOST`/`CLAMAV_PORT`). With the default `none`, uploads
  are recorded as `not_scanned`, never as clean.
