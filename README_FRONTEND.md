# KnowledgeOps AI frontend

The Next.js application provides the first web workspace for the existing FastAPI knowledge engine.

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

This is an early local-development UI. The API supports tenant API keys and isolated local SQLite files, but the frontend does not provide user sign-in or per-user roles. Do not expose it publicly; `NEXT_PUBLIC_API_KEY` is browser-visible and is only a local-development convenience.
