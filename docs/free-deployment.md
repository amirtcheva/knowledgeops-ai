# Free hosted deployment

This guide deploys KnowledgeOps AI without a monthly hosting charge using Render, Neon, Google OpenID Connect, and Groq's free API tier.

## Deployment layout

- **Frontend:** Next.js static export, served directly by Nginx inside the Render container.
- **API:** FastAPI, running behind Nginx in the same Render container.
- **Database:** Neon Free PostgreSQL with the `pgvector` extension.
- **Authentication:** Google OpenID Connect.
- **Rate limiting:** the application's in-memory sliding-window limiter. Redis is intentionally omitted for the single-instance free deployment; counters reset when the API sleeps or restarts.
- **Answer generation:** Groq API Free tier. Model availability and quotas vary; check the current limits in your Groq console.

The frontend and API share one `onrender.com` origin. This is intentional: `onrender.com` is on the Public Suffix List, so separate Render service subdomains must not be assumed to share browser cookies. Nginx serves the frontend at `/` and strips the `/api` prefix before forwarding requests to FastAPI. The API therefore sets its HttpOnly session cookie on the same origin the browser uses for the frontend, with `SameSite=Lax`; no cross-origin or third-party-cookie workaround is needed.

## Free-tier constraints

- The single Render Free Docker Web Service uses 512 MB RAM, spins down after 15 minutes without inbound traffic, and can take about a minute to wake. Render provides 750 free instance-hours per workspace each month.
- Neon Free currently includes 1 GB of database storage, 100 compute-hours per project each month, and 5 GB of egress. Its compute scales to zero after five minutes of inactivity. The project and stored data do not expire after 30 days.
- Groq Free has model-specific request and token limits. Calls stop working when a limit is reached; they do not automatically become paid usage unless you upgrade the Groq account.
- Free tiers are intended for prototypes and personal projects, not a production availability guarantee. Check provider dashboards for current quotas before relying on them.

## 1. Create the Neon database

1. Create a free project at [Neon](https://neon.com/).
2. Open the project connection details and copy the PostgreSQL connection string. Use the direct connection string for this single API instance and retain its SSL requirement (normally `sslmode=require`).
3. The API creates the `vector` extension and tenant schemas during startup. Neon lists `pgvector` as a supported extension.
4. Keep the connection string private. It will be entered directly into the Render API service as `KNOWLEDGEOPS_DATABASE_URL`; do not commit it or paste it into chat.

## 2. Create Google OAuth credentials

1. Open [Google Cloud Console](https://console.cloud.google.com/), create or select a project, and configure the OAuth consent screen.
2. Create an OAuth client ID of type **Web application**.
3. Add this exact Authorized redirect URI:

   `https://knowledgeops-ai-iaxb.onrender.com/api/auth/callback`

4. Copy the OAuth client ID and client secret. They belong in the Render API environment, not in the frontend.

The app uses Google's OIDC discovery document at `https://accounts.google.com/.well-known/openid-configuration`. The deployment uses a verified-email allowlist so you do not have to look up Google's opaque `sub` identifier. Only an email claim with `email_verified=true` is accepted.

## 3. Create a Groq API key

1. Create an account at [Groq Console](https://console.groq.com/).
2. Create an API key while remaining on the Free tier.
3. Add it to the API service as `GROQ_API_KEY`.

Groq's free limits are model-specific and can change. Review [Groq's current rate limits](https://console.groq.com/docs/rate-limits). If the key is absent, the API may fall back to a local Ollama server, which is not included in this hosted deployment; configure the key for working AI answers.

## 4. Deploy the Render Blueprint

1. Open [Render](https://render.com/) and connect your GitHub account.
2. Choose **New → Blueprint**, select `amirtcheva/knowledgeops-ai`, and use the repository's `render.yaml`.
3. When Render asks for unsynchronized environment variables, provide:
   - `KNOWLEDGEOPS_DATABASE_URL`: the Neon PostgreSQL connection string.
   - `KNOWLEDGEOPS_OIDC_CLIENT_ID`: the Google OAuth client ID.
   - `KNOWLEDGEOPS_OIDC_CLIENT_SECRET`: the Google OAuth client secret.
   - `KNOWLEDGEOPS_OIDC_EMAIL_PRINCIPALS`: JSON mapping your Google account email to the initial admin principal, for example:

     ```json
     {"you@example.com":{"tenant_id":"default","subject":"portfolio-admin","role":"admin"}}
     ```

   - `GROQ_API_KEY`: the Groq API key.
4. Render generates `KNOWLEDGEOPS_SESSION_SECRET` automatically. Do not replace it with a short or reusable password.
5. Deploy the single service. The blueprint sets the API callback, CORS origin, and frontend origin to the same Render URL. Nginx routes `/api/*` to FastAPI and serves the static frontend for all other paths.

The expected URLs are:

- Frontend: [https://knowledgeops-ai-iaxb.onrender.com](https://knowledgeops-ai-iaxb.onrender.com)
- API health: [https://knowledgeops-ai-iaxb.onrender.com/api/health](https://knowledgeops-ai-iaxb.onrender.com/api/health)
- API readiness: [https://knowledgeops-ai-iaxb.onrender.com/api/ready](https://knowledgeops-ai-iaxb.onrender.com/api/ready)

## 5. Seed the fictional demo corpus

Render Free Web Services do not provide shell access or one-off jobs. Seed the Neon database from your own computer instead:

```bash
python -m pip install -r requirements.txt
export KNOWLEDGEOPS_DATABASE_URL='YOUR_NEON_CONNECTION_STRING'
python seed_demo.py --tenant-id default --owner-subject portfolio-admin
```

Run the command from the repository root. The seed script creates embeddings locally and writes the fictional Northstar Labs documents to the Neon database. It is idempotent; existing demo filenames are skipped. Do not use `--replace` unless you intend to overwrite them.

## 6. Verify the deployment

1. Open the frontend URL and select **Sign in with SSO**.
2. Sign in with the Google account whose exact email is present in `KNOWLEDGEOPS_OIDC_EMAIL_PRINCIPALS`.
3. Confirm the API returns `{"status":"ok"}` at `/api/health` and a ready response at `/api/ready`.
4. Confirm the demo documents appear, then try a grounded question and inspect its cited sources.
5. Upload a small PDF or TXT file and confirm it appears after refreshing the page.

If login fails, verify the callback URI exactly matches the Google OAuth client, the email is verified in Google's ID token, and the email allowlist JSON is valid. If browser requests fail, verify `CORS_ORIGINS` and `KNOWLEDGEOPS_WEB_ORIGIN` exactly match `https://knowledgeops-ai-iaxb.onrender.com`.

## Operational notes

- The first request after 15 minutes of service inactivity can take about a minute. The first embedding operation can also download the FastEmbed model, so allow extra time for the first upload. The free instance's 512 MB memory limit is tight for an AI API; watch Render memory metrics and treat an out-of-memory restart as a signal to reduce workload or move to a paid instance.
- Render's free service filesystem is ephemeral. Persistent application data belongs in Neon, not in the API container.
- The in-memory rate limiter is suitable only for this single-instance demo. Its counters reset on restarts and are not shared across multiple API instances.
- Keep database credentials, Google client secrets, the session secret, and Groq API keys in provider environment-variable settings. Never commit real values.
- This is a low-cost portfolio demonstration, not a production service with uptime guarantees or a substitute for backups and operational monitoring.
