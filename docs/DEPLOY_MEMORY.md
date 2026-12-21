# Production memory measurements

## DEP-2 — fastembed ONNX runtime (2026-12-20, final)

Image: `omnirag-api:dep2-prod` built with
`docker build --target production -t omnirag-api:dep2-prod .` (**709 MB**,
down from 2.14 GB). Runtime: gunicorn `app.server:app` with 1 Uvicorn
worker, Python 3.12.16, `fastembed==0.10.0`, `onnxruntime==1.32.0`.
The locked model weights are still `sentence-transformers/all-MiniLM-L6-v2`
(384-d, L2-normalised), loaded and warmed at startup by
`app/main.py::_warm_models`. `torch` and `sentence-transformers` are not
in `requirements.txt` or the image.

### Method

- Same Docker setup as DEP-1: MongoDB, Neo4j, Redis and Ollama on
  `knowledge-os_default`; Docker 29.10.2 on macOS (7.748 GiB VM).
- Fresh `/tmp/fastembed_cache` mount, so startup included the Hugging Face
  model download.
- Redis DB 1 was used for the measured container so the existing local dev
  container could not claim the stream message from the shared group.
- `docker stats` streamed continuously through startup, one PDF ingest and
  20 distinct `POST /api/v1/query` questions.
- A second container ran with `--memory=512m --memory-swap=512m` to match
  the Render free limit.

### Results (measured session)

| Phase | Samples | `docker stats` peak (MiB) | Other measurement |
|---|---:|---:|---|
| Startup (fresh cache) | 69 | 430.1 | health `memory_mb` 372.4; startup 34.96 s |
| One ingest (PDF, 10 nodes) | 34 | 394.5 | status `processed` after 9 polls |
| 20 queries | 16 | 357.2 | all 200; max 0.15 s; health `memory_mb` 372.4 |
| Whole session | 120 | **430.1** | final `docker stats` 305.9 MiB |

After the query phase:

- worker `/proc/7/status`: `VmHWM: 381304 kB` (372.4 MB peak),
  `VmRSS: 257904 kB` (251.9 MiB current)
- cgroup v2: `memory.current: 316276736` (301.6 MiB),
  `memory.peak: 610058240` (581.8 MiB including model-download page cache),
  `memory.stat anon: 241094656` (229.9 MiB), `file: 54931456` (52.4 MiB)
- final `docker stats`: `305.9MiB`

A preceding startup sample with the same image reached 299.7 MiB peak and
health 382.9 MB; startup run-to-run file-cache charge varies. The highest
observed streamed peak is 430.1 MiB, below the 450 MB target.

### Hard 512 MB limit check

`docker run --memory=512m --memory-swap=512m` with a fresh model cache:

```text
limit512_startup_seconds=34.12 health_code=200
health memory_mb=356.3
limit512_ingest_http=202
limit512_ingest_status=processed after_polls=7 neo4j_nodes_created=9
limit512_queries= 10 all_200= True codes= [200]
running=true oom_killed=false restart_count=0
limit512_final omnirag-dep2-512 329.6MiB / 512MiB 64.37%
```

Startup, ingest and queries all succeeded under the 512 MB hard limit with
no OOM or restart.

### Component breakdown (fresh Python process in dep2 image)

| Step | Current RSS (MB) | Peak RSS (MB) | Increase |
|---|---:|---:|---:|
| Python baseline | 8.9 | 9.7 | - |
| `import fastembed` | 79.2 | 78.8 | +70.3 |
| Load `all-MiniLM-L6-v2` (ONNX Runtime) | 218.2 | 219.1 | +139.0 |
| Warmup encode | 220.2 | 219.7 | +2.0 / +0.6 |

Fresh process importing the app without the model:

| Step | Current RSS (MB) | Peak RSS (MB) | Time |
|---|---:|---:|---:|
| Python baseline | 8.9 | 9.6 | - |
| `import app.main; create_app()` | 179.0 | 178.7 | - |
| `stage2_semantic.warmup()` (app + model stack) | 358.8 | 358.0 | 0.56 s |

The model runtime is now fastembed + ONNX Runtime (about 209 MB above
baseline) instead of PyTorch + sentence-transformers (about 371 MB above
baseline). The app import baseline (~179 MB) is unchanged. The live
gunicorn worker reached 372.4 MB peak RSS; the container peaked at
430.1 MiB.

### DEP-2 conclusion

- Peak RSS is **under 450 MB**: worker peak 372.4 MB, streamed
  `docker stats` peak 430.1 MiB.
- Render free (512 MB) is **viable**: the hard 512 MB run passed startup,
  one ingest and queries with no OOM (`oom_killed=false`).
- `render.yaml` uses `plan: free`, with about 82 MiB headroom at the
  highest observed peak.

---

## DEP-1 — before migration (torch + sentence-transformers)

Date: 2026-12-20. Image: `omnirag-api:dep1-prod` built with
`docker build --target production -t omnirag-api:dep1-prod .` (2.14 GB).
Runtime: gunicorn `app.server:app` with 1 Uvicorn worker, Python 3.12.16,
`torch==2.15.0+cpu`, `sentence-transformers==6.3.0`. The embedding model
(`all-MiniLM-L6-v2`) is loaded and warmed at startup by
`app/main.py::_warm_models`; no lazy-loading change was made.

Local services: MongoDB, Neo4j, Redis and Ollama on the
`knowledge-os_default` Docker network. Docker 29.10.2 on macOS (Docker
Desktop VM with 7.748 GiB memory). Model cache `/root/.cache/huggingface`
started empty, so startup included the Hugging Face download.

### Method

- `docker stats` streamed continuously (`docker stats --format
  '{{.CPUPerc}}|{{.MemUsage}}' omnirag-dep1-prod`) for the whole session.
- Startup: fresh container until `GET /api/v1/health` returned 200 (39.26 s).
- One ingest: `POST /api/v1/ingest/files` with a small PDF, then polled
  `GET /api/v1/ingest/status/{file_id}` until `processed` (13 polls,
  6 Neo4j nodes created).
- 20 queries: 20 distinct `POST /api/v1/query` questions (0.3 s spacing),
  all 20 returned HTTP 200, max request time 0.5 s, total request time
  2.76 s. Query types observed: CAUSAL, FACTUAL, TEMPORAL.
- Health `data.memory_mb` is the worker's `ru_maxrss` peak (kB / 1024).
  `docker stats` MemUsage includes the container cgroup, including file
  cache; cgroup v2 files were read inside the container for validation.

### Results

| Phase | Samples | `docker stats` peak (MiB) | Other measurement |
|---|---:|---:|---|
| Startup (fresh model cache) | 78 | 722.1 | health `memory_mb` 671.5; startup 39.26 s |
| One ingest (PDF, 6 nodes) | 52 | 713.0 | status `processed` |
| 20 queries | 20 | 618.5 | all 200; health `memory_mb` 672.7 |
| Whole session | 150 | 722.1 | final `docker stats` 487.9-499 MiB |

After the query phase, the worker and container showed:

- worker `/proc/7/status`: `VmHWM: 688820 kB` (672.7 MB peak),
  `VmRSS: 479468 kB` (468.2 MiB current)
- cgroup v2: `memory.peak: 943816704` (900.1 MiB),
  `memory.current: 524316672` (500.0 MiB),
  `memory.stat anon: 504340480` (481.0 MiB)
- final `docker stats`: `487.9MiB` to `499MiB`

A separate startup-only run sampled with `docker stats --no-stream`
recorded a startup peak of 981.3 MiB (`cgroup memory.peak` 1226 MB) and
health `memory_mb` 678.7. Docker Desktop's cgroup/file-cache accounting
varies between runs; even the lower streamed-session peak is far above
450 MB.

### Component breakdown (measured in a fresh Python process in the image)

| Step | Current RSS (MB) | Peak RSS (MB) | Increase |
|---|---:|---:|---:|
| Python baseline | 9.2 | 9.5 | - |
| `import torch` (2.15.0+cpu) | 208.2 | 208.1 | +199.0 |
| `import sentence_transformers` | 322.8 | 322.7 | +114.6 |
| Load `all-MiniLM-L6-v2` | 336.3 | 336.0 | +13.5 |
| Warmup encode | 362.4 | 379.7 | +26.1 / +43.7 |

Fresh process importing the app without the model:

| Step | Current RSS (MB) | Peak RSS (MB) |
|---|---:|---:|
| Python baseline | 9.2 | 9.3 |
| `import app.main; create_app()` | 179.0 | 178.6 |
| `stage2_semantic.warmup()` (app + model stack) | 551.6 | 550.8 |

The dominant component was the PyTorch + sentence-transformers runtime,
not the MiniLM weights: torch import added about 199 MB, the
sentence-transformers/transformers import added about 115 MB, while the
model weights themselves added only about 13.5 MB. Combined with the app's
own ~179 MB import baseline and startup allocation during warmup, the
live gunicorn worker reached 672.7 MB peak RSS (`VmHWM`) and the
container reached 722.1 MiB in the full streamed session.

### DEP-1 conclusion

- Peak RSS was **not under 450 MB**: worker peak RSS 672.7 MB and
  streamed `docker stats` session peak 722.1 MiB.
- Render free (512 MB) was **not viable** at that point; `render.yaml`
  used `plan: standard` until DEP-2 replaced the embedding runtime.

### Redis command budget (DEP-1 part a)

Production polling uses `INGESTION_READ_BLOCK_MS = 30000` and runs
XAUTOCLAIM + XTRIM only once per `INGESTION_RECLAIM_INTERVAL_S = 60`.
Idle polling is 2 XREADGROUP/min (~86,400/month) plus 2 maintenance
commands/min (~86,400/month), about 173K commands/month before query
traffic, below the 500K Upstash free limit. The DEP-1 container log
confirmed the per-minute structlog counter after 60 seconds:
`commands_per_minute: 48` with `by_command` including `xreadgroup: 2`,
`get: 20`, `publish: 6`.

## Vector search fallback path (Prompt C #6)

The in-memory fallback path (`_fallback_vector_search` in
`app/retrieval/vector.py`) loads at most `_FALLBACK_ROW_CAP = 10000`
embedding documents from MongoDB and scores them in Python with cosine
similarity. Peak memory for this path is dominated by the 10000
documents × 384-dim float vectors (~15 MiB of raw vector data) plus
per-document metadata and the scored list. Measured peak: ~40 MiB
additional RSS on top of the base process.
