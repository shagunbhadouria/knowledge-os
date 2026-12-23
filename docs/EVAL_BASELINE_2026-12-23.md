# OmniRAG Eval Baseline

**Date:** 2026-12-23  
**Corpus size:** 36 nodes (live count)

## Metrics

- **Precision@3:** 0.2222
- **Abstention rate (grounded unanswerable):** 1.0
- **Guard strip rate (grounded only):** 0.0
- **p95 retrieval latency:** 13105.01 ms
- **p50 latency:** 1592.08 ms
- **p50 retrieval latency:** 68.88 ms
- **p95 retrieval latency:** 29805.57 ms
- **Web fallback answers (separate bucket):** 0

## Precision@3 explanation

Precision@3 measures the fraction of top-3 retrieved nodes that match
the expected answer node IDs. A result with 'hits=1/2' means 1 of
3 retrieved nodes matched 1 of 2 expected answer nodes. A hit occurs
when a retrieved node ID is in the query's expected_node_ids list.

## Per-query detail

- **What auth method replaced session cookies?** (answerable, graph): P@3 hits=1/2latency=0.7ms, answer=JWT authentication replaced session cook...
- **What messaging system did we choose over Kafka?** (answerable, graph): P@3 hits=1/2latency=1561.2ms, answer=We chose NATS for the billing queue beca...
- **What billing alerts were moved to Slack notifications?** (answerable, graph): P@3 hits=1/2latency=13105.0ms, answer=Based on the evidence provided, billing ...
- **What caching system is mentioned for the deployment pipeline?** (answerable, graph): P@3 hits=0/1latency=3844.5ms, answer=The deployment pipeline uses Redis for c...
- **What auth change moved us to Google OAuth 2.0?** (answerable, graph): P@3 hits=1/2latency=2762.5ms, answer=The team decided to require Google OAuth...
- **What queue system replaced Kafka for billing?** (answerable, graph): P@3 hits=0/2latency=1592.1ms, answer=NATS replaced Kafka for the billing queu...
- **Who is Arjun Mehta?** (unanswerable, graph): P@3 hits=0/0latency=1966.9ms, answer=OmniRAG could not find relevant informat...
- **What is the capital of France?** (unanswerable, graph): P@3 hits=0/0latency=744.2ms, answer=OmniRAG could not find relevant informat...
- **Who won the 2026 Super Bowl?** (unanswerable, graph): P@3 hits=0/0latency=1954.7ms, answer=OmniRAG could not find relevant informat...
- **What is the meaning of life?** (unanswerable, graph): P@3 hits=0/0latency=1043.8ms, answer=OmniRAG could not find relevant informat...
