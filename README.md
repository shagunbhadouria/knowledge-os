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

Phases 0–11 are merged on master. Phase 12 (demo) is in progress on feature/phase12-demo branch.

See [CHANGELOG.md](CHANGELOG.md) for the full per-phase detail, decisions, and verification status.

## macOS / Linux Setup

### Prerequisites

- [Docker](https://www.docker.com/) installed and running
- [Node.js](https://nodejs.org/) (v20.19+) for frontend
- [Python 3.12](https://www.python.org/downloads/) for backend

### 1. Start Infrastructure (Docker Compose)

```bash
docker compose up -d --wait mongodb neo4j redis
docker compose ps
```

### 2. Configure Environment Variables

```bash
cp .env.example .env
# For the host-run steps below, set these published-port values in .env:
#   MONGODB_URI=mongodb://localhost:27017/omnirag
#   NEO4J_URI=bolt://localhost:7687
#   REDIS_URL=redis://localhost:6380/0
# Edit .env with your preferred values
```

### 2b. Create a Virtual Environment and Install Dependencies

Pillow is pinned to a fixed upstream source archive until 13.1.0 is published
on PyPI (GHSA-rr9w-vmjp-9cg9), so its build headers are needed:
`brew install jpeg zlib` on macOS, or
`sudo apt-get install -y zlib1g-dev libjpeg-dev` on Debian/Ubuntu.

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements-dev.txt
```

### 3. Run Database Migrations

```bash
python -m scripts.provision_test_stack
```

### 4. Seed Demo Data

```bash
python -m app.database.seeds
```

### 5. Run the Backend API

```bash
python -m uvicorn app.server:app --host 127.0.0.1 --port 3001 --reload
```

### 6. Run the Frontend

```bash
cd frontend && npm install && npm run dev
```

### 7. Generate a Dev Token

```bash
python scripts/dev_token.py
```

---

## Windows PowerShell Setup

### Prerequisites

- [Docker Desktop](https://www.docker.com/products/docker-desktop) installed and running
- [Git for Windows](https://git-scm.com/download/win) (optional, for cloning)
- [Node.js](https://nodejs.org/) (v20.19+) for frontend
- [Python 3.12](https://www.python.org/downloads/) (for backend)

### 1. Start Infrastructure (Docker Compose)

```powershell
# Clone the repo (if not already)
git clone https://github.com/shagunbhadouria/knowledge-os.git
cd knowledge-os

# Start MongoDB, Neo4j, and Redis
docker compose up -d --wait mongodb neo4j redis

# Wait for services to be healthy
docker compose ps
# Expected: all services should show "Up" status

# Neo4j defaults: bolt://localhost:7687, username: neo4j, password: omnirag_password
# MongoDB defaults: mongodb://localhost:27017/omnirag
# Redis default (host port): localhost:6380
```

### 2. Configure Environment Variables

```powershell
# Copy .env.example to .env
copy .env.example .env

# Edit .env with your preferred values (or leave defaults)
notepad .env

# Key settings:
# - Set NVIDIA_API_KEY if you want the LLM path (optional, unset for deterministic fallback)
# - JWT_PRIVATE_KEY: required for token generation (scripts/dev_token.py reads this)
# - NEO4J_URI: bolt://localhost:7687 (matches Docker Compose host port)
# - MONGODB_URI: mongodb://localhost:27017/omnirag
# - REDIS_URL: redis://localhost:6380/0 (matches Docker Compose host port)
```

### 2b. Create a Virtual Environment and Install Dependencies

Pillow is pinned to a fixed upstream source archive until 13.1.0 is published
on PyPI (GHSA-rr9w-vmjp-9cg9). On Windows, install the C++ build tools and
libjpeg/zlib development headers first, or run the backend in Docker.

```powershell
python -m venv .venv
.venv\Scripts\python.exe -m pip install -r requirements-dev.txt
```

### 3. Run Database Migrations

```powershell
# Run migrations (Neo4j constraints/indexes, MongoDB Vector Search, Redis Streams)
.venv\Scripts\python.exe -m scripts.provision_test_stack
# This is idempotent — safe to rerun
```

### 4. Seed Demo Data

```powershell
# Load the fixed demo dataset (5 Concepts, 4 Entities, 3 Decisions, 10 Sources, etc.)
.venv\Scripts\python.exe -m app.database.seeds.run
# Idempotent — safe to rerun if needed
```

### 5. Run the Backend API

```powershell
# Start the FastAPI server
.venv\Scripts\python.exe -m uvicorn app.server:app --host 0.0.0.0 --port 3001 --reload
# API will be available at http://localhost:3001/api/v1
```

### 6. Run the Frontend

```powershell
# Open a new terminal and start the Vite dev server
cd frontend
npm install
npm run dev
# Frontend will be available at http://localhost:3000
```

### 7. Generate a Dev Token

```powershell
# Generate a valid JWT access token for local demo use
.venv\Scripts\python.exe scripts\dev_token.py
# Copy the output token — use it to authenticate the frontend
```

### 8. Verify the API

```powershell
# Check health endpoint
curl http://localhost:3001/api/v1/health

# List concepts
curl http://localhost:3001/api/v1/concepts

# Query stream (SSE)
curl -N http://localhost:3001/api/v1/query/stream?query=What%20is%20PostgreSQL%
```

## Commands Summary

```powershell
# Start Docker Compose services
docker compose up -d --wait mongodb neo4j redis

# Run migrations
python -m scripts.provision_test_stack

# Seed demo data
.venv\Scripts\python.exe -m app.database.seeds.run

# Generate dev token
.venv\Scripts\python.exe scripts\dev_token.py

# Run backend
.venv\Scripts\python.exe -m uvicorn app.server:app --host 0.0.0.0 --port 3001 --reload

# Run frontend
cd frontend && npm run dev
```

**First-time setup, in order:**
1. `docker compose up -d --wait mongodb neo4j redis` — starts the 3 infrastructure services
2. `copy .env.example .env` — configure environment variables
3. `python -m scripts.provision_test_stack` — provision infrastructure (idempotent)
4. `.venv\Scripts\python.exe -m app.database.seeds.run` — load fixed demo dataset
5. `.venv\Scripts\python.exe -m uvicorn app.server:app --host 0.0.0.0 --port 3001 --reload` — start backend API
6. `cd frontend && npm install && npm run dev` — start frontend

## Test Commands

```powershell
# Runs unit tests only (makes no integration tests, benchmarks, or mypy)
.venv\Scripts\python.exe -m pytest -m "not integration" tests/

# Generate dev token
.venv\Scripts\python.exe scripts\dev_token.py
```

See [CHANGELOG.md](CHANGELOG.md) for the full per-phase detail, decisions, and verification status.