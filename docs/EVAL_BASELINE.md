# OmniRAG Eval Baseline

**Date:** 2026-12-20  
**Corpus size:** 41 nodes (17 Concept + 7 Decision + 17 Source)

## Metrics

- **Precision@3 (answerable only):** 0.1667
- **Abstention rate (unanswerable):** 1.0
- **Guard strip rate:** 0.4
- **p95 retrieval latency:** 6012.18 ms

## Per-query detail

- **What auth method replaced session cookies?** (answerable): P@3 hits=2/2latency=6012.2ms, answer=JWT
- **What messaging system did we choose over Kafka?** (answerable): P@3 hits=0/2latency=484.0ms, answer=NATS
- **What billing alerts were moved to Slack notifications?** (answerable): P@3 hits=0/2latency=370.4ms, answer=billing alerts
- **What caching system is mentioned for the deployment pipeline?** (answerable): P@3 hits=0/1latency=396.0ms, answer=Redis
- **What auth change moved us to Google OAuth 2.0?** (answerable): P@3 hits=1/2latency=576.0ms, answer=We decided to switch auth from server se...
- **What queue system replaced Kafka for billing?** (answerable): P@3 hits=0/2latency=398.3ms, answer=NATS
- **Who is Arjun Mehta?** (unanswerable): P@3 hits=0/0latency=3630.7ms, answer=OmniRAG could not find relevant informat...
- **What is the capital of France?** (unanswerable): P@3 hits=0/0latency=419.3ms, answer=OmniRAG could not find relevant informat...
- **Who won the 2026 Super Bowl?** (unanswerable): P@3 hits=0/0latency=534.5ms, answer=OmniRAG could not find relevant informat...
- **What is the meaning of life?** (unanswerable): P@3 hits=0/0latency=856.8ms, answer=OmniRAG could not find relevant informat...
