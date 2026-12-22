# Azure deployment notes

| Component | Azure service |
|---|---|
| Frontend (Next.js standalone) | Azure Container Apps or App Service (container) |
| Backend (FastAPI) | Azure Container Apps (min 1 replica; documents are processed in-process background tasks) |
| Database | Azure Database for PostgreSQL – Flexible Server |
| Documents | Azure Blob Storage, private container, `STORAGE_BACKEND=azure_blob` |
| OCR | Azure AI Document Intelligence (`prebuilt-layout` + key-value pairs) |
| Secrets | Azure Key Vault, referenced as Container Apps secrets |
| Identity | Microsoft Entra ID (two app registrations, below) |

## Entra ID setup

1. **API registration** (`InsureVerify API`)
   - Expose an API → scope `access_as_user` → Application ID URI `api://<api-client-id>`.
   - App roles (allowed member type *Users/Groups*), values must match `ENTRA_ROLE_MAP` in
     `backend/app/core/security.py`:
     `InsureVerify.Admin`, `InsureVerify.ClaimsOfficer`, `InsureVerify.ClaimsAnalyst`,
     `InsureVerify.FraudInvestigator`, `InsureVerify.Auditor`, `InsureVerify.Viewer`.
   - Assign users/groups to roles in *Enterprise applications → Users and groups*.
   - Set `accessTokenAcceptedVersion` to `2` in the manifest.
2. **SPA registration** (`InsureVerify Web`)
   - Platform: Single-page application, redirect URI = frontend origin.
   - API permissions → the `access_as_user` scope of the API registration (grant admin consent).
3. Backend env: `AUTH_MODE=entra`, `ENTRA_TENANT_ID`, `ENTRA_CLIENT_ID=<api-client-id>`, `ENVIRONMENT=production`.
4. Frontend build args: `NEXT_PUBLIC_AUTH_MODE=entra`, `NEXT_PUBLIC_ENTRA_CLIENT_ID=<spa-client-id>`,
   `NEXT_PUBLIC_ENTRA_TENANT_ID`, `NEXT_PUBLIC_ENTRA_API_SCOPE=api://<api-client-id>/access_as_user`.

## Production hardening checklist

- Move document processing to a queue worker (Azure Service Bus / Celery) when volume grows.
- Enable Blob soft-delete + immutability policy for evidence retention.
- Restrict CORS to the frontend origin; terminate TLS at the ingress.
- Ship logs/traces to Application Insights; alert on processing failures.
- Run `alembic upgrade head` as a release step, not on every container start, once you scale out.
