# Demo Script — OmniRAG Phase 12

This script demonstrates the OmniRAG system using the seeded demo data (Blueprint 6.2)
and the real API endpoints. Run these commands in order after completing the Windows
PowerShell setup.

## Prerequisites

- Backend running at `http://localhost:3001/api/v1` (see README PowerShell setup)
- Frontend running at `http://localhost:3000`
- A valid dev token generated via `scripts/dev_token.py`

## 1. Verify Seed Data Loaded Correctly

```powershell
# Check concepts (should be 5)
curl http://localhost:3001/api/v1/concepts

# Check entities (should be 4)
curl http://localhost:3001/api/v1/entities

# Check decisions (should be 3, with 1 reversed)
curl http://localhost:3001/api/v1/decisions

# Check sources (should be 10)
curl http://localhost:3001/api/v1/sources

# Check contradictions (should be 2)
curl http://localhost:3001/api/v1/contradictions

# Check questions (should be 2, ask_count=4 each)
curl http://localhost:3001/api/v1/questions
```

## 2. Query the Knowledge Graph

### Get all nodes

```powershell
curl http://localhost:3001/api/v1/graph/nodes
```

### Get node details by ID (shows who decided it, when, confidence)

```powershell
# Get first node's details
curl http://localhost:3001/api/v1/graph/node/$(curl -s http://localhost:3001/api/v1/graph/nodes | jq -r '.data[0].id')
```

### Temporal slider — see reversed decision disappear/reappear

```powershell
# View graph as of 2025-03-01 (before reversal)
curl "http://localhost:3001/api/v1/graph/history?timestamp=2025-03-01T00:00:00Z"

# View graph as of 2025-05-01 (after reversal — JWT decision should be gone)
curl "http://localhost:3001/api/v1/graph/history?timestamp=2025-05-01T00:00:00Z"
```

## 3. Query Interface — SSE Streaming

Start the QueryInterface with SSE streaming:

```powershell
# Using dev token for authentication
$token = (.\venv\Scripts\python.exe scripts\dev_token.py)

# Send a query and stream the response
$body = @{
    query = "What is the current state of authentication decisions?"
    token = $token
} | ConvertTo-Json -Depth 5

# Using SSE (EventSource cannot send Authorization header, so token is in query)
$events = @()
$source = [System.EventSource]::new("http://localhost:3001/api/v1/query/stream?query=What%20is%20the%20current%20state%20of%20authentication%20decisions%27")

# Note: In a real browser, use EventSource directly
# The token is passed as a query parameter for demo purposes
```

### Expected SSE event sequence (Blueprint 2.4):

1. `retrieval_context` — shows what was retrieved
2. `agent_status` — agent running/complete status (subscribed to AGENT_STATUS_CHANNEL)
3. `token` — streamed answer tokens
4. `hallucination_check` — confidence assessment
5. `complete` — final answer with citations, confidence, confidence_breakdown, agents_used
6. `error` — if anything goes wrong

## 4. Dashboard — Workspace Status

```powershell
# Workspace statistics
curl http://localhost:3001/api/v1/workspace/status

# Gaps (areas needing attention)
curl http://localhost:3001/api/v1/gaps

# Documents pending approval
curl http://localhost:3001/api/v1/documents

# Approve a document
$docId = $(curl -s http://localhost:3001/api/v1/documents | jq -r '.data[0].id')
curl -X PUT http://localhost:3001/api/v1/documents/$docId/approve

# Who knows most about JWT auth
curl "http://localhost:3001/api/v1/experts/JWT auth"
```

## 5. Full Demo Walkthrough

1. Start infrastructure: `docker compose up -d mongodb neo4j redis`
2. Run migrations: `.venv\Scripts\python.exe -m app.database.migrate`
3. Seed data: `.venv\Scripts\python.exe -m app.database.seeds.run`
4. Generate dev token: `.venv\Scripts\python.exe scripts\dev_token.py`
5. Run backend: `.venv\Scripts\python.exe -m uvicorn app.main:app --port 3001 --reload`
6. Run frontend: `cd frontend && npm run dev`
7. Open browser to `http://localhost:3000`
8. Use the QueryInterface to ask questions and see SSE streaming
9. Use the KnowledgeGraph with temporal slider to see decisions reverse
10. Use the Dashboard to view stats, gaps, documents, and experts

## Known Demo Data Highlights

- **5 Concepts**: PostgreSQL, MongoDB, deployment pipeline, Google OAuth, JWT auth
- **4 Entities**: Priya Sharma, Arjun Mehta, Divya Rao, Sam Wilson
- **3 Decisions**:
  - "Move from PostgreSQL to MongoDB" (active, decided 2025-02-15)
  - "Use JWT for auth instead of session cookies" (superseded, reversed 2025-04-15)
  - "Require Google OAuth 2.0 for all authentication" (active, decided 2025-04-15)
- **10 Sources**: Across github, slack, file types
- **2 Contradictions**: Tracking PG vs MG tradeoffs
- **2 Questions**: Both with ask_count=4, currently unanswered
- **EXPERTISE_IN edges**: Arjun Mehta knows most about JWT auth (0.8), Priya Sharma knows most about PostgreSQL (0.9), Priya Sharma→MongoDB (0.7), Priya Sharma→Google OAuth (0.6), Arjun Mehta→deployment pipeline (0.7), Sam Wilson→JWT auth (0.5), Divya Rao→Google OAuth (0.4)
- **1 reversed Decision**: valid_until set, SUPERSEDES edge present

## Notes

- All API responses follow the standard envelope: `{ status: "success" | "error", data: T, error?: string }`
- SSE events follow Blueprint 2.4: retrieval_context, agent_status, token, hallucination_check, complete, error
- The deterministic fallback (no NVIDIA_API_KEY) produces valid answers via rule-based classification
- CORS allows `http://localhost:3000` for frontend development