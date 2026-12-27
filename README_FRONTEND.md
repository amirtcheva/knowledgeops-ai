# KnowledgeOps AI frontend

The Next.js application provides the web workspace for the FastAPI knowledge engine, including browser-based OIDC sessions when configured.

## Requirements
- Node.js 20.9 or later
- Python API running locally (see the main README)

## Run locally
```bash
cp .env.example .env.local
npm install
npm run dev
```

Open http://localhost:3000. The frontend expects the API at `http://localhost:8000` by default. Set `NEXT_PUBLIC_API_BASE_URL` in `.env.local` if it runs elsewhere. For a local tenant-key setup, set `NEXT_PUBLIC_API_KEY` to the matching admin API key so the dashboard can use all features. This value is bundled into browser JavaScript; use it only for local development, never as a production secret.

## Current capabilities
- API health and knowledge-base summary
- PDF/TXT uploads
- Document listing and deletion
- Semantic passage search
- Grounded Q&A with retrieved source context
- Streaming answers and browser-persisted multi-conversation history

### OIDC browser sign-in

When the API has OIDC configured, the shared header controls show **Sign in with SSO**. The browser is redirected to the API's `/auth/login` endpoint; after successful provider authentication, the API redirects back to the configured `KNOWLEDGEOPS_WEB_ORIGIN`. The frontend then sends its HttpOnly session cookie on API calls. Sign-out clears the local API session. Configure the identity provider and API session settings in the main README; the frontend origin must be included exactly in the API's `CORS_ORIGINS` allowlist.

The UI displays the authenticated subject and role. The API remains authoritative for permissions; hiding a control in the browser is never treated as an authorization check. `NEXT_PUBLIC_API_KEY` is retained only for local development and service-free demos. Do not expose the API or frontend publicly until HTTPS, identity-provider settings, exact CORS origins, and the remaining document-level access controls are configured.
