## 2026-12-10 — fix(phase8): MongoDB-embedding autouse fixtures for seeds + graph unit suites

The CI quality-gate has no live MongoDB, but two unit-test packages
(`app/database/seeds/` and `app/graph/`) now exercise the DEBT-008
embedding calls inside their normal code paths: `run_seed()` writes
concept embeddings in `app/database/seeds/run.py`, and
`write_event()` writes them in `app/graph/writer.py`. Both
`find_embedding_by_neo4j_node_id()` + `insert_embedding()` hit the
real MongoDB singleton, so all 16 tests in those two files failed on
CI with `ServerSelectionTimeoutError` even though they pass locally
(when a reachable `MONGODB_URI` is present).

Added `app/database/seeds/conftest.py` and `app/graph/conftest.py`,
each with an autouse fixture that monkeypatches
`get_embeddings_collection` (and `get_raw_events_collection` for the
seeds package) to an in-memory `AsyncMock` collection. find_one returns
None, insert_one returns a fake inserted_id — nothing ever reaches a
real MongoDB. Same pattern `app/database/test_mongo_repository.py`
already uses per-test.

RESULT: 43/43 green on the two files without a real MongoDB; 505/505
green across the full `pytest -m "not integration"` suite.
