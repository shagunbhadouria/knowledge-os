# Deployment Guide

## Prerequisites

- Docker and Docker Compose (for local development)
- Python 3.12+
- Access to MongoDB, Neo4j, and Redis instances
- Environment variables configured in `.env` file

## Local Development

### Using Docker Compose

```bash
docker-compose up -d
```

This starts all services (MongoDB, Neo4j, Redis, and the API).

### Manual Local Setup

1. **Clone the repository**
   ```bash
   git clone https://github.com/your org/omnirag.git
   cd omnirag
   ```

2. **Set up the environment**
   ```bash
   cp .env.example .env
   # Edit .env with your actual credentials
   ```

3. **Start the infrastructure services**
   ```bash
   # Start MongoDB, Neo4j, and Redis
   docker-compose up -d mongodb neo4j redis
   ```

4. **Install dependencies**
   ```bash
   python -m venv /opt/venv
   . /opt/venv/bin/activate
   pip install --upgrade pip
   pip install -r requirements.txt
   pip install -r requirements-dev.txt
   ```

5. **Run database migrations / schema setup**
   ```bash
   # Ensure Neo4j has the correct schema
   # Ensure MongoDB has the correct collections/indexes
   ```

6. **Run the application**
   ```bash
   # Development mode with reload
   uvicorn app.server:app --host 0.0.0.0 --port 3001 --reload

   # Or production with gunicorn
   gunicorn app.server:app -k uvicorn.workers.UvicornWorker --bind 0.0.0.0:3001
   ```

## Production Deployment (Render)

> **Not yet deployed.** The app needs about 700 MB of memory, so Render's free
> and Starter plans (512 MB) are too small; use Standard (2 GB). The database
> addresses below are the local Docker ones: on Render use Atlas, AuraDB and
> Upstash, set `GOOGLE_REDIRECT_URI` and `FRONTEND_URL` to your web page's
> address, and set `ALLOWED_EMAILS`.

### Step 1: Connect Repository

1. Go to [Render](https://render.com) and create a new account
2. Click "New +" → "Web Service"
3. Connect your GitHub repository

### Step 2: Service Configuration

- **Name:** `omnirag` (or your preferred name)
- **Environment:** `Python`
- **Build Command:** `pip install -r requirements.txt`
- **Start Command:** `gunicorn app.server:app -k uvicorn.workers.UvicornWorker --bind 0.0.0.0:$PORT`
- **Runtime:** `Python 3.12`
- **Plan:** `Free` (or higher for production use)

### Step 3: Environment Variables

Add all the required environment variables from `.env`:

```
MONGODB_URI=mongodb://mongodb:27017/omnirag?directConnection=true
NEO4J_URI=bolt://neo4j:7687
NEO4J_USERNAME=neo4j
NEO4J_PASSWORD=omnirag_password
REDIS_URL=redis://redis:6379/0
NVIDIA_API_KEY=your_nvidia_api_key_here
NVIDIA_BASE_URL=https://integrate.api.nvidia.com/v1
NVIDIA_MODEL_FAST=nvidia/nemotron-3.5-lightning-30b-a3b
NVIDIA_MODEL_SMART=nvidia/nemotron-3-ultra-550b-a55b
OLLAMA_BASE_URL=http://ollama:11434
ALLOW_EXTERNAL_LLM_WITHOUT_OLLAMA=false
ALLOWED_EMAILS=
ALLOWED_DOMAINS=
GOOGLE_CLIENT_ID=your_google_client_id.apps.googleusercontent.com
GOOGLE_CLIENT_SECRET=your_google_client_secret
GOOGLE_REDIRECT_URI=http://localhost:3001/api/v1/auth/google/callback
JWT_PRIVATE_KEY="-----BEGIN RSA PRIVATE KEY-----
replace-me
-----END RSA PRIVATE KEY-----"
JWT_PUBLIC_KEY="-----BEGIN PUBLIC KEY-----
replace-me
-----END PUBLIC KEY-----"
JWT_ALGORITHM=RS256
JWT_ACCESS_TOKEN_EXPIRY_MINUTES=15
JWT_REFRESH_TOKEN_EXPIRY_DAYS=7
GITHUB_WEBHOOK_SECRET=replace-with-random-32-char-string
SLACK_SIGNING_SECRET=replace-me
GRAPH_EXPANSION_HOPS=2
KTD_INACTIVITY_DAYS=14
FRONTEND_URL=http://localhost:3000
LOG_LEVEL=INFO
PORT=3001
NODE_ENV=production
```

### Step 4: Deploy

Click "Create Web Service". Render will build and start your service.

### Step 5: Verify

Once deployed, visit your service URL and test:

- `GET /health` - Health check endpoint
- `GET /api/v1/graph/gaps` - Knowledge gaps endpoint (requires JWT)
- `GET /api/v1/graph/experts/{concept}` - Experts endpoint (requires JWT)
- `POST /api/v1/graph/ktd/trigger` - Manual KTD trigger (requires JWT)

## Production Deployment (Other Platforms)

The application is platform-agnostic. The `Dockerfile` builds a production image:

```bash
# Build
docker build -t omnirag .

# Run
docker run -p 3001:3001 \
  -e MONGODB_URI=your_mongodb_uri \
  -e NEO4J_URI=bolt://your_neo4j:7687 \
  -e NEO4J_USERNAME=neo4j \
  -e NEO4J_PASSWORD=your_password \
  -e REDIS_URL=redis://your_redis:6379/0 \
  -e NVIDIA_API_KEY=your_key \
  -e KTD_INACTIVITY_DAYS=14 \
  omnirag
```

## CHANGELOG Entries

After each deployment, append to `CHANGELOG.md`:

- **New deployment:** Added Dockerfile, ci.yaml, render.yaml, docs/DEPLOY.md
- **Cache update:** Implemented Redis query cache in app/query/service.py with sha256 keys, 300s TTL, version-based invalidation
- **KTD config:** KTD_INACTIVITY_DAYS now sourced from Settings/env var (14 in .env.example) instead of hardcoded 30 constant