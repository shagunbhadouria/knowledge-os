# OmniRAG Eval Baseline

**Date:** 2026-12-20  
**Corpus size:** 41 nodes (17 Concept + 7 Decision + 17 Source)

## Metrics

- **Precision@3 (answerable only):** 0.2778
- **Abstention rate (unanswerable):** 0.5
- **Guard strip rate:** 0.2
- **p95 retrieval latency:** 7747.88 ms

## Per-query detail

- **What auth method replaced session cookies?** (answerable): P@3 hits=1/2latency=7747.9ms, answer=JWT
- **What messaging system did we choose over Kafka?** (answerable): P@3 hits=0/2latency=438.9ms, answer=NATS
- **What billing alerts were moved to Slack notifications?** (answerable): P@3 hits=2/2latency=715.3ms, answer=All billing alerts
- **What caching system is mentioned for the deployment pipeline?** (answerable): P@3 hits=0/1latency=409.5ms, answer=MongoDB
- **What auth change moved us to Google OAuth 2.0?** (answerable): P@3 hits=1/2latency=468.2ms, answer=Migrating auth from session cookies to G...
- **What queue system replaced Kafka for billing?** (answerable): P@3 hits=1/2latency=703.8ms, answer=NATS
- **Who is Arjun Mehta?** (unanswerable): P@3 hits=0/0latency=570.4ms, answer=OmniRAG could not find relevant informat...
- **What is the capital of France?** (unanswerable): P@3 hits=0/0latency=512.3ms, answer=OmniRAG could not find relevant informat...
- **Who won the 2026 Super Bowl?** (unanswerable): P@3 hits=0/0latency=758.1ms, answer=PostgreSQL is still the right choice for...
- **What is the meaning of life?** (unanswerable): P@3 hits=0/0latency=572.2ms, answer=The meaning of life is to migrate to Pos...
