# Deployment Guide

Production uses six pieces in this order:

1. MongoDB Atlas (document storage and vector search)
2. Neo4j AuraDB (graph database)
3. Upstash Redis (streams, query cache, refresh tokens)
4. Render (FastAPI backend)
5. Vercel (React frontend)
6. Run the Blueprint Part 6.1 demo script

Follow the order below. Do not skip the Atlas index wait in step 1.

## Local development (quick reference)

```bash
cp .env.example .env
docker compose up -d mongodb neo4j redis ollama
make migrate
make seed
make dev
# Frontend: cd frontend && npm install && npm run dev
```

Local `.env` values use Docker service names (`mongodb`, `neo4j`, `redis`,
`ollama`). Do not copy those hostnames to Render; use the cloud URLs from
the steps below.

## 1. MongoDB Atlas

1. Create a free M0 cluster in the region nearest Render.
2. Create a database user with read/write access to the `omnirag` database.
3. Add Render's outbound IPs to Network Access. Render free has no fixed
   outbound IP, so allow `0.0.0.0/0` unless the account has static egress.
   Keep the database user password strong because the cluster is reachable
   from the internet.
4. Copy the connection string and keep the database name `omnirag`:
   `mongodb+srv://<user>:<password>@<cluster>.mongodb.net/omnirag?retryWrites=true&w=majority`
5. In Atlas, create the `omnirag` database and the `embeddings` collection
   (it can be empty).
6. Create the Vector Search index on `omnirag.embeddings`:

   - Atlas UI: **Atlas Search** → **Create Search Index** → **Vector Search**
     → **JSON editor**.
   - Name: `embeddings_vector_index`
   - Definition:

   ```json
   {
     "name": "embeddings_vector_index",
     "type": "vectorSearch",
     "definition": {
       "fields": [
         {
           "type": "vector",
           "numDimensions": 384,
           "path": "embedding",
           "similarity": "cosine"
         }
       ]
     }
   }
   ```

7. Wait until the index status is **Active** (Atlas shows `READY`) before
   moving on. Initial activation can take several minutes.
   `app/database/mongodb.py::ensure_vector_search_index()` creates this same
   index; the migration in step 4 treats an existing index as success.

## 2. Neo4j Aura

1. Create an **AuraDB Free** instance and save the credentials file.
2. Record:
   - `NEO4J_URI` (for example `neo4j+s://<id>.databases.neo4j.io`)
   - `NEO4J_USERNAME` (`neo4j`)
   - `NEO4J_PASSWORD` (the generated password)
3. Do not open Cypher manually yet. Step 4 runs `apply_schema()` against this
   instance. The schema script was verified against Neo4j `4.4.48` and
   `5.26.35` (local runs below); CI now runs the same check in a matrix
   against `neo4j:4.4` and `neo4j:5`.
4. Aura Free pauses after inactivity. The keepalive workflow in step 5 wakes
   the graph every 2 days.

## 3. Upstash Redis

1. Create a free Redis database in a region close to Render.
2. Copy the TLS connection URL:
   `rediss://default:<password>@<host>:6379`
3. This one Redis instance holds the ingestion stream, dead-letter stream,
   query cache, agent-status pub/sub channel, and refresh tokens.
4. Free limit note: production polling uses about 173K commands/month
   (DEP-1 measurement). The keepalive workflow adds about 2 Redis commands
   every 2 days (about 60/month). Both stay below the 500K/month free limit.

## 4. Render (API)

### Service settings

Use the repository `render.yaml` blueprint, or create the web service with
the same values:

- **Runtime:** Python 3.12
- **Root directory:** `.`
- **Build command:** `pip install -r requirements.txt`
- **Start command:** `gunicorn app.server:app -k uvicorn.workers.UvicornWorker --workers 1 --timeout 120 --bind 0.0.0.0:$PORT`
- **Health check path:** `/api/v1/health`
- **Plan:** Free (512 MB)

One gunicorn worker is deliberate. The FastEmbed model is in-process, and
DEP-2 measured a 372.4 MB worker peak and 430.1 MiB container peak. A second
worker would double the memory and exceed Render free. `--timeout 120` covers
the measured ~35 s cold-start model download on an empty cache.

Render sets `PORT` itself; the start command binds `$PORT`. Do not add `PORT`
to the Render dashboard or `render.yaml`.

### Environment variables

Every variable from `.env.example` except Render-provided `PORT` is declared in
`render.yaml`. Set these production values:

| Variable | Production value / note |
|---|---|
| `MONGODB_URI` | Atlas connection string from step 1 (database `omnirag`) |
| `NEO4J_URI` | Aura URI from step 2 (`neo4j+s://...`) |
| `NEO4J_USERNAME` | `neo4j` |
| `NEO4J_PASSWORD` | Aura password |
| `REDIS_URL` | Upstash TLS URL from step 3 (`rediss://...`) |
| `NVIDIA_API_KEY` | NVIDIA key, or empty to use the rule-based classifier |
| `NVIDIA_BASE_URL` | `https://integrate.api.nvidia.com/v1` |
| `NVIDIA_MODEL_FAST` | `nvidia/nemotron-3.5-lightning-30b-a3b` |
| `NVIDIA_MODEL_SMART` | `nvidia/nemotron-3-ultra-550b-a55b` |
| `OLLAMA_BASE_URL` | `http://127.0.0.1:11434` (Ollama is not deployed; required setting, unreachable placeholder) |
| `ALLOW_EXTERNAL_LLM_WITHOUT_OLLAMA` | `false` (safe default; see decision below) |
| `WEB_FALLBACK_ENABLED` | `false` |
| `NOVADA_API_KEY` | empty unless web fallback is enabled |
| `WEB_SEARCH_TIMEOUT_SECONDS` | `5` |
| `WEB_SEARCH_MAX_RESULTS` | `5` |
| `GOOGLE_CLIENT_ID` | Google OAuth client ID |
| `GOOGLE_CLIENT_SECRET` | Google OAuth client secret |
| `GOOGLE_REDIRECT_URI` | `https://<vercel-domain>/auth/callback` (set after step 5) |
| `ALLOWED_EMAILS` | at least one allowed email; an empty allowlist refuses sign-in in production |
| `ALLOWED_DOMAINS` | optional comma-separated domain allowlist |
| `GOOGLE_ALLOWED_EMAILS` / `GOOGLE_ALLOWED_DOMAINS` | optional second allowlist; otherwise empty |
| `JWT_PRIVATE_KEY` | RS256 private PEM (generate below) |
| `JWT_PUBLIC_KEY` | RS256 public PEM |
| `JWT_ALGORITHM` | `RS256` |
| `JWT_ACCESS_TOKEN_EXPIRY_MINUTES` | `15` |
| `JWT_REFRESH_TOKEN_EXPIRY_DAYS` | `7` |
| `GITHUB_WEBHOOK_SECRET` | random shared secret for GitHub webhooks |
| `SLACK_SIGNING_SECRET` | Slack signing secret |
| `SLACK_BOT_TOKEN` | optional; empty disables Slack `users.info` lookup |
| `SLACK_USER_MAP` | optional JSON map of Slack id to display name |
| `GRAPH_EXPANSION_HOPS` | `2` |
| `KTD_INACTIVITY_DAYS` | `14` |
| `FRONTEND_URL` | `https://<vercel-domain>` (set after step 5) |
| `LOG_LEVEL` | `INFO` |
| `NODE_ENV` | `production` |
| `RATE_LIMIT_ENABLED` | `true` |

Generate the JWT key pair outside the repository and paste both PEM values
into Render. Never commit the PEM files.

```bash
openssl genrsa -out jwt_private.pem 2048
openssl rsa -in jwt_private.pem -pubout -out jwt_public.pem
```

**`ALLOW_EXTERNAL_LLM_WITHOUT_OLLAMA` decision (DEP-3):** keep the default
`false` in production. Ollama is not deployed, so the local privacy classifier
is unavailable. With `false`, ingestion logs that external calls are skipped
and uses the deterministic keyword privacy screen plus rule-based
classification/concept extraction; no event text is sent to NVIDIA without
local vetting. Tradeoff: production ingestion gets less LLM enrichment than
local development. Setting it `true` would let NVIDIA run for text the keyword
check did not mark sensitive or HR, which sends unvetted text to an external
service. Set `true` only if that privacy tradeoff is accepted explicitly.

### Deploy and verify

1. Click **Create Web Service** (or **Apply** the blueprint).
2. Wait for `/api/v1/health` to return HTTP 200. In production, expect
   `status: degraded` because `services.ollama` is `unhealthy` (Ollama is not
   deployed); `mongodb`, `neo4j`, and `redis` must be `healthy`. HTTP 200 is
   still returned, so Render's health check passes.
3. Run schema creation, stream creation, and seed data against the cloud
   databases from your machine. Create an untracked local file
   `.env.production` containing the same production variables from the table
   (the app validates all required settings when it starts).

   ```bash
   set -a
   . ./.env.production
   set +a

   python - <<'PY'
   import asyncio
   from app.database.neo4j import close_driver
   from app.database.mongodb import close_client, ensure_vector_search_index
   from app.database.redis import close_client as close_redis
   from app.database.redis import ensure_streams
   from app.database.schema import apply_schema

   async def main() -> None:
       await apply_schema()
       await ensure_vector_search_index()
       await ensure_streams()
       await close_driver()
       await close_client()
       await close_redis()

   asyncio.run(main())
   PY

   python -m app.database.seeds
   ```

   `python -m app.database.seeds` is idempotent and creates the minimal demo
   graph (5 Concepts, 4 Entities, 3 Decisions, 10 Sources, 2 Questions,
   embeddings, and links). It uses the current FastEmbed model and writes
   `embedding_model_version = all-MiniLM-L6-v2@fastembed-0.10.0`.
   If you are reusing an old MongoDB corpus instead of a fresh seed, run
   `python scripts/rebuild_embeddings.py --dry-run` first, then
   `python scripts/rebuild_embeddings.py` without `--dry-run`.

### Uploaded files and Render's ephemeral disk

Nothing writes uploaded files to local disk. `POST /api/v1/ingest/files`
reads at most 10 MB into memory in `app/ingestion/routes.py`; PDF/DOCX bytes
are parsed from `io.BytesIO` in `app/ingestion/file_extractor.py`; the raw
event is stored in MongoDB and the extracted knowledge is written to Neo4j.
The service has no upload directory and no temporary-file writes. Render's
ephemeral filesystem is therefore not used for user uploads.

### GitHub keepalive setup

Add these in the GitHub repository under **Settings → Secrets and variables
→ Actions**:

- Secret `JWT_PRIVATE_KEY`: the same PEM private key as Render's
  `JWT_PRIVATE_KEY` (the API verifies tokens with its matching public key).
- Variable `API_BASE_URL`: `https://<render-service>.onrender.com` (optional;
  the workflow falls back to `https://omnirag-api.onrender.com`).

The workflow `.github/workflows/keepalive.yml` runs at 06:00 UTC every 2 days
(`0 6 */2 * *`) and can be started with `workflow_dispatch`. Each run mints a
5-minute RS256 token and sends an authenticated `POST /api/v1/query` with
`What is PostgreSQL?`. That grounded question reads Neo4j BM25 indexes and
MongoDB Atlas embeddings, keeping Aura Free and Atlas active. Redis cost is
about 2 commands per run (query-cache `GET`, then `SET` on the miss), about
60 commands/month. Enable the workflow on the default branch after this
branch is merged.

## 5. Vercel (frontend)

Create the Vercel project after Render has a URL:

1. Import the repository.
2. **Root Directory:** `frontend`
3. **Framework Preset:** Vite
4. **Install Command:** `npm ci`
5. **Build Command:** `npm run build`
6. **Output Directory:** `dist`
7. Environment variables (Production, and Preview if needed):

   - `VITE_API_URL=https://<render-service>.onrender.com/api/v1`
   - `VITE_GOOGLE_CLIENT_ID=<same Google OAuth client ID>`

   `VITE_API_URL` must include `/api/v1`; the frontend appends endpoint paths
   to it. Redeploy after changing Vite environment variables because they are
   embedded at build time.

8. Once Vercel gives the production domain, finish Google OAuth and Render:
   - Google Cloud Console → OAuth client → add **Authorized JavaScript
     origin** `https://<vercel-domain>` and **Authorized redirect URI**
     `https://<vercel-domain>/auth/callback`.
   - Update Render environment variables:
     `FRONTEND_URL=https://<vercel-domain>`,
     `GOOGLE_REDIRECT_URI=https://<vercel-domain>/auth/callback`.
   - Confirm `ALLOWED_EMAILS` or `ALLOWED_DOMAINS` contains your Google
     account; otherwise production sign-in is refused by design.
   - Redeploy Render after changing the environment.
9. Open the Vercel site and sign in with Google. Ask one question to confirm
   the frontend can reach the Render API with CORS and auth working.

## 6. Run the Blueprint Part 6.1 demo script

Run this only after step 4 (seeded data) and step 5 (signed-in frontend) are
complete. The script is in `docs/OmniRAG-Blueprint-v2.md`, Part 06, **6.1 —
Demo Storyline & Script**, steps 14–22:

14. Open the React dashboard and show the force-directed knowledge graph.
    Every node and link came from GitHub commits, Slack messages, or uploaded
    documents.
15. Click a Decision node. Show its provenance: source, who decided it, when,
    confidence, and related concepts.
16. Move the temporal slider back 3 months and show the reversed Decision
    disappear; move it forward and show it return, then disappear at the
    reversal point.
17. Ask `why did we move away from PostgreSQL` in the query interface. Show
    the streamed answer with citation links to the seeded source.
18. Ask `who knows most about authentication`. Show the expert routing result
    with contribution-weighted scores.
19. Open **Documents** and show an AI-draft Knowledge Transfer Document for
    an inactive contributor; explain that two people must approve it.
20. Approve the document as one user (use a second allowed demo account if
    testing the full two-approval flow); show the approval count change.
21. Open **Team health** / knowledge gaps and show the seeded unanswered
    questions with ask count 4 and the likely expert.
22. Ask `How long did it take to set this up?` and show `/api/v1/health`.
    Local Docker Compose shows all services healthy. Production shows
    `mongodb`, `neo4j`, and `redis` healthy and `ollama` unhealthy (expected,
    because Ollama is not deployed), with overall `status: degraded` and HTTP
    200.

Keep the local Docker Compose demo ready as a backup. Render free spins down
after inactivity: open the site or run the keepalive about 2 minutes before
a live demo.

## CI schema report

`.github/workflows/ci.yml` has a `neo4j-schema` matrix job that starts a
`neo4j:4.4` and a `neo4j:5` service container, applies the schema twice
(idempotency), runs a FULLTEXT query on each of the three indexes, and asserts
that `conceptSearch`, `decisionSearch`, and `sourceSearch` are `ONLINE`.
Local runs of the same check on 2026-12-20 passed on both
Neo4j `4.4.48` and Neo4j `5.26.35`; all three FULLTEXT indexes were created
and queryable on both versions.

## Other platforms (Docker)

```bash
docker build --target production -t omnirag-api:latest .
docker run -p 3001:3001 --env-file .env.production omnirag-api:latest
```

Use a single worker for the same memory reason as Render. Set all variables
from `.env.example`; the container does not write uploaded files to disk.
