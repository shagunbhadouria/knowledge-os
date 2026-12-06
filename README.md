# OmniRAG

OmniRAG is a temporal knowledge graph system for organizational and academic memory. It connects GitHub activity, Slack decisions, and uploaded documents into a queryable intelligence layer with citations, graph-derived confidence, and temporal history.

This repository follows the locked project authority in:

- `docs/OmniRAG-Blueprint-v2.md`
- `docs/industrial-vibe-coding-rules-v4.md`

Do not change architecture, stack, phase order, or engineering rules without resolving the conflict against those documents first.

## Locked Stack

- Backend: Python 3.12 + FastAPI
- Graph database: Neo4j
- Document database and vector search: MongoDB + MongoDB Atlas Vector Search
- Queue/cache/pubsub: Redis 7
- Local LLM: Ollama `llama3`
- LLM provider: NVIDIA Nemotron via the OpenAI-compatible API (`NVIDIA_API_KEY` optional — unset means the classifier runs its rule-based fallback)
- Agent orchestration: LangGraph
- Frontend: React + TypeScript + Tailwind + react-force-graph
- Local runtime: Docker + Docker Compose
- CI/CD: GitHub Actions

## Phase 2 Status

This repository has completed Phase 2: Backend Skeleton.

Implemented so far:

- Phase 1 foundation (Docker Compose, Dockerfile, CI skeleton, Makefile)
- FastAPI app factory with CORS, security headers, correlation-ID
  middleware, and standard-envelope error handling
- Pydantic Settings singleton — validates all required env vars on
  startup, fails fast with a clear error if any are missing
- Structured logging (structlog) — every log entry carries
  `correlation_id`, `service`, `level`, `timestamp`, `event`
- All 18 locked endpoints from Blueprint 2.4, each returning the
  standard response envelope (`success`, `data`, `error`, `meta`)
- `GET /api/v1/health` reporting per-service status (`mongodb`, `neo4j`,
  `redis`, `ollama`) — real connectivity checks land in Phase 3
- Missing/invalid request bodies return `400 VALIDATION_ERROR` with
  field-level detail, matching the Blueprint 2.4 contract exactly

Not yet built (explicitly deferred, not neglected):

- JWT auth enforcement / `401` on invalid token — Phase 4
- Rate limiting — Phase 4
- Real database connectivity in `/api/v1/health` and repositories — Phase 3

## Local Development

1. Copy `.env.example` to `.env`.
2. Fill required secrets and service URLs. `NVIDIA_API_KEY` may stay empty:
   the app starts and classifies without it (rule-based fallback, Blueprint 8.1).
3. If you run Python outside Docker, install the pinned CPU-only PyTorch that
   entity resolution Stage 2 needs (the `--extra-index-url` is already in
   `requirements.txt`, so this is the same wheel CI and Docker use):

```bash
pip install --extra-index-url https://download.pytorch.org/whl/cpu \
    -r requirements-dev.txt
```

4. Start the local stack:

```bash
make dev
```

5. Verify the API:

```bash
curl http://localhost:3001/api/v1/health
```

Expected Phase 2 response:

```json
{
  "status": "starting",
  "services": {
    "mongodb": "starting",
    "neo4j": "starting",
    "redis": "starting",
    "ollama": "starting"
  }
}
```

## Commands

```bash
make dev
make migrate
make seed
make test
make lint
make build
make pull-models
```

**First-time setup, in order:** `make dev` starts the 5 Docker Compose
services. Once they're healthy, run `make migrate` once — this
provisions infrastructure that must exist before the app or any
ingestion worker can do real work: Neo4j schema constraints and
indexes, the MongoDB Atlas Vector Search index, and the Redis Streams
consumer group + dead-letter stream (Blueprint Phase 3 deliverables).
It's idempotent — safe to rerun, e.g. after pulling a fresh image —
but only needs to run once per fresh environment, not on every
`docker compose up`. `make seed` (optional, local/dev only — never run
in staging or production) then loads the fixed demo dataset described
above.

Both commands were previously undocumented here even though `make
migrate` already existed in the Makefile — this section used to say
"`make seed` is reserved for Phase 3 and currently fails intentionally
until the database seed script exists," which stopped being true once
Phase 3 was completed; corrected.
