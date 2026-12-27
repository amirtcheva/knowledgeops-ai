# KnowledgeOps AI frontend

The Next.js workspace provides the user interface for the FastAPI knowledge engine, including document management, semantic search, grounded Q&A, Agent Operations, and evaluation workflows.

## Requirements

- Node.js 20.9 or later
- Python API running locally (see the main README)

## Run locally

```bash
cp .env.example .env.local
npm install
npm run dev
```

Open http://localhost:3000. The frontend expects the API at `http://localhost:8000` by default. Set `NEXT_PUBLIC_API_BASE_URL` in `.env.local` if it runs elsewhere.

For local development only, `NEXT_PUBLIC_API_KEY` can be set to a tenant API key. This value is bundled into browser JavaScript and must never contain a production secret. Browser API requests include credentials so the API's HttpOnly OIDC session cookie can be sent.

## Current capabilities

- API health and knowledge-base summary
- PDF/TXT uploads and document listing
- Document-level sharing and access revocation for owners and tenant admins
- Semantic passage search
- Grounded Q&A with retrieved source context
- Streaming answers and browser-persisted multi-conversation history
- Agent Operations with research workflow traces and human review
- Evaluation Lab with retrieval, answer-quality, and grounding evaluations
- Browser SSO sign-in and sign-out when OIDC is configured

## OIDC browser sign-in

When the API has OIDC configured, the shared header controls show **Sign in with SSO**. The browser is redirected to the API's `/auth/login` endpoint; after successful provider authentication, the API redirects to the configured `KNOWLEDGEOPS_WEB_ORIGIN`. The frontend sends its HttpOnly session cookie on API requests. Sign-out clears the local API session.

Configure the identity provider and API session settings in the main README. The frontend origin must be included exactly in the API's `CORS_ORIGINS` allowlist. API keys remain available for service-to-service clients and local development only.

## Document access management

Owners and tenant admins can open **Access** on a document to share it with another configured tenant principal. Enter the exact stable subject from the API's API-key or OIDC principal mapping and choose read access or document-management access. The API validates the target subject and enforces permissions independently of the UI. Read-only recipients can search and ask questions using the document, but cannot delete or reshare it.

The API remains authoritative for permissions; hiding a control in the browser is never treated as an authorization check. Legacy documents created before document ownership was introduced remain tenant-shared for backwards compatibility and can be managed by tenant admins.

## Production notes

Do not expose the frontend or API publicly until HTTPS, identity-provider settings, exact CORS origins, server-side secrets, and a production deployment configuration are in place. Never use `NEXT_PUBLIC_API_KEY` for a production secret. Review the main README for the remaining operational security requirements.
