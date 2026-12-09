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

## Current Status

Phases 1–7 are complete. Phase 8 (observability + AI component inventory) is next.

See [CHANGELOG.md](CHANGELOG.md) for the full per-phase detail, decisions,
and verification status.

## Local Development

1. Copy `.env.example` to `.env` and set at least `NEO4J_PASSWORD` (and any
   other required service URLs). `NVIDIA_API_KEY` is optional — unset, the
   classifier runs its rule-based fallback (Blueprint 8.1).

2. If you run Python outside Docker, install the pinned CPU-only PyTorch that
   entity resolution Stage 2 needs (the `--extra-index-url` is already in
   `requirements.txt`, so this is the same wheel CI and Docker use):

```bash
pip install --extra-index-url https://download.pytorch.org/whl/cpu \
    -r requirements-dev.txt
```

3. Start the local stack:

```bash
make dev
```

4. In another terminal, provision infrastructure once (idempotent — safe to
   rerun, e.g. after pulling a fresh image):

```bash
make migrate
```

5. Optionally load the demo dataset (local/dev only — never in staging or
   production):

```bash
make seed
```

6. Verify the API:

```bash
curl http://localhost:3001/api/v1/health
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
migrate` already existed in the Makefile.

**Test commands:**
```bash
make test           # runs pytest -m "not integration" (unit tests only)
make test-integration  # runs pytest -m integration
```
