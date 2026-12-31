# KnowledgeOps AI

An AI-powered knowledge operations platform evolving from a document RAG assistant.

## Architecture and security

- [System architecture](docs/architecture.md)
- [Free hosted deployment guide](docs/free-deployment.md)
- [Security model and known limitations](SECURITY.md)

## Current architecture

- **Knowledge engine:** Python document extraction, FastEmbed embeddings, semantic retrieval, and grounded answer generation.
- **AI orchestration:** model-planned multi-query research, bounded adaptive retrieval, citation review, human review gates, and curated retrieval/answer/grounding evaluations.
- **Retrieval infrastructure:** SQLite for local development; PostgreSQL with tenant schemas and native pgvector HNSW similarity search for hosted deployments.
- **API and authorization:** FastAPI with tenant isolation, OIDC sessions, service API keys, principal roles, document-level grants, request IDs, audit events, and Redis-backed distributed rate limiting.
- **Web workspace:** Next.js and React interface for document management, grounded Q&A, Agent Operations, evaluation history, and SSO.
- **Legacy UI:** Streamlit remains available for local development only; it exits when `KNOWLEDGEOPS_ENVIRONMENT` is not `development`.

## Model Context Protocol (MCP)

KnowledgeOps exposes its authenticated knowledge operations as a remote MCP server over Streamable HTTP. The MCP endpoint is:

- Local API: `http://localhost:8000/mcp`
- Render deployment: `https://knowledgeops-ai-iaxb.onrender.com/api/mcp`

The MCP endpoint is mounted inside FastAPI and passes through the same OIDC session/API-key authentication, tenant selection, document-level visibility checks, request audit middleware, and HTTP rate limiting as the REST API. MCP clients must send a valid browser session cookie or a tenant-scoped `X-API-Key`; never embed a production API key in a public client or commit it to source control.

Available tools:

| Tool | Purpose | Access |
|---|---|---|
| `list_knowledge_documents` | List visible documents and chunk counts | Authenticated |
| `search_knowledge` | Semantic search over visible documents with ranked excerpts | Authenticated |
| `ask_knowledge` | Generate a grounded answer with retrieved evidence | Authenticated |
| `run_knowledge_research` | Run and persist the multi-stage research workflow | Operator or admin |
| `get_knowledge_research_run` | Retrieve a saved run visible to the principal | Authenticated |

The research tool also consumes the API's stricter expensive-operation quota. The MCP transport itself does not grant permissions: the authenticated principal's role and document grants determine which data can be read. The MCP tools do not expose document deletion, permission changes, or approval decisions.

For an MCP client that supports Streamable HTTP, configure the endpoint URL above and pass the same tenant-scoped API key used by the REST API in the `X-API-Key` request header, or use a supported OIDC session. Keep credentials in the MCP client's local secret/configuration store. For local development without configured API keys or OIDC, the API's development-only local principal is used; do not expose that mode to the network.

This integration provides MCP interoperability and permission-aware tool access. It does not by itself add LangGraph orchestration, hybrid retrieval, a cross-company connector catalog, or autonomous documentation changes.

## Production-oriented Docker deployment

A separate production Compose profile is provided for a single-host deployment behind Caddy. It runs the Next.js workspace, FastAPI, PostgreSQL with pgvector, Redis, and Caddy as the only publicly exposed service. Caddy terminates HTTPS and routes `/api/*` to FastAPI while serving the web app at the root origin; the API therefore receives same-origin browser requests and can use secure session cookies.

1. Point a DNS A/AAAA record for your domain at the Docker host and allow inbound TCP 80/443 (and UDP 443 for HTTP/3).
2. Copy `.env.production.example` to `.env.production`.
3. Replace every placeholder: domain, database password, OIDC client credentials, session secret, verified issuer/subject mapping, and hosted model API key.
4. Register the exact OIDC callback URL from `KNOWLEDGEOPS_OIDC_REDIRECT_URI` with your identity provider.
5. Start the stack:

```bash
docker compose --env-file .env.production -f docker-compose.production.yml up --build -d
```

Open `https://YOUR_DOMAIN`; the API docs are at `https://YOUR_DOMAIN/api/docs`. Caddy obtains and renews certificates automatically when the domain resolves to the host and ports 80/443 are reachable. PostgreSQL, Redis, FastEmbed cache, and Caddy state persist in named volumes. Stop with `docker compose --env-file .env.production -f docker-compose.production.yml down`; do not add `-v` unless you intend to delete persistent data.

This is a production-oriented single-host starting point, not a managed high-availability deployment. Before handling sensitive production data, configure host firewalls and backups, monitor disk/volume capacity, rotate secrets, restrict SSH, apply OS/container updates, and test database restore procedures. The example env file is a template: never commit the populated `.env.production` file or paste provider secrets into source control. For high availability, use managed PostgreSQL/Redis, a managed secret store, external log/trace aggregation, and multiple application instances behind a load balancer.

## Demo corpus and evaluation pack

The repository includes a small fictional **Northstar Labs** policy corpus and labeled evaluation datasets. The documents are synthetic examples for repeatable demonstrations; they are not real company policies and should not be presented as such.

Seed the documents into the active SQLite or PostgreSQL tenant database:

```bash
# Local API/database
python seed_demo.py --tenant-id default --owner-subject local-developer

# Or, with the local Docker Compose stack already running
docker compose exec api python seed_demo.py --tenant-id default --owner-subject local-developer
```

For an OIDC tenant, use the stable `subject` configured in `KNOWLEDGEOPS_OIDC_PRINCIPALS` (for example, `platform-admin`). The command is idempotent: existing demo filenames are skipped. Add `--replace` only when you intend to replace their content and reset document ownership and grants.

Included datasets:

- `evals/demo-retrieval-dataset.json` — source-ranking cases, including an unanswerable question.
- `evals/demo-answer-dataset.json` — expected facts and forbidden claims for answer-quality evaluation.
- `evals/demo-grounding-dataset.json` — human-labeled supported, unsupported, and uncertain cases for the LLM grounding judge.

Run retrieval and answer-quality evaluations from the repository root:

```bash
python evaluation.py --dataset evals/demo-retrieval-dataset.json --top-k 5 --output evals/demo-retrieval-report.json
python answer_evaluation.py --dataset evals/demo-answer-dataset.json --top-k 5 --output evals/demo-answer-report.json
```

The answer-quality and grounding-judge evaluations call the configured model provider and may incur usage costs. You can also paste the dataset JSON into Agent Operations → Evaluation Lab and choose the matching evaluation type. Inspect individual failures and false positives/negatives; deterministic phrase coverage and judge agreement are diagnostic signals, not proof of semantic correctness.

## Readiness and distributed tracing

`GET /health` is a liveness probe for the API process. `GET /ready` is a readiness probe that checks the active tenant database and configured rate limiter; it returns HTTP 503 when either dependency is unavailable. Both Compose profiles use the readiness endpoint for API health checks.

Optional OpenTelemetry tracing is enabled only when `OTEL_EXPORTER_OTLP_TRACES_ENDPOINT` is configured. Point it at an OTLP/HTTP collector endpoint, for example:

```bash
OTEL_SERVICE_NAME=knowledgeops-ai-api
OTEL_EXPORTER_OTLP_TRACES_ENDPOINT=http://otel-collector:4318/v1/traces
OTEL_EXPORTER_OTLP_HEADERS=authorization=Bearer-your-collector-token
```

The API instruments FastAPI request spans and adds the request ID, tenant ID, and principal role as attributes. It deliberately does not add request bodies, document text, API keys, or principal subjects. No collector is bundled; tracing remains off by default and can be connected to an OpenTelemetry-compatible backend of your choice.

## Portfolio demo walkthrough

1. Start the local stack with `docker compose up --build`.
2. Seed the fictional policy corpus with `docker compose exec api python seed_demo.py --tenant-id default --owner-subject local-developer`.
3. Open `http://localhost:3000` and ask: **"How quickly must a lost company device be reported, and who must be notified?"** Inspect the answer and its cited source.
4. Open **Agent Operations**, run a multi-part research question, and inspect the planned queries, retrieval evidence, workflow stages, citation review, and saved run history.
5. Open **Evaluation Lab** and run the demo retrieval, answer-quality, and grounding datasets. Compare aggregate metrics with individual failed cases rather than treating a single score as proof.
6. Open the document **Access** dialog to inspect ownership and share grants. Sharing targets must be configured tenant principals.
7. Inspect the audit trail and API schemas at `http://localhost:8000/docs`. The `/ready` endpoint reports whether the database and rate limiter are available.

The local profile uses the development principal `local-developer`; OIDC sign-in requires the separate provider configuration described above. For an interview, explain both what the demo proves and the limitations in [SECURITY.md](SECURITY.md).

## Run locally

Requirements: Python 3.10+ and the dependencies in `requirements.txt`.

```bash
python -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
uvicorn api:app --reload
```

The API is available at `http://localhost:8000`; interactive API documentation is at `http://localhost:8000/docs`.

For hosted model responses, set `GROQ_API_KEY` in your local environment. Otherwise, the current RAG module falls back to the configured local Ollama model. Embeddings are generated by FastEmbed and may require a model download on first use.

## Run the full stack with Docker Compose

Docker Compose starts the FastAPI service, Next.js workspace, and a lightweight Redis service. The API waits for Redis health, and the web service waits for the API health check. SQLite data and the FastEmbed model cache live in named volumes.

Requirements: Docker Engine and the Docker Compose plugin.

```bash
docker compose up --build
```

Open the workspace at [http://localhost:3000](http://localhost:3000) and the API docs at [http://localhost:8000/docs](http://localhost:8000/docs). The first API startup may take longer while the embedding model is downloaded. The `knowledgeops-data` and `fastembed-cache` volumes survive container recreation. Stop the stack with `docker compose down`; use `docker compose down -v` only when you intentionally want to delete the persisted database and model cache.

Set `GROQ_API_KEY` in your shell before starting Compose to use hosted answer generation; without it, the API uses the configured local Ollama fallback, which is not included in this Compose stack. You can override the rate limits using the `KNOWLEDGEOPS_RATE_LIMIT_PER_MINUTE`, `KNOWLEDGEOPS_EXPENSIVE_RATE_LIMIT_PER_MINUTE`, and `KNOWLEDGEOPS_RATE_LIMIT_WINDOW_SECONDS` environment variables.

**Development only:** this Compose profile runs the API in development mode without API-key authentication so the browser UI can connect without exposing a secret. It is intended for a local machine, not a public server. Do not change it to production or expose the ports publicly without first implementing a server-side identity/session gateway and the remaining production security controls. The API database path is configurable with `KNOWLEDGEOPS_DB_PATH`; the container stores it under the persistent data volume.


Set `CORS_ORIGINS` to a comma-separated list of trusted frontend origins if your frontend runs somewhere other than the local defaults.

### Document-level permissions and principal-owned runs

New uploads are private to the authenticated uploader by default. The uploader is recorded as the document owner. Owners and tenant admins can grant another principal `read` or `write` access and revoke shared grants. Tenant admins can always access and manage every document in their tenant. A writer can read and manage grants for a document but cannot change its owner. Document deletion is limited to the owner, a writer, or a tenant admin.

Document visibility is enforced by the API before listing, semantic search, Q&A, streaming answers, research workflows, and retrieval/answer evaluations. Workflow and evaluation history is scoped to the principal that created it, with tenant admins able to inspect all runs. Existing documents and historical runs created before this migration are marked as legacy and remain tenant-shared for backwards compatibility; admins can review and re-upload documents to establish explicit ownership.

Document access API:

- `GET /documents/{filename}/permissions` — list grants (owner, writer, or admin).
- `POST /documents/{filename}/permissions` with `{"subject":"bob","permission":"read"}` — grant `read` or `write`.
- `DELETE /documents/{filename}/permissions/{subject}` — revoke a non-owner grant.
- `DELETE /documents/{filename}` — delete a document if the caller is its owner, writer, or tenant admin.

Principal IDs are the stable `subject` values from API-key or OIDC principal configuration. This is an application-level ACL within a tenant schema, not a replacement for database isolation, encryption at rest, or a centralized identity lifecycle. Review grants when disabling a principal; automated identity deprovisioning is not yet implemented.

### OpenID Connect sign-in

The API supports an optional OIDC authorization-code flow for browser users. Configure the provider's HTTPS discovery URL, client ID/secret, exact callback URL, a random session signing secret (at least 32 characters), and an explicit allowlist mapping each verified `issuer|subject` pair to a tenant, stable application subject, and role. The API validates the OIDC response through Authlib, maps only allowlisted identities, and stores only the mapped principal in an HttpOnly, signed session cookie; access and ID tokens are not stored in the application session. Identity allowlists can use the exact verified `issuer|subject` pair or an explicitly allowlisted email address; email mappings are accepted only when the provider asserts `email_verified=true`.

Required server-side settings:

```bash
KNOWLEDGEOPS_OIDC_DISCOVERY_URL=https://identity.example.com/.well-known/openid-configuration
KNOWLEDGEOPS_OIDC_CLIENT_ID=...
KNOWLEDGEOPS_OIDC_CLIENT_SECRET=...
KNOWLEDGEOPS_OIDC_REDIRECT_URI=https://api.example.com/auth/callback
KNOWLEDGEOPS_SESSION_SECRET=<random secret of at least 32 characters>
KNOWLEDGEOPS_WEB_ORIGIN=https://app.example.com
KNOWLEDGEOPS_OIDC_PRINCIPALS={"https://identity.example.com|provider-subject":{"tenant_id":"acme","subject":"alice","role":"admin"}}
# Alternative to the issuer|subject mapping; only verified provider emails are accepted.
KNOWLEDGEOPS_OIDC_EMAIL_PRINCIPALS={"alice@example.com":{"tenant_id":"acme","subject":"alice","role":"admin"}}
```

Start sign-in at `GET /auth/login`; the provider must register the exact callback URI. `GET /auth/me` returns the mapped principal and authentication method. `POST /auth/logout` clears the local session; it does not claim provider-wide single logout. Configure `CORS_ORIGINS` to the exact frontend origin. State-changing requests authenticated by an OIDC session require an `Origin` header that exactly matches this allowlist; missing and untrusted origins are rejected. In production the session cookie is Secure and HttpOnly. If the frontend and API are on different sites, configure HTTPS and `KNOWLEDGEOPS_SESSION_SAME_SITE=none`; keep the API CORS allowlist narrow. Docker Compose forwards the OIDC/session environment variables to the API container.

API keys remain available for service-to-service callers and backward compatibility. OIDC is an opt-in browser sign-in path, not an automatic identity-provider provisioning system: users must be explicitly mapped before they can access a tenant. Document-level grants are enforced for newly uploaded content and principal-owned workflow/evaluation history. Existing records remain tenant-shared for backwards compatibility until an administrator reassigns or re-uploads them. Identity-provider tenant mappings and production deployment secrets must be configured for each deployment.

### API authentication, roles, and tenant isolation

The API accepts tenant-scoped principal keys through the server-side `KNOWLEDGEOPS_API_KEYS` environment variable. Each principal has a unique key, a stable `subject` identifier, and one role. Keys must be unique and at least 32 characters. Send the key in the `X-API-Key` header.

```bash
export KNOWLEDGEOPS_ENVIRONMENT=production
export KNOWLEDGEOPS_API_KEYS='{
  "default": [
    {"key":"replace-with-a-long-random-admin-secret","subject":"platform-admin","role":"admin"},
    {"key":"replace-with-a-different-long-operator-secret","subject":"research-operator","role":"operator"},
    {"key":"replace-with-a-different-long-reviewer-secret","subject":"compliance-reviewer","role":"reviewer"},
    {"key":"replace-with-a-different-long-viewer-secret","subject":"read-only-analyst","role":"viewer"}
  ],
  "team-a": [
    {"key":"use-a-separate-tenant-specific-secret-of-32-chars","subject":"team-a-admin","role":"admin"}
  ]
}'
```

| Role | Permissions |
|---|---|
| `viewer` | Read documents, search, ask questions, and inspect workflow/evaluation history |
| `operator` | Viewer permissions plus upload/delete documents, run research workflows, and run evaluations |
| `reviewer` | Viewer permissions plus inspect the pending-review queue and approve/reject flagged workflows |
| `admin` | All permissions, including audit-history access |

The review endpoint records the configured principal subject as `reviewer_id`; it no longer accepts reviewer identity from the request body. Existing review databases are migrated with `reviewer_id = "legacy"` for decisions made before this change. The older `{"tenant":"secret"}` configuration format remains supported as a single `admin` service principal, but explicit principal lists are recommended.

All documents, workflow runs, evaluation reports, and review decisions are stored in a separate SQLite database file for the authenticated tenant. The existing `knowledge_base.db` remains the `default` tenant's database; other tenant databases use a tenant-specific filename. A tenant cannot access another tenant's records by changing a document name or run ID.

### Optional PostgreSQL storage backend

Set `KNOWLEDGEOPS_DATABASE_URL` on the API server to a PostgreSQL connection URL (for example, `postgresql://knowledgeops:password@db-host:5432/knowledgeops`). Leave it unset to keep using SQLite. When PostgreSQL is selected, the API creates a separate, deterministically named PostgreSQL schema for each validated tenant ID and runs the same storage initialization and backward-compatible column checks inside that schema. The API database role needs permission to connect to the database and create schemas/tables/indexes. PostgreSQL also needs the `vector` extension available and the API role must be allowed to create it (or an administrator must pre-install it in `public`). On PostgreSQL, embeddings are stored in a native `vector(384)` column with an HNSW cosine index; SQLite continues to store the original embedding JSON. The current FastEmbed model (`BAAI/bge-small-en-v1.5`) produces the expected 384 dimensions.

The PostgreSQL integration tests run against PostgreSQL 16 with pgvector in CI and verify native cosine similarity retrieval as well as tenant isolation. They verify document/workflow persistence and that one tenant schema cannot read another tenant's records. PostgreSQL is an optional backend at this stage; **existing SQLite files are not automatically copied or migrated** when changing the connection URL. Keep a backup and continue using the SQLite URL/path until a deliberate data migration has been performed. See [MIGRATIONS.md](MIGRATIONS.md) for the dry-run and explicit SQLite-to-PostgreSQL migration procedure. The public `/health` endpoint and API schema documentation are exempt from API-key authentication; data and workflow endpoints require a valid key whenever keys are configured.

For local development, `KNOWLEDGEOPS_ENVIRONMENT` defaults to `development`. If no API keys are configured, requests use the `default` tenant with a local `admin` principal and the server logs a warning. This bypass is for localhost development only. Any other environment requires configured keys and fails closed if they are missing.

The browser frontend can send a local development key using `NEXT_PUBLIC_API_KEY` in `.env.local`. Use an `admin` key for all dashboard actions. **That variable is embedded in the browser bundle and is not a production secret.** Do not deploy a public frontend with a tenant API key compiled into it. A production deployment still needs a real identity provider or server-side session layer, secure key provisioning/rotation, HTTPS, per-document authorization, and centralized audit controls. These static API keys assign a subject and role but do not provide interactive sign-in, expiring sessions, or protection against a user sharing their key.
## API endpoints

| Method | Endpoint | Purpose |
|---|---|---|
| GET | `/health` | Public health check |
| GET | `/auth/me` | Return the authenticated tenant, principal subject, and role |
| GET | `/audit/events` | List tenant-local request audit events (admin only; supports pagination and subject filtering) |
| GET | `/documents` | List indexed documents and chunk counts |
| POST | `/documents` | Upload PDF/TXT files and index their chunks |
| DELETE | `/documents/{filename}` | Delete a document |
| POST | `/search` | Semantic search |
| POST | `/ask` | Retrieve evidence and generate a grounded answer |
| POST | `/workflows/research` | Plan multi-query research, retrieve and deduplicate evidence, synthesize an answer, review citations, and persist the execution trace |
| POST | `/evaluations/run` | Run and persist a curated retrieval, answer-quality, or LLM-judge evaluation |
| GET | `/evaluations/runs` | List recent saved evaluation runs (supports `limit` and `offset`) |
| GET | `/evaluations/runs/{run_id}` | Retrieve a complete saved evaluation report |
| GET | `/workflows/runs` | List recent workflow runs (supports `limit` and `offset`) |
| GET | `/workflows/runs/{run_id}` | Retrieve a complete saved workflow execution |
| GET | `/workflows/reviews/pending` | List workflow runs blocked by citation quality checks and awaiting a human decision |
| POST | `/workflows/runs/{run_id}/review` | Record one final human approval or rejection for a flagged workflow run |

## Planned research orchestration

The research workflow starts with a model-driven planning agent that converts a question into up to three focused document-search queries. A retrieval tool executes each query, merges duplicate passages, and keeps the highest-scoring evidence. The synthesis agent answers from that evidence, and a deterministic citation reviewer checks that cited filenames were actually retrieved. If the planning model is unavailable or returns invalid output, the workflow records a fallback stage and searches with the original question instead. If the initial retrieval pass returns no evidence, a bounded recovery agent asks the planner for alternative terminology and performs one additional retrieval pass; it does not loop indefinitely.

The planned queries are included in the saved workflow trace and displayed in Agent Operations. Planning and the optional recovery pass add model calls and may add latency or provider usage. The recovery pass runs only after an empty first retrieval pass and is capped at one attempt. The workflow first checks citation filenames deterministically, then uses a configured LLM reviewer to classify answer claims as supported, unsupported, or uncertain against the retrieved excerpts. The run is marked for human review if the judge flags claims or is unavailable. This model-based check is fallible and advisory—not proof of correctness—and adds a model call, latency, and provider usage to runs that pass the citation check.

## Retrieval evaluation

KnowledgeOps includes an offline retrieval evaluation harness. It compares ranked search results against a curated set of expected source filenames, reporting:

- **Hit rate@k:** share of answerable questions where at least one relevant source appears in the top k results.
- **Mean reciprocal rank (MRR):** rewards relevant sources appearing earlier in the ranked results.
- **Abstention accuracy:** share of intentionally unanswerable questions for which retrieval returns no passages.
- **Overall case pass rate:** share of all cases meeting their retrieval expectation.

Create a dataset from the template in `evals/dataset.example.json`. Replace the sample questions and filenames with questions and exact filenames from your own indexed corpus. An empty `relevant_sources` array marks an intentionally unanswerable question.

```bash
python evaluation.py --dataset evals/my-dataset.json --top-k 5 --output evals/report.json
```

The harness uses the currently indexed documents and embeddings. It does not call the answer-generation model, so retrieval experiments are repeatable without LLM token costs. A passing retrieval case is not proof that the generated answer is correct or faithful.

## Answer-quality evaluation

The answer evaluation harness runs retrieval and answer generation against a curated dataset, then reports:

- **Required-fact coverage:** fraction of expected fact phrases present in generated answers.
- **Answerable-case pass rate:** cases containing all required phrases, no forbidden phrases, and citations that match retrieved source filenames.
- **Citation validity rate:** fraction of generated citations that refer to a retrieved source.
- **Abstention accuracy:** share of intentionally unanswerable cases where retrieval returns no evidence and the assistant uses its standard abstention response.
- **Overall case pass rate:** share of all cases meeting the deterministic checks.

Create a dataset from `evals/answer-dataset.example.json`. Replace the sample content with questions, exact source filenames, required fact phrases, and optional forbidden phrases grounded in your own corpus.

```bash
python answer_evaluation.py --dataset evals/my-answer-dataset.json --top-k 5 --output evals/answer-report.json
```

This harness invokes the configured answer-generation provider for answerable cases and may incur model usage costs. Its fact checks use normalized phrase matching, not semantic interpretation. It is an explicit, reproducible quality proxy—not an LLM judge and not proof of factual correctness, completeness, or faithfulness. Human review remains necessary. The live research workflow also runs a separate LLM evidence-grounding review after citation filename validation; judge failures fail closed to `needs_review`, and the model's verdict is advisory rather than proof.


## Grounding-judge evaluation

The Evaluation Lab can test the LLM grounding reviewer independently of retrieval and answer generation. Each curated case supplies a question, a candidate answer, evidence excerpts, and a human-labeled expected verdict (`supported`, `unsupported`, or `uncertain`). The report includes overall agreement, per-verdict precision and recall, a confusion matrix, and per-case reviewer reasoning.

Start from `evals/grounding-dataset.example.json`, replace the examples with representative, human-reviewed cases, and run the **LLM judge** evaluation mode in `/agents/evaluations`. This mode does not require indexed documents because each case includes its evidence. It calls the configured reviewer model and may incur usage costs.

Use a held-out dataset and inspect false positives and false negatives before relying on the reviewer. Agreement on a small or unrepresentative dataset is not evidence of general reliability; the judge remains an advisory signal and human review is still required.

## Evaluation dashboard

The Agent Operations workflow includes a human review gate for runs whose citation checks fail or retrieve no evidence. Use `GET /workflows/reviews/pending` to list flagged runs and `POST /workflows/runs/{run_id}/review` with an `approved` or `rejected` decision and optional note to record a final decision. A run can receive only one decision. The API requires a `reviewer` or `admin` principal and records the configured subject as the reviewer; historical decisions are marked `legacy`.

Open `/agents/evaluations` from Agent Operations to run retrieval, answer-quality, or LLM-judge evaluations in the browser. Paste or edit a JSON dataset, choose top-k, run the suite, and inspect aggregate metrics and per-case failures. Completed reports are saved to the local SQLite database. The dashboard lists recent runs and can reopen each full report. Evaluation history is local to this single-instance development setup; it is not multi-user storage or a production retention system. Compare like-for-like runs only: retrieval and answer-quality metrics have different meanings, and answer-quality checks remain deterministic phrase-matching proxies.

## Request audit trail

Every authenticated API request receives an `X-Request-ID` response header and writes a tenant-local audit event with the principal subject and role, HTTP method, path, status code, duration, and timestamp. The browser can read the request ID because it is exposed through CORS. The `GET /audit/events` endpoint is restricted to `admin` principals and supports `limit`, `offset`, and an optional `subject` filter.

Audit records deliberately exclude request bodies, document contents, API keys, and other headers. Public health/schema requests and CORS preflight requests are not recorded. Requests with invalid API keys cannot be attributed to a tenant and are written to server logs instead. Audit records are stored in the tenant's local SQLite file; they are useful for development traceability but are not tamper-proof, centralized, or a substitute for production SIEM/audit infrastructure.

## API rate limiting and abuse protection

Authenticated requests are rate-limited independently by tenant and configured principal. The default general API budget is 120 requests per 60 seconds; document uploads, answer generation, research workflows, and evaluation runs use a tighter default budget of 10 requests per 60 seconds. Configure these values on the API server with:

```bash
export KNOWLEDGEOPS_RATE_LIMIT_PER_MINUTE=120
export KNOWLEDGEOPS_EXPENSIVE_RATE_LIMIT_PER_MINUTE=10
export KNOWLEDGEOPS_RATE_LIMIT_WINDOW_SECONDS=60
```

A rejected request returns HTTP 429 with `Retry-After`, `X-RateLimit-Limit`, `X-RateLimit-Remaining`, and `X-RateLimit-Reset` headers. Rate-limited requests include the request ID and are recorded in the tenant-local audit trail. Public health/schema endpoints, CORS preflight, and unauthenticated requests are not charged against a principal's budget.

By default, counters use bounded, thread-safe process memory. That mode protects one API process only; counters are not shared across workers or instances and reset when the process restarts. For shared quotas, configure the Redis backend on the API server:

```bash
export KNOWLEDGEOPS_RATE_LIMIT_BACKEND=redis
export KNOWLEDGEOPS_REDIS_URL=redis://redis:6379/0
docker compose up --build
```

For an API process run directly on the host instead of in Compose, use `redis://localhost:6379/0` for the URL. The Redis implementation uses an atomic Lua script and sorted-set sliding windows, so concurrent API workers share the same tenant/principal budgets. The API fails closed with HTTP 503 if Redis is unavailable rather than silently bypassing rate limits. Redis stores only hashed bucket keys and request timestamps; it does not persist rate-limit counters across Redis restarts. The Compose stack includes a Redis service and waits for it to become healthy. Use a managed Redis service with authentication, TLS, network restrictions, and suitable availability settings outside local development.

## Security status

The API now supports tenant-scoped API-key authentication, configured principal subjects and roles, separate local SQLite files per tenant, reviewer attribution on workflow decisions, and tenant-local request audit events with response request IDs. Production-mode startup fails if API keys are missing; the unauthenticated default-tenant mode is limited to local development. API keys are compared without storing them in the database, and request tenant context is isolated across concurrent requests.

This is a security foundation, not a production security certification. The legacy Streamlit UI is disabled outside development because it accesses the default tenant's storage directly. Static API keys do not provide interactive sign-in, expiring sessions, or strong proof that the configured subject is the human using the key. Per-document permissions, identity-provider integration, secure key rotation, distributed rate limiting, tamper-resistant centralized audit logging, and production-grade shared database controls remain outstanding. The frontend's `NEXT_PUBLIC_API_KEY` is browser-visible and must only be used for local development. Do not expose the current deployment publicly until a server-side identity/session layer or trusted gateway and the remaining production controls are in place. Do not commit API keys or local database files.
## Roadmap

1. Extract and expose the existing knowledge engine through a stable API.
2. Build the React + TypeScript application.
3. Expand the research workflow with richer agent orchestration, human approvals, and durable run history.
4. Add measurable retrieval and answer-quality evaluation, then surface evaluation trends in Agent Operations.
5. Move persistence to PostgreSQL/pgvector and integrate OIDC/SSO, per-document authorization, secure credential rotation, distributed rate limiting, and production-grade audit controls.
6. Add production tracing and deployment automation.
