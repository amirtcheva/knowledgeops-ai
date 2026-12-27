# Security model and operational limitations

KnowledgeOps AI includes application-level security controls intended for a portfolio demonstration and a production-oriented single-host deployment. This document describes the controls that exist and the limitations that remain. It is not a security certification, compliance attestation, or guarantee that a deployment is safe for every data classification.

## Authentication

- Browser users can authenticate through an OpenID Connect authorization-code flow.
- The API validates the provider response through Authlib and maps verified `issuer|subject` identities through an explicit tenant allowlist.
- The application stores only the mapped principal in a signed, HttpOnly session cookie. Production cookies are Secure.
- State-changing requests authenticated by an OIDC session require an `Origin` header that exactly matches `CORS_ORIGINS`. Logout is an authenticated POST.
- Service-to-service clients can use tenant-scoped API keys in the `X-API-Key` header.
- The browser-visible `NEXT_PUBLIC_API_KEY` setting is for local development only. Never place a production secret in a `NEXT_PUBLIC_*` variable.

OIDC identities are manually mapped. There is no SCIM provisioning, automatic group-to-role synchronization, provider-wide single logout, or automated user deprovisioning.

## Authorization and tenant boundaries

- API roles are `admin`, `operator`, `reviewer`, and `viewer`; authorization is enforced by the API, not trusted to frontend visibility.
- Newly uploaded documents are owned by the authenticated uploader. Owners and tenant admins can grant read or write access to configured principals.
- Document visibility is enforced before listing, semantic search, Q&A, streaming, research workflows, and evaluations.
- Workflow and evaluation history is scoped to its creator. Tenant admins can inspect tenant-wide history; reviewers can inspect flagged runs awaiting review.
- Existing documents and historical runs created before ownership was introduced remain tenant-shared for backward compatibility. Administrators should review and re-upload legacy documents to establish explicit ownership.

PostgreSQL uses a separate schema per tenant, and the application selects the schema using the authenticated tenant context. This is application-level isolation inside a shared database, not separate database instances or separate database roles per tenant. Database credentials and network access remain part of the trusted computing boundary.

## Abuse protection and audit

- Rate limits are scoped by tenant and principal. Redis provides shared quotas across API workers; the in-memory backend is for local development.
- The API fails closed with HTTP 503 if the configured Redis rate limiter is unavailable.
- Authenticated requests receive an `X-Request-ID` and create tenant-local audit events with principal, role, method, path, status, and duration.
- Audit records deliberately exclude request bodies, document contents, API keys, and arbitrary headers.
- Audit writes are best effort and stored in the same tenant database. They are not tamper-proof or independently replicated.

Optional OpenTelemetry traces can be exported to an OTLP/HTTP collector. The application adds request ID, tenant ID, and role attributes, but does not add request bodies, document text, API keys, or principal subjects.

## Secrets, transport, and deployment

- Keep `.env.production` out of source control. Store production values in a managed secret store where available.
- Use a long random `KNOWLEDGEOPS_SESSION_SECRET`, unique API keys, a strong URL-safe database password, and provider credentials with least privilege.
- The production-oriented Compose profile exposes Caddy on ports 80/443; API, web, PostgreSQL, and Redis are internal services.
- Caddy terminates HTTPS. The API and web containers run as unprivileged users.
- PostgreSQL, Redis, model cache, and Caddy state use persistent volumes.
- `/health` is a liveness probe; `/ready` checks the active tenant database and rate limiter.

Local `docker compose up` runs the API in development mode without API-key authentication. Bind it to a trusted local environment only; do not expose that profile publicly.

## Data and model-provider considerations

Documents, chunks, embeddings, workflow answers, retrieved source metadata, evaluation reports, review decisions, and audit metadata may be persisted. Deleting a document removes its indexed chunks and access grants, but it does not automatically purge historical workflow/evaluation reports that may contain answer text or source metadata.

FastEmbed generates embeddings locally. Answer generation and the grounding judge may send questions and retrieved evidence to the configured model provider (for example, Groq) or to a locally hosted Ollama service. Review the provider's data-processing and retention terms before using confidential or regulated information. Do not use synthetic demo policies as real company guidance.

Application-level encryption of document content is not implemented. Protect database and backup volumes with the encryption controls of the host or managed database provider. Configure backups and test restoration before relying on the system for important data.

## Known limitations

The production Compose profile is a single-host starting point, not a high-availability deployment. The project does not currently provide:

- Managed secret storage or automated API-key rotation.
- SCIM, automatic identity lifecycle management, or IdP group synchronization.
- Separate database credentials/instances per tenant.
- Tamper-proof centralized audit retention.
- Automated backup scheduling, disaster recovery orchestration, or multi-region failover.
- Data-retention policies or automatic deletion of historical workflow/evaluation content.
- A full enterprise policy engine for arbitrary per-document actions.

Treat these as explicit deployment and product work items, not as implemented features.
