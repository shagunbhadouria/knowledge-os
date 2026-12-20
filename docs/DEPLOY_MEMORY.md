# DEP-1 production memory measurement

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

## Method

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

## Results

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

## Component breakdown (measured in a fresh Python process in the image)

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

The dominant component is the PyTorch + sentence-transformers runtime,
not the MiniLM weights: torch import adds about 199 MB, the
sentence-transformers/transformers import adds about 115 MB, while the
model weights themselves add only about 13.5 MB. Combined with the app's
own ~179 MB import baseline and startup allocation during warmup, the
live gunicorn worker reached 672.7 MB peak RSS (`VmHWM`) and the
container reached 722.1 MiB in the full streamed session.

## Conclusion for Render

- Peak RSS is **not under 450 MB**: worker peak RSS is 672.7 MB and the
  streamed `docker stats` session peak is 722.1 MiB. Steady state after
  queries is about 488-500 MiB, already close to the 512 MB limit.
- Render free (512 MB) is **not viable**; it would risk OOM during
  startup/warmup and has no headroom at steady state.
- `render.yaml` uses `plan: standard` (2 GB), the smallest Render plan
  that fits the measured memory.

## Redis command budget (part a)

Production polling now uses `INGESTION_READ_BLOCK_MS = 30000` and runs
XAUTOCLAIM + XTRIM only once per `INGESTION_RECLAIM_INTERVAL_S = 60`.
Idle polling is 2 XREADGROUP/min (~86,400/month) plus 2 maintenance
commands/min (~86,400/month), about 173K commands/month before query
traffic, below the 500K Upstash free limit. The container log confirmed
the per-minute structlog counter after 60 seconds:
`commands_per_minute: 48` with `by_command` including `xreadgroup: 2`,
`get: 20`, `publish: 6` (and `set: 20` counted before a pre-existing
cache serialization failure; the counter now records `set` only after
JSON serialization succeeds).
