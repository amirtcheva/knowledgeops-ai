# KnowledgeOps AI architecture

## System overview

```mermaid
flowchart LR
    Browser[Browser] -->|HTTPS| Caddy[Caddy reverse proxy]
    Caddy -->|/| Web[Next.js workspace]
    Caddy -->|/api/*| API[FastAPI]
    Web -->|credentialed API requests| API

    API --> Auth[OIDC sessions / API keys]
    Auth --> RBAC[Role and document ACL enforcement]
    RBAC --> Rate[Redis rate limiter]
    RBAC --> DB[(PostgreSQL tenant schemas)]
    DB --> Vector[(pgvector HNSW index)]
    API --> LocalEmbeddings[FastEmbed]
    API --> Model[Groq or local Ollama]
    API --> Agents[Research workflow and review gate]
    Agents --> DB
    API --> Evaluations[Retrieval / answer / grounding evaluations]
    Evaluations --> DB
    API --> Audit[Audit events and request IDs]
    Audit --> DB
    API -. optional OTLP traces .-> Collector[OpenTelemetry collector]
```

The local development profile uses SQLite and an in-memory rate limiter by default. The production-oriented profile uses PostgreSQL with tenant schemas, pgvector, Redis-backed rate limiting, and Caddy-managed HTTPS.

## Request and authorization flow

1. The browser signs in through OIDC or a service client supplies an API key.
2. The API resolves the verified principal to a tenant, subject, and role.
3. The middleware establishes the tenant database context, enforces role permissions, applies rate limits, assigns a request ID, and records an audit event.
4. Document-level ACLs filter visible content before retrieval. Newly uploaded documents are private to their owner unless explicitly shared.
5. API responses include only content the principal is authorized to read. Workflow and evaluation histories are scoped to their creator, with tenant-admin and reviewer exceptions for their authorized tasks.

## Research workflow

```mermaid
flowchart TD
    Q[Research question] --> Plan[Model-driven query planning]
    Plan --> Retrieve[Multi-query retrieval]
    Retrieve --> Evidence{Evidence found?}
    Evidence -->|No| Recover[One bounded adaptive recovery pass]
    Recover --> Synthesize[Grounded answer synthesis]
    Evidence -->|Yes| Synthesize
    Synthesize --> Review[Deterministic citation reviewer]
    Review --> Status{Citations valid?}
    Status -->|Yes| Complete[Completed]
    Status -->|No| Human[Human review queue]
    Human --> Decision[Reviewer decision]
    Complete --> Persist[Persist plan, evidence, stages, metrics]
    Decision --> Persist
```

The citation reviewer validates source references deterministically; it is not represented as an independent LLM reviewer. Flagged runs can be inspected and approved or rejected by an authenticated reviewer/admin. Workflow traces and review decisions are persisted for later inspection.

## Evaluation layers

- **Retrieval evaluation:** checks whether expected source files appear in top-k results, including unanswerable cases.
- **Answer-quality evaluation:** checks required/forbidden facts and expected evidence using deterministic phrase matching. It is a diagnostic proxy, not semantic proof.
- **Grounding evaluation:** compares an LLM judge's supported/unsupported/uncertain verdict with human-labeled cases. Judge agreement is fallible and should be reviewed for false positives and false negatives.

Evaluation datasets and reports are persisted with principal ownership. The demo corpus and datasets in `demo_docs/` and `evals/demo-*.json` are fictional examples.

## Persistence model

PostgreSQL uses a deterministic schema per tenant. Documents and their embeddings, workflow runs, evaluation reports, document grants, review decisions, and audit events are stored in tenant context. pgvector supports native vector similarity search; SQLite remains available for local development. Redis stores shared sliding-window rate-limit counters.

## Deployment and observability

The production-oriented Compose profile exposes only Caddy. Caddy routes the root path to Next.js and strips `/api/` before forwarding API requests to FastAPI. PostgreSQL, Redis, web, and API services are internal to the Compose network.

- `GET /health` checks process liveness.
- `GET /ready` checks database and rate-limiter availability.
- Request IDs and tenant-local audit events support request investigation.
- Optional OpenTelemetry instrumentation exports HTTP spans to an external OTLP/HTTP collector. Tracing is disabled unless configured.

See [SECURITY.md](../SECURITY.md) for the trust boundaries, production limitations, and operator responsibilities.
