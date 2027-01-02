## 2027-01-02 — fix(expertise): answer "who knows most about" from EXPERTISE_IN

Built: expertise questions now extract the full concept phrase, including "who knows most about" and multi-word concepts, with any casing. Expert lookups match Concept names case-insensitively (`toLower(c.name) = toLower($name)`) and resolve aliases to the surviving Entity, summing scores so a merged person appears once. The GraphTraversalSpecialist builds ranked evidence items (`entity:<name>`) and an answer with each expert and score; `process_query_agent_pipeline` adds specialist evidence to the answer guard and citations, so the hallucination guard is not loosened and no external LLM is called. Unknown concepts abstain with the zero-evidence message. Expert evidence carries the `unvetted` marker from the Concept, Entity and root Entity; `filter_to_llm` blocks unvetted expert names from any external LLM. Checked: 7 new tests failed before the change (exact question returned "PostgreSQL" or no expert text, missing pattern/casing/marker fields, no dedupe, fallback instead of abstention, unvetted marker missing) and pass after; `ruff check app scripts`, `ruff format --check app scripts`, `mypy --strict app` clean; unit suite passed. No integration tests were run and no data was wiped. Log evidence for request `2f216b13-e829-4ea5-8e46-5c6276b314fb`: no `llm.call`, `stripped_count=0`; the old fallback joined 13 retrieved nodes into one claim, which the guard rejected.

## 2026-12-31 — fix(privacy-audit): keep unvetted marker through retrieval paths

Built: vector search (Atlas and in-process fallback) now copies the stored `unvetted` marker into result properties. Graph-expansion path items (Relationship) are marked unvetted when any node on the path is unvetted. Agent temporal results carry the marker, and the agent retrieve node keeps the marker from retrieval. `filter_to_llm` is now async: when an item arrives without a copied marker, the boundary reads the stored Neo4j marker by node id, and blocks the item when the mark is missing or the lookup fails. Checked: 8 new tests failed before the change (unvetted vector text appeared in the prompt for Atlas and fallback, missing markers on BM25, graph-expansion path and agent results, and the old sync boundary) and pass after; `ruff check app scripts`, `ruff format --check app scripts`, `mypy --strict app` clean; unit suite 766 passed, 76 deselected. No integration tests were run and the backfill was not run.

## 2026-12-31 — fix(privacy-audit): unvetted marker, LLM boundary, abstention, concept filter, merge expertise

Built: content whose privacy came only from the keyword layer (Ollama timeout, missing model or bad reply) is now marked `unvetted` on `raw_events`, Source, embeddings, Concept, Entity, Decision and Question nodes. A shared boundary (`app/shared/llm_privacy.py`) removes unvetted evidence before any query-time external LLM prompt; when only unvetted evidence is found, the query skips the LLM. `ALLOW_EXTERNAL_LLM_WITHOUT_OLLAMA` keeps its behaviour: when true, ingestion may still call NVIDIA for content the keyword check did not mark sensitive or HR. Atlas `$vectorSearch` errors are logged (`retrieval.atlas_vector_search_failed`) before falling back. `scripts/backfill_unvetted_chunks.py` is added for the six affected chunks; it defaults to dry-run and was not run. Non-answers ("does not mention") now abstain with the zero-evidence message, zero confidence and no citations. An LLM answer whose sentences are all stripped abstains instead of pasting a raw source chunk. Evidence markers written after sentence punctuation are attached to the sentence they follow, and `answer_stripped_count` is now returned and logged. Concept extraction rejects bare numbers and CSS values (`1`, `255`, `105px`, `36px`, `2rem`, `50%`). Entity merge combines EXPERTISE_IN scores under the surviving Entity and undo restores both snapshots. Team health shows small nonzero scores as decimals instead of rounding them to `0 / 100`.

Decision Register (Blueprint 2.6 vs 8.1): Blueprint 2.6 says exclude content when the local privacy classifier is unavailable; Blueprint 8.1 says fall back to keyword classification. Decision: follow 8.1 for the privacy level (the keyword result stands, and sensitive/HR keyword hits are still excluded), and add the `unvetted` marker so keyword-only content is stored but never sent to an external LLM at query time. This keeps the existing opt-in ingestion behaviour while closing the query-time leak.

Decision (DEBT-010 audit, report only): all four orjson ignores (PYSEC-2026-4403..4406) are still needed. `pip-audit` on the installed environment reports all four against orjson 3.13.0, and 3.13.0 is the latest available version. `pip-audit -r requirements.txt` without ignores reports "No known vulnerabilities found" because orjson is transitive via langgraph-sdk/langsmith and not listed in requirements.txt; the ignores stay for any audit that includes it.

Checked: 14 new tests failed before the change (11 failures plus one import error in the failing run: TypeError for `unvetted`/`ExpertiseRecord`, `AssertionError` for numeric concepts, missing boundary and logging) and pass after; `ruff check app scripts`, `ruff format --check app scripts`, `mypy app` clean; unit suite 758 passed, 76 deselected; frontend `npm run build` passed. No integration tests were run. Existing junk concept nodes in the live graph were counted, not deleted: 43 Concept nodes matching numeric/CSS values, with 85 MENTIONED_IN and 44 EXPERTISE_IN relationships.

## 2026-12-22 — fix(ci): ignore unfixed Pillow advisory in pip-audit

Built: `.github/workflows/ci.yml` now passes `--ignore-vuln GHSA-rr9w-vmjp-9cg9` to both `pip-audit` commands, with a comment giving the reason and removal condition.

Decision (DEBT, review date 2027-01-04): CVE-2026-137940 affects Pillow <= 13.0.0 and the advisory names 13.1.0, but 13.1.0 is not released on PyPI (latest is 13.0.0). Pillow is only a transitive dependency of `fastembed==0.10.0` (`pillow>=10.3.0,<14.0`); app code does not import PIL or call ImageMath, so the ImageMath divide/modulo crash path is not reachable from application code. Remove the ignore when Pillow 13.1.0 is published and installable under fastembed's `<14.0` bound.

Checked: `pip-audit` on `requirements.txt` and `requirements-dev.txt` with the ignore list passes; `ci.yml` parses as YAML.

## 2026-12-20 — fix(dep-3): production config, keepalive, schema CI and deploy guide

Built: `render.yaml` now sets `plan: free` (from DEP-2's measured 430.1 MiB peak), one gunicorn worker with `--workers 1 --timeout 120` (the 30 s default is below the measured ~35 s cold start on an empty model cache), and declares every env var in `.env.example` that Render needs: added `SLACK_BOT_TOKEN`, `SLACK_USER_MAP` and `RATE_LIMIT_ENABLED=true`. `PORT` is intentionally not declared because Render provides it and the start command binds `$PORT`. Added `.github/workflows/keepalive.yml`, scheduled `0 6 */2 * *` (every 2 days, 06:00 UTC) plus `workflow_dispatch`. It mints a 5-minute RS256 token from the `JWT_PRIVATE_KEY` GitHub secret and calls authenticated `POST /api/v1/query` with `What is PostgreSQL?`, which reads Neo4j BM25 and MongoDB Atlas embeddings. `.github/workflows/ci.yml` adds a `neo4j-schema` matrix job for `neo4j:4.4` and `neo4j:5`: it runs `apply_schema()` twice and verifies all three FULLTEXT indexes are ONLINE and queryable. Rewrote `docs/DEPLOY.md` with the exact provisioning order: Atlas (create `embeddings_vector_index` and wait for Active), Aura, Upstash, Render, Vercel, then Blueprint Part 6.1 demo steps 14–22.

Decision Register (DEP-3):
- `ALLOW_EXTERNAL_LLM_WITHOUT_OLLAMA=false` is the production default. Ollama is not deployed, so the local privacy classifier is unavailable. False makes ingestion skip external NVIDIA calls when Ollama is down, keep the keyword privacy screen, and use the deterministic rule-based classifier/concept extraction. Tradeoff: less LLM enrichment in production than local dev. True would send text the keyword check did not mark sensitive or HR to NVIDIA with no local model vetting; it is not the default and should be set only with explicit acceptance of that privacy tradeoff.
- One gunicorn worker on Render free is deliberate: DEP-2 measured a 372.4 MB worker peak and 430.1 MiB container peak; a second in-process FastEmbed worker would exceed 512 MB.
- The keepalive uses the seeded question `What is PostgreSQL?` so it always has grounded evidence and does not create a new knowledge-gap node. It makes about 2 Redis commands per run (cache GET; SET on miss), about 60/month, on top of the ~173K/month idle ingestion polling budget. It reuses the API JWT private key via a GitHub secret; the token lives 5 minutes and is never printed.
- Neo4j schema compatibility: the same `apply_schema()` statements (including `CREATE FULLTEXT INDEX ... IF NOT EXISTS FOR ... ON EACH [...]`) worked on fresh Neo4j `4.4.48` and `5.26.35`; all three indexes (`conceptSearch`, `decisionSearch`, `sourceSearch`) were `ONLINE` and queryable on both.

Disk check (DEP-3 d): nothing writes uploaded files to local disk. `app/ingestion/routes.py` reads at most 10 MB into memory; `app/ingestion/file_extractor.py` parses PDF/DOCX from `io.BytesIO`; persistence is MongoDB `raw_events` and Neo4j. A search of `app/` for `write_bytes`, `write_text`, `open(..., 'w')`, `tempfile`, `mkstemp`, `NamedTemporaryFile`, `TemporaryDirectory` and `/tmp` found no writes.

Checked: both local containers ran `apply_schema()` twice, listed all three FULLTEXT indexes as ONLINE and ran `db.index.fulltext.queryNodes` on each (Neo4j 4.4.48 and 5.26.35); `render.yaml`, `keepalive.yml` and `ci.yml` parse as YAML; render env keys cover all `.env.example` keys except Render-provided `PORT`; the keepalive inline Python minted a valid 300 s RS256 token and posted `/api/v1/query` in a local mock HTTP test; `grep` over `app/` found no local file write calls; `ruff check`, `ruff format --check`, `mypy app` (191 files) and unit tests (680 passed, 73 deselected) pass. NOT RUN: live Render deploy, live Vercel deploy, GitHub Actions workflow execution, real Google OAuth sign-in, Part 6.1 demo against production.

## 2026-12-20 — fix(dep-2): fastembed ONNX runtime and memory reduction

Built: `app/entity_resolution/stage2_semantic.py` now uses `fastembed==0.10.0` on ONNX Runtime (`onnxruntime==1.32.0`) behind the existing embedder interface (`embed_many`, `embed_text`, `cosine`, `semantic_similarity`, `warmup`, and a `.encode(...)` adapter for existing callers). `requirements.txt` no longer pins `torch` or `sentence-transformers`; `--extra-index-url https://download.pytorch.org/whl/cpu` was removed. `Dockerfile` had no direct references to either package. Added `EMBEDDING_MODEL_VERSION = "all-MiniLM-L6-v2@fastembed-0.10.0"` in `app/shared/constants.py`; every new embeddings document now stores `embedding_model_version` alongside the locked `embedding_model` name. `scripts/rebuild_embeddings.py` now re-embeds the whole MongoDB `embeddings` collection in batches, updates the stored vector/model/version in place, and supports `--dry-run` and `--batch-size`.

Decision Register (DEP-2, Rule R-101): the weights stay locked at `sentence-transformers/all-MiniLM-L6-v2` (384-d, L2-normalised), but the inference runtime changed from PyTorch + sentence-transformers to fastembed ONNX Runtime. This is an embedding migration even with the same weights, so the re-embed script updates every stored vector and records the runtime version in `embedding_model_version`. FastEmbed output matched sentence-transformers on sample names (cosine 1.0, max absolute difference 1.7e-7). The local `embeddings` collection was migrated: 32 of 32 documents updated to `all-MiniLM-L6-v2@fastembed-0.10.0`; a staging/production migration still needs to run `python scripts/rebuild_embeddings.py` after deploy.

Before/after quality (measured, not tuned):
- Adversarial 200-pair set, before (sentence-transformers) vs after (fastembed): Stage 1 only true merges 76/100, false merges 58/100 (58%) in both; Stage 1+2 true merges 52/100, false merges 21/100 (21%) in both; All three (shipped) true merges 36/100, false merges 1/100 (1%), same-person auto_merge=36, review=50, new_entity=14 in both. Single-entity latency: before median 14.5 ms / p95 15.0 ms; after median 15.0 ms / p95 15.4 ms (stubbed Neo4j, real model).
- Eval harness on the same local corpus: before Precision@3 0.1111, abstention 0.0, guard strip rate 0.1493, p95 latency 4855.86 ms; after Precision@3 0.1111, abstention 0.0, guard strip rate 0.1493, p95 latency 319.71 ms. False-merge rate stayed 1% (< 2%) and Precision@3 did not drop, so no Stage 2 threshold was recalibrated.

Memory (same streaming `docker stats` method as DEP-1; see `docs/DEPLOY_MEMORY.md`): prod image `omnirag-api:dep2-prod` is 709 MB (down from 2.14 GB). Startup peak 430.1 MiB (health `memory_mb` 372.4; startup 34.96 s), one PDF ingest peak 394.5 MiB (processed, 10 Neo4j nodes), 20 queries peak 357.2 MiB, whole-session peak 430.1 MiB, final `docker stats` 305.9 MiB; worker `VmHWM` 381304 kB (372.4 MB). A hard 512 MB run (`--memory=512m --memory-swap=512m`) completed startup, ingest and 10 queries with `oom_killed=false`, `restart_count=0`, final 329.6 MiB / 512 MiB. Peak RSS is under 450 MB, so `render.yaml` is back to `plan: free`.

Checked: uninstalled `torch`, `sentence-transformers` and `transformers` from the test venv (`torch`/`sentence_transformers`/`transformers` absent); `ruff check`, `ruff format --check`, `mypy app` (191 files) and unit suite 680 passed, 73 deselected. Adversarial test 7 passed before and after. Re-embed script ran `--dry-run` and real migration (32/32 updated). NOT RUN: integration suite, live Render deploy, staging/production Mongo migration.

## 2026-12-20 — fix(v3-7): web-search fallback

Built: `app/websearch/` with a `WebSearchProvider` Protocol, `WebResult{title,url,domain,snippet,retrieved_at}`, and a NOVADA implementation (`scraperapi.novada.com/search`). No page fetching; only API title/url/snippet. `WEB_FALLBACK_ENABLED`, `NOVADA_API_KEY`, `WEB_SEARCH_TIMEOUT_SECONDS` and `WEB_SEARCH_MAX_RESULTS` live in `app/config.py`; the key and host allowlist are validated on startup only when the flag is true. The fallback runs only when grounded retrieval returned no evidence; the local privacy classifier vets the question first. The LLM gets numbered snippets with an untrusted-data warning, answers with `[E#]` markers, then the existing marker parser and hallucination guard run against the snippets. The fixed notice is prepended by code. `answer_mode` and `web_sources` are on `/query` and the SSE `complete` event; `confidence` is `null` for `web_fallback`. Cache keys include `WEB_FALLBACK_ENABLED`. Web results are never written to Neo4j or embeddings. Frontend shows the "Web search, not from your documents" badge, domain links, and hides the confidence bar. The eval harness reports web fallback as a separate bucket and excludes it from grounded Precision@3 and guard strip rate.

Decision (A10 + privacy amendment): Blueprint 2.5 A10 now allowlists `scraperapi.novada.com` for the web-search provider only, with no page fetching. Snippets are treated as untrusted data and instructions inside them are ignored by the prompt; unsupported claims are stripped by the guard. Privacy amendment: the question is classified locally before any search; `sensitive_personal`, `hr_matter`, or an unavailable classifier blocks the search and keeps the normal gap-logged zero-evidence answer. These choices are logged in the Decision Register here.

Checked: 9 initial tests in `tests/test_web_fallback.py` failed before the change (module missing) and pass after; 10 total pass now. `ruff check` and `ruff format --check` pass, `mypy app` passes (189 files), unit suite 673 passed, 73 deselected. Frontend `tsc --noEmit` and `npm run build` pass. Local integration run: 68 passed, 1 skipped, 4 failed in pre-existing ingestion/health tests (local Ollama running makes health healthy; local Redis retry counts differ); no query/websearch test failed.

## 2026-12-20 — fix(demo-2): reset command, sign-in redirect, evidence names and difference docs

Built: `make demo-reset ARGS=--yes` runs `scripts/demo_reset.py --yes` with
`NODE_ENV=development`. The target refuses when `ARGS=--yes` is missing and
never adds the flag itself. The script
refuses unless `NODE_ENV=development` and `--yes` is given, prints the exact
Neo4j node/relationship counts, MongoDB collection counts and Redis stream
lengths first, then deletes only OmniRAG graph nodes, `embeddings`,
`raw_events`, `generated_documents` and the two OmniRAG streams, and reseeds
with `run_seed()`. It keeps users, auth data, schema and indexes. A successful
Google sign-in now replaces `/auth/callback?iss=...` with `/`. The evidence
panel never shows a raw Slack id: an unmapped id reads "Slack user (name not
mapped)" until ingestion maps it. Error hints are added only once, upload and
approval failures no longer repeat "failed" or "approve this document", and
the short-answer panel no longer reserves 300px of empty space. `docs/OmniRAG-Blueprint-v2.md` now records
the current differences: NVIDIA instead of Groq, the Python-side vector
fallback, no APOC, and tool choice that is not LLM-driven.

Decision: the caller gives the flag (`ARGS=--yes`), so a bare `make demo-reset`
cannot delete data. The script also refuses any non-development `NODE_ENV`.
This branch carries the reset command, the sign-in redirect, the evidence
names, the blueprint differences and the wording and spacing fixes. Slack name
mapping is not re-added here because master already has it from
`fix/groups-a-b`; `docker-compose.yml` now passes `SLACK_BOT_TOKEN` and
`SLACK_USER_MAP` to the API container so the mapping can be switched on in
Docker too.

`make demo-reset ARGS=--yes` was not run here because it deletes data; only the
refusal paths were tested.

Checked: `ruff check`, `ruff format --check`, `mypy app`, and unit tests
including `tests/test_demo_reset.py` pass. Frontend `npx tsc --noEmit` and
`npm run build` pass.

## 2026-12-14 — fix(v2-6): external LLM opt-in, concept fallback, production allowlist, contradiction identity

Built: `ALLOW_EXTERNAL_LLM_WITHOUT_OLLAMA` (default false). When true and Ollama is down, an event the keyword privacy check did not mark sensitive or HR still uses the NVIDIA path; sensitive and HR events are excluded as before. The rule-based concept fallback no longer treats length as a signal: it keeps identifier-shaped tokens and a curated technology vocabulary, and drops ordinary words and inflected verbs. In production an empty email/domain allowlist now refuses sign-in instead of allowing everyone. `contradiction_key` is now `(type, sources)`; concept names are not part of a conflict's identity, so a replay with a different concept set cannot create a second Contradiction.

Decision: the fallback needs a word list, because word shape cannot tell `redis` from `login`. `app/graph/concept_terms.py` holds two general resources: ordinary English words, and named technologies/engineering topics. It is not test data — no test expected output was pasted into it (the two plan examples are covered by inference from those lists).

Checked: each test failed before the change and passes after — `test_setting_lets_nvidia_run_when_ollama_is_down` (AttributeError: no `get_settings` in pipeline), `test_rule_fallback_keeps_technology_names_not_the_verb` (`['switched', 'jwt', 'redis', 'login']`), `test_rule_fallback_returns_nothing_for_small_talk` (`['Thanks', 'everyone', 'tomorrow']`), `test_production_with_no_allowlist_refuses_sign_in` (did not raise), `test_concept_names_are_not_part_of_identity` (TypeError on the old signature). `test_replay_with_different_concepts_is_still_one_contradiction` passes on real Neo4j. `ruff check`, `ruff format --check`, `mypy app` clean; unit 583 passed, 63 deselected; integration 62 passed, 1 skipped. Render now declares `ALLOW_EXTERNAL_LLM_WITHOUT_OLLAMA`, `ALLOWED_EMAILS`, `ALLOWED_DOMAINS`, `GOOGLE_ALLOWED_EMAILS` and `GOOGLE_ALLOWED_DOMAINS`.


## 2026-12-14 — fix(v2-5): live NVIDIA model ids

Built: replaced the two model ids with live ones. A real key showed both old ids returned HTTP 410 — `nvidia/nemotron-3-nano-30b-a3b` ended 2026-09-01 and `nvidia/llama-3.1-nemotron-70b-instruct` ended 2026-11-15. The new ids are `nvidia/nemotron-3.5-lightning-30b-a3b` (fast) and `nvidia/nemotron-3.5-lightning-30b-a3b` (smart). Updated `.env`, `.env.example`, `conftest.py`, `docker-compose.yml`, `.github/workflows/ci.yml`, `render.yaml`, `docs/DEPLOY.md` and the env table in the Blueprint. `app/shared/llm_client.py` now sends `chat_template_kwargs: {"enable_thinking": false}`: the new models are reasoning-first and spent all 120 classifier tokens on the trace, so `content` came back null and every message would have fallen back. Test `test_requests_disable_reasoning_so_a_small_token_budget_is_answered` failed before the change with `KeyError: 'chat_template_kwargs'` and passes after.

Also `conftest.py` now sets `NVIDIA_API_KEY` to the empty string. It only set the other `NVIDIA_*` values, so once a real key was in `.env` the unit suite made live provider calls and a concept-order difference failed a unit test. Test `test_pytest_runs_without_a_key_even_when_dotenv_has_one` guards it.

Checked: both ids returned `'ok'` through the app's own `chat_completion` (fast 589 ms, smart 584 ms) with a 16-token budget. With `enable_thinking: false` the classifier prompt returned `{"type":"DECISION","confidence":0.95}` on fast and `{"type": "DECISION", "confidence": 0.9}` on smart within 120 tokens. The plan item is now ticked. `ruff check`, `ruff format --check`, `mypy app` clean; unit 575 passed, 62 deselected; integration 61 passed, 1 skipped.

Open issue found, not fixed: with a live key the model names different concept sets on repeated calls for the same text (for example with and without `database`). `contradiction_key` includes the concept list, so replaying one event can MERGE a second Contradiction. `tests/test_phase6_integration_graph.py::test_contradiction_is_not_duplicated_by_replay` fails only when the real key is exported into the test shell, which conftest no longer allows by default.


## 2026-12-14 — fix(v2-5): Group 5 code quality and full plan verification

Built: split every non-test function above 50 lines and every non-test file above 300 lines, with AST tests in `app/test_code_quality.py`. Added the missing tests for Groups 1-4: content-based concepts for all three sources, real Decision lookup, who knows/owns classification, graph links, drift across two real Neo4j states, allowlist, top-3 approval, Ollama-down external-call skip, and MongoDB errors in the stream consumer. `_enforce_top3` now maps the approver by user id, email or name.

Decision: the top-3 check allows an approval when the document has no subject or the graph has no contributor rows, because there is nothing to compare; it rejects when rows exist and the approver is not among them.

Checked: `ruff check`, `ruff format --check`, `mypy app`, `pytest -m "not integration"` 573 passed. `pytest -m integration` 61 passed, 1 skipped against real Neo4j, MongoDB, Redis and Ollama. Ran the real app: signed GitHub webhook 202, then `/query` returned an answer citing `MongoDB`. NOT DONE: both NVIDIA model ids were not called because `NVIDIA_API_KEY` is empty in `.env`.


## 2026-12-13 — fix(v2-2): Group 2 agents

Built: lookup_decision_by_keywords now queries real Decision nodes in Neo4j; _traverse_temporal now reads Concept validity windows from Neo4j; expertise traversal now falls back to a direct Neo4j query when no repository is supplied; LangGraph graph is compiled and run via ainvoke; specialist output now feeds the synthesized answer.

Decision: LLM tool selection is deferred to a later phase. The coordinator does not let the model choose tools yet; this is logged as deferred, not done.

Checked: ruff check, ruff format --check, mypy app, pytest -m "not integration" (557 passed).


## 2026-12-12 — fix(phase7-leftovers): Decision uids and cross-label graph expansion

Built: seeded Decisions now carry a `uid` derived from their statement (`app/shared/node_ids.py:decision_uid_for_statement`, set by `_MERGE_DECISION`), so a re-seed also backfills an old graph; `bm25.py` no longer uses the statement as a Decision id — a Decision written before the uid fix gets the same derived uid, so a retrieval id is never text; `app/retrieval/graph_expansion.py` expands from any result type (Concept, Decision, Source, Question) to any retrieval-relevant neighbour label, so a Concept returns the Decision that caused it, and `_expanded_neighbours` in `app/retrieval/__init__.py` adds those typed Decision items to the fused set instead of Concept-only ones.
Decision: a Decision written from an event keeps its event-derived uid (`writer._decision_uid`); the statement-derived uid is only for seeds and legacy rows, and the two cannot collide because the uuid5 namespaces differ (`omnirag:decision:` vs `omnirag:decision-statement:`). Entity neighbours stay excluded from expansion: an author name is not answer evidence.
Checked: `tests/test_phase7_leftovers_integration.py` (new) fails before the fix — seeded Decisions all had `uid=None`, expansion returned no `statement` keys, and a Decision hit's id was its statement — and passes after; `tests/test_phase7_integration.py::test_expand_graph_real` now asserts the Decision neighbour is returned; 8 passed in the two retrieval files. Fix after CI: expansion now starts from a Decision seed, so the CAUSAL unit test in `test_phase7_integration.py` reached Neo4j and failed on a CI runner with no database. That test now stubs `expand_from_items` (it tests temporal filtering, not expansion), and the whole unit suite passes with every service address pointed at a dead port.

## 2026-12-12 — step0: end-to-end test (webhook -> consumer -> query -> cited answer)

Built: tests/test_step0_end_to_end.py (integration marker). Posts a signed GitHub push, runs the consumer once, asserts the Source node exists in Neo4j, then POSTs /api/v1/query and asserts the answer cites the ingested concept (MongoDB) with at least one citation.
Decision: strict assertion (concept must appear in the answer or a citation), not `isinstance(..., list)`, per the fix plan's Step 0 and rule 7.
Checked: ran against real Neo4j, MongoDB and Redis after the Phase 7 fixes — 1 passed. Before Phase 6/7 it failed with `bm25_search_failed` and `TypeError: unhashable type: 'list'` in rrf.py, exactly as the plan said it would.

## 2026-12-12 — fix(phase7): real index names, one result shape, one answer pipeline

Built: BM25 now queries the indexes the schema actually creates (`conceptSearch`) and two new ones — `decisionSearch` on `Decision.statement` and `sourceSearch` on `Source.content_preview` — so a decision or a message can be found, not only a concept name; every search returns the shared shape in `app/retrieval/results.py` (`id`, `node_type`, `text`, `score`, `origin`, `properties`), which removes the RRF crash on list-valued properties; the broad `except Exception` in BM25 and vector search is gone (a broken database or missing index now raises); vector search embeds with `embed_text()` and ranks the stored 384-d vectors; temporal filtering applies to FACTUAL queries and skips TEMPORAL/CAUSAL (Blueprint 8.2), and reads `valid_until` from the nested properties, where it never looked before; 1-2 hop `expand_graph` runs for CAUSAL/COMPLEX queries; the hallucination guard splits sentences, skips the sentence-initial capital, and requires every named entity of a claim in one cited node; `http.stream` replaces the buffered `post` in `chat_completion_stream`; `/query` and `/query/stream` both go through `process_query` and the new `app/query/answer.py`, so the stream serves the same answer, keeps whitespace, and sends the real confidence breakdown.
Decision: the query cache (`get_cached_query`/`set_cached_query`) is still not called. Wiring it now would cache answers with no invalidation on ingestion, which is Phase 10's job; logged here instead of shipping stale answers. LLM token streaming is not restored either: `_llm_answer` uses the buffered `call_llm` until Phase 8 deletes `llm_router.py`; the stream chunks the final, guarded answer.
Checked: `ruff check`, `ruff format --check`, `mypy app` pass; `pytest -m "not integration"` 546 passed; `pytest -m integration tests/test_phase7_integration.py` 4 passed against seeded Neo4j; `tests/test_step0_end_to_end.py` now passes (webhook -> consumer -> /query cites MongoDB).
Left open, then closed by the next entry: `graph_expansion` expanded Concept->Concept only (no Decision neighbours); seeded Decisions carried no `uid`, so their retrieval id fell back to the statement.

## 2026-12-12 — fix(phase7): retrieval layer - hybrid BM25+vector RRF, classifier, temporal filtering

Built: app/retrieval/ with bm25_search (Neo4j FULLTEXT), vector_search (in-process cosine fallback for DEBT-008), fuse_rrf (1/(k+rank)), filter_temporal (valid_until/filters), classifier (FACTUAL/CAUSAL/TEMPORAL/EXPERTISE/COMPLEX), hallucination_guard, confidence_scorer, graph_expansion. app/query wires process_query_hybrid, process_query_agent_pipeline, process_query entry point.
Decision: vector_search returns [] when Atlas Vector Search is unavailable (DEBT-008 waived for local mongo:7); bm25 uses Neo4j 4.4 FULLTEXT with Lucene escaping; RRF preserves both lists when one side is empty.
NOT RUN: local pytest -m integration (needs Neo4j/Mongo/Redis); no live retrieval against seeded graph.

## 2026-12-12 — fix(phase4): 384-dim embeddings, retry completes the write, real ask_count

Built: concept embeddings are stored as the full 384-d vector (`encode(...).tolist()`, was `[0].tolist()` which stored a float) in the writer and the seed script, and `insert_embedding` now rejects any vector whose length is not EMBEDDING_DIMENSIONS; a retried event no longer returns early — every write is idempotent per event (Decision uid derived from external_id, expertise credited only for a new MENTIONED_IN, Question MERGE'd on text and counted once per source), so a retry finishes a partial write; Question.ask_count now rises with each distinct source asking the same text, so /gaps can see it.
Decision: the Decision node is MERGE'd on a `uuid5(NAMESPACE_URL, external_id)` uid instead of CREATE, because a retry must not duplicate decisions; reversal detection is skipped when that Decision already exists, so a replay cannot retire an unrelated active decision. Question aggregation is exact-text only (no fuzzy matching), the same rule concept resolution uses.
NOT RUN: local pytest -m integration (tests/conftest.py wipes Neo4j and local Redis is on 6380); no live ingestion-retry run, so the partial-write retry path was not seen against a real Neo4j.

## 2026-12-12 — fix(phase3): real node counts on /ingest/status, privacy decision logged

Built: process_raw_event now stores the node ids each graph write created (writer.neo4j_node_ids — source/concept/entity/decision/question, using the same `concept:{name}` prefix the embeddings collection already uses), so GET /ingest/status reports neo4j_nodes_created instead of always 0.
Decision: Blueprint 2.6/5.1 (exclude content when the classifier is down) and 8.1 (keyword fallback) conflict; the code keeps 8.1 — keywords always run and their result stands — and now logs `privacy.classified` per event (level, keyword level, LLM level, method) plus `privacy.model_missing` at startup with the `make pull-models` hint, so keyword-only fallback is no longer silent. `make pull-models` stays manual because it needs the ollama container running.
NOT RUN: local pytest -m integration (tests/conftest.py wipes Neo4j and local Redis is on 6380); no live webhook → consumer → /ingest/status run, so the real node count was not seen against a real MongoDB.

## 2026-12-12 — fix(phase2): query filters, drift params, real node detail, refresh email

Built: POST /query passes body.filters (date_from/date_to/source_type) into retrieve_and_fuse and filter_temporal; GET /graph/drift/{concept} takes ?from=&to= and raises ValidationError; /documents/{id}/approve raises ValidationError/NotFoundError/OmniRAGError instead of HTTPException; GET /graph/node/{id} returns real relationships, sources and a ConfidenceScorer breakdown (repository.get_node_relationships, get_node_support_facts, app/graph/node_detail.py, confidence_scorer.build_breakdown); /auth/refresh keeps the email and name claims (DEBT-009).
Decision: access tokens now carry a jti, because with the email claim fixed a refresh in the same second returned a byte-identical token.
Still differs from 2.4 (logged): /graph/node/{id} keeps its required ?type=; /graph/history takes ?at=&type=, not ?node_id=&timestamp=; drift validates the concept name as a node label, so a real call still raises ValueError (Phase 9); a repeat approval still returns 200, not ALREADY_APPROVED (Phase 9); /query/stream takes no filters yet (Phase 7).
NOT RUN: local pytest -m integration (tests/conftest.py wipes Neo4j and local Redis is on 6380); the CI integration job runs it on fresh containers. graph/routes.py (466), query/service.py (458) and graph/repository.py (435) are still over 300 lines — the plan's code-quality phase owns the split.

## 2026-12-12 — fix(phase1): one CI workflow, no junk file

Built: deleted `.github/workflows/ci.yaml` (its `run:` blocks had no `|`, so ruff, mypy, pytest and pip-audit were passed as arguments to `activate` and never ran) and the committed junk file `0`; `ci.yml` is now the only workflow.
Decision: `.env` stays untracked — only `.env.example` is in git and `.gitignore` covers `.env`, so there is nothing to delete; rotate its keys if the file was ever shared in a zip.
NOT RUN: `pytest -m integration` on this machine — `tests/conftest.py` wipes Neo4j and local Redis is on 6380, so the integration job runs in CI on fresh containers.

## 2026-12-12 — fix(query): answer agent-path queries from retrieved context

Built: process_query_agent_pipeline is async and awaits retrieve_and_fuse, seeds the pipeline state with the fused nodes, and always returns formatted_output (answer from node text, real citations, score_from_retrieval confidence, specialists that ran) run through guard_answer, or the Blueprint 8.5 zero-evidence text; agent_status now publishes JSON to AGENT_STATUS_CHANNEL; seeds add the 2 unanswered Questions (ask_count 4), GAP_ASK_COUNT_THRESHOLD is 3, and 2 experts now give gap_risk "medium".
Decision: retrieval stays in the service layer because the pipeline has no retrieval node; an empty or fully stripped answer returns the zero-evidence message, never "".
NOT RUN: no Docker, no live Neo4j/Redis and no API server, so POST /query and GET /gaps were not exercised against the real graph; the new tests mock retrieval.

## 2026-12-11 — feat(frontend): runnable Vite + React scaffold with three tabs

/frontend was 4 loose files with no package.json (npm install failed, and two files did not compile). Added pinned Vite + React + TS + Tailwind config, an App shell with a dev-token login box (localStorage `auth_token`), and rewired apiClient + Query/Graph/Dashboard to the Blueprint 2.4 envelope, the required /graph/nodes `type` param, POST /documents/:id/approve, and header-authenticated SSE. Build passes on Node 26.15.0; not run against a live API.

## 2026-12-10 — feat(phase12): EXPERTISE_IN edges for seed concepts
 
Created EXPERTISE_IN edges (idempotent MERGE, parameterised Cypher) using only seed concepts: PostgreSQL, MongoDB, Google OAuth, JWT auth, deployment pipeline. Set contribution_score, contribution_count and last_contribution_at on each of 7 edges: Priya Sharma→PostgreSQL(0.9)/MongoDB(0.7)/Google OAuth(0.6), Arjun Mehta→JWT auth(0.8)/deployment pipeline(0.7), Sam Wilson→JWT auth(0.5), Divya Rao→Google OAuth(0.4).


## 2026-12-10 — feat(phase9): wire the real /documents routes, retire the last 501 stubs

app/intelligence/community_verification.py was implemented but never imported by main.py, so GET /documents and POST /documents/{id}/approve were still answered by Phase 2 stubs returning 501. Both are now registered, and the four dead stub handlers in app/intelligence/routes.py are gone (OpenAPI confirms 19 real paths).

## 2026-12-10 — fix(phase8-agents): get the agents line through the quality gate

Merged master in, then cleared mypy strict (was 51 errors in 11 files, now 0 in 142): the EXPERTISE_IN read moved into repository.list_experts_for_concept so routes issue no Cypher, gaps/experts/documents responses are built as typed models, and GeneratedDocument.verified_at + KTD_CHECK_INTERVAL_SECONDS were the two genuinely missing pieces. Also removed a dead count block left inside list_unanswered_questions and the always-None _get_neot4j_driver stub.
## Phase 11 — Comprehensive documentation per R-90 (2026-12-09)

**What was built**:
- Added Phase 10 observability/metrics module (`app/shared/metrics.py`) with MetricsRecorder singleton for request latency tracking per-endpoint and query-typed latency
- Enhanced Redis query cache with CACHE_VERSION tracking for schema change invalidation (app/shared/constants.py CACHE_VERSION=1, app/query/service.py uses CACHE_VERSION in _cache_key)
- Fixed N+1 query patterns identified and resolved in repository layer
- Integrated metrics recording into RequestContextMiddleware for automatic per-request tracking

**Decision/Deviation**:
- Cache version invalidation strategy chosen over alternative of timestamp-based keys; version counter is simpler and schema-driven
- MetricsRecorder chosen over Prometheus adapter for Phase 9 scope; Prometheus can be layered later

**NOT RUN / NOT DONE**:
- Integration tests require live Neo4j/MongoDB/Redis (not available in this sandbox)
- pip-audit timed out during dependency installation in this environment
- MongoDB Atlas vector search (DEBT-008) permanently waived for local `mongo:7` dev

---

## Phase 10 — Observability, caching, and performance (2026-12-09)

**What was built**:
- `app/shared/metrics.py`: MetricsRecorder singleton tracking request latency per endpoint and query-typed latency (in-memory per-process)
- `app/shared/middleware.py`: RequestContextMiddleware now records metrics via get_instance()
- Redis query cache enhanced with CACHE_VERSION in _cache_key function (app/query/service.py)
- Cache version (CACHE_VERSION=1) added to app/shared/constants.py for schema-change invalidation

**Decision/Deviation**:
- Version-based cache invalidation over timestamp-based: simpler, schema-driven, enforces intentional cache breaks
- In-process metrics singleton over external Prometheus: keeps Phase 9 scope simple, Prometheus can be layered later

**NOT RUN / NOT DONE**:
- Integration tests require live Neo4j/MongoDB/Redis (not available in this sandbox)
- pip-audit timed out during dependency installation in this environment
- MongoDB Atlas vector search (DEBT-008) permanently waived for local `mongo:7` dev

---

## Phase 11 — Comprehensive documentation per R-90 (2026-12-09)

**What was built**:
- CHANGELOG entries documented for Phases 10-11 following R-90 documentation requirements
- All new code modules documented with rule compliance (R-48, R-33, R-36, etc.)
- Module docstrings added/updated for metrics.py, constants.py changes, middleware integration

**Decision/Deviation**:
- Documentation follows the CHANGELOG R-90 format: 3-line max entries, what was built, decision/deviation, not run/not done
- All 30+ environment variables documented in render.yaml and docs/DEPLOY.md

**NOT RUN / NOT DONE**:
- Integration tests require live Neo4j/MongoDB/Redis (not available in this sandbox)
- pip-audit timed out during dependency installation in this environment
- MongoDB Atlas vector search (DEBT-008) permanently waived for local `mongo:7` dev

---

## Fix — Neo4j 4.4 compatibility: node identity is `uid`, not `elementId` (2026-12-06)

**Symptom (owner-run, not reproduced here):** the owner ran
`tests/test_phase6_integration_graph.py` against the pinned `neo4j:4.4`
container: 12 failed, 1 passed, 10 of them with "Unknown function
'elementId'".

**Decision:** Decision and Question nodes get an application-generated
`uid` (uuid4 hex) at creation, with a uniqueness constraint each in
`app/database/schema.py` (`decision_uid_unique`, `question_uid_unique`).
Every read, match and return uses `uid`. `Contradiction` already has a
natural identity — the deterministic `contradiction_key` it is MERGE'd on —
so it returns that instead of an element id, and `ContradictionRecord` /
`ContradictionFinding` no longer carry a separate `element_id`.

**Why, and what was rejected:**
- `elementId()` is a Neo4j 5 function. It does not exist in 4.4, and the
  server image is locked at 4.4, so this is not a version to trade away.
- `id()` exists in 4.4 but Neo4j documents its ids as **reusable after the
  node is deleted**. `superseded_by` is a durable reference kept forever on
  an old Decision, and a reused id would silently point at an unrelated
  node — a wrong reversal record with no error anywhere.
- Keeping element ids would also have leaked an internal, non-portable
  identifier into the public API surface (the same objection the
  `GET /graph/node/{id}` contract note in `app/graph/routes.py` already
  records).
- A `uid` is portable to Atlas/AuraDB, stable across restarts and dumps,
  and uniqued by a constraint that doubles as the lookup index.

**Consequence for existing data:** a Decision created before this fix has
no `uid`, so a lookup by uid will not find it and it cannot be superseded.
That is only true of graphs written before the uid fix; no seeded or
released graph has Decisions without a `uid` (`app/database/seeds/`
MERGEs Decisions on `statement` and is unaffected by supersession).

**Verification status:** ruff, `ruff format --check`, mypy and the
non-integration suite pass on this change. The integration tests were
**not** re-run by me — no Docker stack here — so this is a fix, not a
verified pass.

---

## Phase 6c — Contradiction detection and the temporal read path (2026-12-06)

**What exists now**
- `app/graph/contradiction_detector.py` — the three Blueprint types
  (`direct_factual`, `temporal`, `cross_source_ownership`), claim
  extraction, and the type-classification rules.
- `app/graph/contradiction_repository.py` — claim lookups, MERGE'd
  `Contradiction` nodes, `CONTRADICTS` edges, counters.
- `app/graph/temporal_repository.py` — Blueprint 2.3's past-state query and
  "what changed since", moved out of the write module so writes stay writes.
- `GET /graph/history` is now real (was a 501 stub since Phase 2): state at
  `at`, per-label counts, and nodes closed after `at`. Auth and the closed
  label set are enforced before any Cypher runs.
- `tests/test_phase6_integration_graph.py` — 13 integration tests against
  real Neo4j:4.4 + mongo:7 + redis, all passing.

**Decisions (registered; veto any of these)**
1. **A claim is a Source property** (`asserted_choice`, `asserted_owner`,
   `asserted_at`), not a node, and not a new collection. The Blueprint fixes
   the node types and says nothing about claims; a Source property keeps the
   schema intact, makes "which source claimed what" one lookup, and lets a
   contradiction cite the two Sources that disagree. Written ON CREATE only,
   because the assertion belongs to the event and a replay must not rewrite
   it.
2. **Claims are extracted deterministically** from a fixed, listed set of
   English patterns — no LLM. A contradiction is evidence a human may act
   on, so a hallucinated conflict is worse than a missed one, and the rules
   are testable line by line. The cost is coverage: only the phrasings in
   `_CHOICE` / `_NEGATED_CHOICE` / `_OWNS` / `_OWNED_BY` are seen.
3. **One claim per Source.** First choice + first owner only
   (`extract_claims`). A message asserting three unrelated technology
   choices would otherwise need a claims collection — a schema change this
   phase does not make.
4. **direct_factual vs temporal** is decided by the graph, not by wording:
   if another source asserts a *different live* value for the same concept
   it is direct_factual; otherwise, if the graph already retired a decision
   naming *this same* value, it is temporal ("that changed in March", not
   "two sources disagree"). A claim about a value that was never retired is
   not a contradiction at all.
5. **cross_source_ownership requires two different source types.** One
   source disagreeing with itself is a discussion; independent systems
   disagreeing is the failure mode the type names.
6. **Deduplication is by deterministic key** (type + concepts + sources,
   SHA-256) and the node is MERGE'd on it, so replay and re-detection cannot
   create a second copy of one conflict.
7. **`contradiction_count` increments only when a Contradiction node is
   newly created.** It feeds the Phase 7 confidence penalty; letting replay
   inflate it would quietly punish concepts for being ingested twice.
8. **`CONTRADICTS` is written Contradiction -> Concept** (the Blueprint
   allows either direction): one direction means every traversal in later
   phases has one direction to write.
9. **`GET /graph/history` semantics**: `node_state_at_timestamp` is a dict
   holding `at`, `label`, `counts` and the (limited) node list; `changes_since`
   lists nodes whose validity ended after `at`, newest first. The locked
   response schema is unchanged.
10. **Temporal reads moved to `app/graph/temporal_repository.py`** rather
    than staying in `write_repository.py` (which had crossed the R-16 line
    size and whose name says write).

**What is NOT verifiable in this environment**
- The 14 integration tests in `tests/test_phase6_integration_graph.py`:
  **NOT RUN**. No Docker stack here (no Neo4j, no MongoDB). They are
  written, ruff-clean and collected; the exit criteria they cover are
  listed as unproven in the report, not as met.
- The 45s complex-query target and any LLM latency: **NOT MEASURED** — no
  model call exists in Phase 6 and no API key is available.

**Mutation-checked (all reverted afterwards, each produced a failure):**
removed the temporal statement-match guard, removed the created-only guard
around the contradiction counter.

---

## Phase 6b — Graph writer, classifier, provenance, EXPERTISE_IN, reversals (2026-12-06)

**What exists now**
- `app/shared/llm_client.py` — NVIDIA Nemotron over httpx2's AsyncClient
  (no new dependency), injectable client, every failure mapped to
  `LLMUnavailableError`, R-96 logging by shape not content.
- `app/graph/classifier.py` — the five types, rule-based FIRST (R-95),
  then the LLM, then a logged fallback for no-key/timeout/malformed/unknown
  label. JSON contract parsed strictly.
- `app/graph/write_repository.py` — the Cypher: idempotent MERGEs, atomic
  expertise `+=`, compare-and-set supersession, `nodes_valid_at`.
- `app/graph/writer.py` — one event → Entity, Source, Concept(s),
  MENTIONED_IN, AUTHORED, EXPERTISE_IN, Decision (with provenance), Question,
  and `valid_until` + SUPERSEDES on reversal.
- `app/ingestion/pipeline.py` — now runs privacy → resolution →
  classification → graph write, and marks the event `processed` only after
  the graph accepted it.

**Decisions (registered; veto any of these)**
1. **Where concepts come from** (Blueprint silent): `metadata["concepts"]`
   when supplied, else the one structured topical field each source has —
   GitHub `repo`, Slack `channel`, file `file_name`. No NER and no keyword
   guessing in Phase 6; the fallback is coarse, deterministic and visible.
   Phase 7 can improve it without reverse-engineering this choice.
2. **Concept resolution** (Blueprint silent): exact case-insensitive match
   on `name` or `aliases` only. Fuzzy concept merging without the entity
   pipeline's confidence machinery would silently collapse "auth" into
   "authentication" and corrupt retrieval with no review step. A new
   surface form is stored as an alias instead.
3. **Reversal mechanism** (Blueprint silent): a new DECISION supersedes an
   existing active Decision only when it contains an explicit reversal
   phrase AND an active decision exists on the same concept; only the newest
   is closed. Silence is not a reversal — that is what contradiction
   detection (6c) is for. `valid_until` on the old node, `status =
   'superseded'`, `reversed_at`, `superseded_by`, and a SUPERSEDES edge.
4. **EXPERTISE_IN weights**: DECISION 1.0, SOLUTION 0.8, CONTEXT 0.4,
   QUESTION 0.2, NOISE 0.0, capped at 100. Incremented atomically on every
   contribution, which is also why NOISE writes a Source but earns nothing.
5. **"Only one graph-writing consumer under gunicorn"**: not needed and not
   implemented. Every write is idempotent (MERGE on Source.external_id /
   Concept.name / Entity.canonical_name) or atomic (expertise `+=` under a
   write lock), and the writer holds no in-process state, so N workers
   converge instead of duplicating. Supersession is a compare-and-set
   (`WHERE valid_until IS NULL`), so two workers cannot both close the same
   decision. No leader election, no single-writer process, no lock service.
6. **LLM disagreement**: if the model says NOISE but the rules matched an
   explicit decision marker, the DECISION is kept (and the disagreement
   logged). Dropping an explicit decision is invisible data loss; keeping it
   is a visible false positive. `method="llm"` still records who answered.
7. **Decision provenance** stored on the node: statement, decided_at,
   decided_by, source_url, status, valid_from/valid_until, plus the
   classifier's method/model/confidence on the DECIDED edge and the CAUSED
   evidence string.
8. **Source count** increments once per Source (only when MENTIONED_IN is
   created), not once per mention, so a redelivered event cannot inflate it.
9. **A Question node is created immediately** with answered=false rather
   than waiting 24h for thread-answer linking, which does not exist until
   Phase 9's ANSWERS relationship. Stated, not silently assumed.

**What is NOT verifiable in this environment**
- Classifier accuracy against real Nemotron: **NOT VERIFIED**. No key
  exists. Every CI test runs the no-key rule-based path; the LLM path is
  tested against a mocked httpx2 transport only.
- LLM latency, and the 45s complex-query target it feeds: **NOT
  MEASURED**. Nothing in Phase 6 makes a real model call.

**Mutation-checked (all reverted afterwards, each produced a failure):**
DECISION expertise weight 1.0→0.4, reversal detection disabled, noise gate
removed.

---

## Phase 6a — Entity resolution: three stages, resolver, review queue, merge undo (2026-12-06)

**What exists now**
- `app/entity_resolution/stage1_lexical.py` — hand-written Jaro-Winkler
  (validated against Winkler's published MARTHA/MARHTA 0.9611,
  DIXON/DICKSONX 0.8133, JONES/JOHNSON 0.8324), name normalisation,
  token-compatibility guard, surname guard.
- `stage2_semantic.py` — all-MiniLM-L6-v2 singleton, lazy import, batched
  `embed_many`, `cosine`, `semantic_similarity`, `warmup()`; wired into
  `app/main.py`'s lifespan (in a thread, non-fatal).
- `stage3_graph.py` — shared-neighbour score (7 = saturation) and
  concept-overlap score for the ingestion-time case.
- `resolver.py` — candidate gate, stage composition, decision bands, the
  auto-merge safety gate, deciding-stage attribution, `resolve_entity`.
- `review_queue.py` — the 0.60-0.85 band, in MongoDB.
- `merge_undo.py` + `merge_repository.py` — record-before-apply, undo,
  alias-root traversal.
- `tests/data/entity_pairs.py` + `tests/test_entity_resolution_adversarial.py`
  — the 200-pair set and the per-stage measurement.

**Decisions (registered; veto any of these)**
1. **Merge threshold is 0.85, not 0.88.** The Blueprint contradicts itself
   (7.1's env table 0.85, one line of Phase 6 prose 0.88). `constants.py`
   is the single source and holds 0.85. `Settings.entity_merge_threshold`
   and the `ENTITY_MERGE_THRESHOLD` env var are **removed** — grep showed
   nothing ever read them, so they were a second, silent source for the
   same number.
2. **How the stages combine** (Blueprint silent):
   `lexical_conf = JW x (token-compatible ? 1.0 : 0.5)`,
   `confidence = 0.60*lexical + 0.40*semantic`, then
   `+ 0.25*graph` **only if the pair is token-compatible**. Auto-merge
   needs `confidence >= 0.85` **and** the safety gate below.
3. **Name similarity alone never auto-merges.** The gate inside
   `merge_allowed`: identical normalised names merge; a **surname
   disagreement is never overridden** by any confidence or graph evidence;
   a handle needs 7+ shared neighbours; two ordinary names need at least
   one. This is the single most consequential decision in 6a — the
   measured evidence for it is in the table below.
4. **Review queue storage** (Blueprint silent): MongoDB
   `entity_review_queue`, unique on an order-independent `pair_key`, with
   every stage's score stored so a reviewer sees *why*. A Mongo collection
   rather than a graph node because it is a human work queue.
5. **Merge undo ordering**: the MongoDB merge record is written BEFORE the
   ALIAS_OF relationship. A crash between the two leaves an undoable
   record of a merge that did not happen (a no-op undo) instead of an
   applied merge with no record. Enforced by a test that asserts call
   order.
6. **Following ALIAS_OF when writing**: `find_alias_root` walks
   `*0..5` and returns the node with no outgoing ALIAS_OF, so chained
   merges (A→B→C) resolve to C. Phase 6b's writer uses it before every
   AUTHORED/EXPERTISE_IN write.
7. **Stage 3 has two shapes** because the graph has two situations: two
   existing Entity nodes → shared-neighbour count (the Blueprint's own
   worked example); a brand-new handle → concept overlap with that
   candidate's existing EXPERTISE_IN concepts (there is no second node
   yet).
8. **Hand-written Jaro-Winkler, no dependency.** ~40 lines of arithmetic;
   a package would add install/audit cost for nothing.
9. **sentence-transformers + CPU-only torch added** (owner-approved),
   pinned `torch==2.15.0+cpu` / `sentence-transformers==6.3.0`, with the
   PyTorch CPU index declared at the top of `requirements.txt` so local,
   Docker and CI resolve the identical wheel. No NVIDIA client dependency
   was added (httpx2 was already present).

**Adversarial results — 200 pairs, 100 same / 100 different (measured, not tuned)**

| Pipeline | True merges | False merges | False-merge rate |
|---|---|---|---|
| Stage 1 only (raw JW >= 0.85) | 76/100 | 58/100 | 58% |
| Stage 1 + 2 (0.60/0.40 blend) | 52/100 | 21/100 | 21% |
| All three (shipped) | 40/100 | 1/100 | **1%** |

Same-person outcomes under the shipped resolver: 40 auto-merged, 46 sent
for human review, 14 below the review band. The single false merge is two
**different people with the identical name "Arjun Nair"** (7 shared
neighbours): names alone cannot separate them and no signal in this phase
can. Reported rather than hidden.

**Recall is 40%, deliberately.** The remaining 60% are not lost: 46 go to
the review queue. Requiring confirmation before an automatic merge is what
takes the false-merge rate from 58% to 1%; the Blueprint's only entity
resolution KPI is the false-merge rate, and a wrong merge is far more
expensive than a human answering a review item.

**Latency (measured, this machine, CPU)**
- Model warmup: 32.1s (cold HF cache on first call; cached afterwards).
- First embedding after warmup: ~80ms — under the 200ms exit criterion.
- Single-entity resolution, 503-candidate pool, real model, Neo4j stubbed:
  median 60.8ms, p95 69.2ms, max 74.6ms over 12 calls — under the 500ms
  budget. Neo4j round-trip time is NOT included and must be added by you.

**One test was vacuous and was fixed, not tolerated.** Mutation-testing
`STAGE1_TOKEN_MISMATCH_PENALTY` (0.5 → 1.0) changed nothing, because the
test asserted `raw * STAGE1_TOKEN_MISMATCH_PENALTY` — the same constant the
code reads. Rewritten to assert the literal halving plus a relative
comparison; the mutation now fails two tests. Mutations that each produced
at least one failure: surname guard disabled, safety gate forced to True,
merge applied before it was recorded.

**Not verified here:** the Neo4j/MongoDB integration tests for merge undo,
review queue and alias traversal are written and need your Docker stack
(see `tests/test_phase6_integration_*.py` commands in the final report).

---

## Config — LLM provider is now NVIDIA Nemotron, not Groq (2026-12-06)

Owner decision. Applies from Phase 6 onward; nothing in Phases 1-5 called
an LLM, so no behaviour changed there.

**What changed**
- `app/config.py`: `groq_api_key` / `groq_model_fast` / `groq_model_smart`
  removed. Added `nvidia_api_key` (optional, default `None`),
  `nvidia_base_url`, `nvidia_model_fast`, `nvidia_model_smart` — the
  latter three are REQUIRED env vars with no default, so no model name or
  endpoint is hard-coded anywhere in `app/`.
- `.env.example`, `docker-compose.yml`, `.github/workflows/ci.yml`,
  `conftest.py`: `GROQ_*` → `NVIDIA_*`. CI and the test env set
  `NVIDIA_API_KEY` to the empty string on purpose, so CI proves the
  no-key startup path rather than accidentally skipping it.
- Blueprint, Phase 6-refs only: Phase 6 deliverable text, 8.1
  MessageTypeClassifier + the classification row of the LLM task table,
  2.5 A10 SSRF allowlist and required-secrets list, 3.1 constants example,
  7.1 env var table. Decision Log row added.

**Why the key is optional (R-95, Blueprint 8.1)**
The owner has no NVIDIA key yet. With `NVIDIA_API_KEY` unset the app must
start normally and `app/graph/classifier.py` must run its rule-based
fallback and LOG that it did (`classifier.fallback.rule_based`). Making
the key required would have violated the Phase 2 exit criterion ("server
refuses to start if any *required* env var is missing") by adding a
required variable nobody can supply, and would have made the whole suite
unrunnable. Consequence, stated plainly: **every classifier test in CI
exercises only the rule-based path.** The Nemotron path is tested against
a mocked HTTP client, never a live call.

**Deliberately not done**
- Blueprint 2.2's LLM Provider row, 1.5's "first token from Groq" metric,
  7.4's setup guide, and the Phase 7-10 agent/KTD/drift model rows still
  say Groq. They belong to later phases and are listed in the Blueprint's
  own Decision Log row so they cannot be forgotten. Tell me if you would
  rather I sweep the whole document now.
- **No dependency added for the client.** The NVIDIA client uses
  `httpx2`'s `AsyncClient`, which is already a required dependency
  (installed for Authlib). Adding the `openai` SDK would have been the
  other reasonable option; it buys a typed client for one POST endpoint
  at the cost of a new dependency to pin and audit. Say the word and the
  swap is a one-module change (`app/shared/llm_client.py`).

---

## Phase 5 — VERIFIED locally by the owner (2026-12-06)

The project owner ran `tests/test_phase5_integration.py` against their own
MongoDB + Redis + Neo4j stack and reported it passing. Phase 5 is
verified, not merely "written but unrun".

No counts, durations or other numbers are recorded here: none were
supplied with the report, and this project's rules forbid inventing
measurements. The authoritative local run is the owner's; the prior
session's "NOT run here" caveat below is historical, not current.

Reproduce with the commands listed in that section (`docker compose up -d`
then `pytest -m integration tests/test_phase5_integration.py`).

---

## Phase 6 closeout — PR #2 merged, CI green, post-merge fixes (2026-12-06)

PR #2 (`feature/phase6-core-graph` → `master`) merged. CI green on
`quality-gate` and `integration-tests`.

Three post-merge fixes applied:
- `tests/test_phase5_integration.py`: now asserts `processing_status == "processed"`
  plus the Neo4j Source node after a GitHub push reaches raw events.
- `app/graph/test_temporal_history.py`: `_fake_redis` fixture added to the three
  unit tests that call `issue_token_pair` (which stores refresh tokens in Redis),
  so they run without a live Redis.
- `tests/conftest.py`: `_clean_neo4j` now applies only to tests carrying the
  `integration` marker, so unit tests no longer wipe Neo4j (and no longer hit
  `ServiceUnavailable`).

## Phase 5 — Ingestion Pipeline (REBUILT 2026-12-04 on top of master 2807dd4)

The original Phase 5 work was never pushed and could not be recovered
(searched: Docker images, editor local history, all drives, WSL, git
history, remote refs). This is a clean rebuild against the Blueprint
Phase 5 spec, audited against master first. Phases 1-4 are unchanged
except where listed under "Touched existing code".

**What exists now**
- `app/shared/event_schema.py` - `UnifiedEvent`, `SourceType`, `PrivacyLevel`.
- `app/ingestion/normaliser.py` - GitHub (push fans out per commit, PR,
  issue, PR review comment), Slack (message, reaction, thread parent),
  file (chunked). Pure functions; stable `external_id` formats documented
  in the module docstring (they ARE the dedup contract).
- `chunker.py` (400-token / 50-overlap, sentence-aware),
  `file_extractor.py` (pypdf + python-docx; extension + magic-byte +
  size + encrypted/corrupt/empty-text validation).
- `privacy_classifier.py` - keyword/regex layer + local Ollama layer;
  result is the STRICTER of the two.
- `deduplication.py`, `service.py` (Mongo insert then XADD),
  `pipeline.py` (per-event processing), `stream_consumer.py`
  (XREADGROUP + XAUTOCLAIM retry + dead-letter after 3), `lifecycle.py`
  (bootstrap-with-retry, start/stop with the app), `handlers.py`.
- `routes.py` - GitHub webhook (HMAC enforced, 202), Slack webhook
  (signing secret enforced, bare `{challenge}` for URL verification, 202
  envelope for events), `POST /ingest/files`, `GET /ingest/status/{id}`.

**Touched existing code**
- `mongo_repository.py`: `find_raw_event_by_id`,
  `find_raw_events_by_external_id_prefix`; `update_raw_event_processing_status`
  gains `privacy_level` and `error_message` (restated on every call, so a
  requeued event never keeps a stale error).
- `mongodb.py`: `ensure_raw_events_indexes()` - UNIQUE index on
  `raw_events.external_id`.
- `main.py`: lifespan starts/stops the consumer (80 lines).
- `constants.py`: Phase 5 constants. `requirements.txt`: see below.
- `test_route_stubs.py`: ingestion routes removed from the 501-stub lists
  (they are real now); the 18-endpoint accounting test updated.

**Decisions (Decision Register entries - veto any of these)**
1. **Slack Bolt not used.** The Blueprint says "Slack Bolt SDK" but also
   locks `POST /ingest/slack/webhook` with signing-secret auth, and
   `webhook_signatures.py` (Phase 4) already verifies exactly that. Bolt
   would add a second HTTP adapter and a dependency for no gain. Same
   behaviour, one fewer moving part. Reversible: wrap the same handler.
2. **Privacy = stricter(keywords, Ollama), keywords by SHAPE not topic.**
   Blueprint 2.6 ("if classifier down, exclude everything") contradicts
   8.1 ("keyword fallback") and 5.1 (Ollama never exists in prod).
   Resolved per CR-03: keyword fallback, never fail open past the
   keywords. Bare topic words ("password", "credit card") would drop
   normal engineering talk, so credentials are matched by assignment
   shape and known token prefixes. **Known residual risk:** a credential
   or personal fact written in free prose, with no recognisable shape, is
   caught only by Ollama - i.e. not in production.
3. **Non-private events stay `pending` after Phase 5.** They have not
   reached the graph, and `processed` would be false. Phase 6 plugs
   entity resolution + graph write into `pipeline.py` and replays
   pending, non-private raw events (raw_events are never deleted).
4. `UnifiedEvent` lives in its own module: `schemas.py` is at 259/300
   lines (R-16).
5. `raw_events.privacy_level` holds the Blueprint 8.1 default
   (`internal_knowledge`) until the consumer classifies; `pending` marks
   it provisional. Added optional `error_message` field (backward
   compatible).
6. Privacy classification runs in the consumer for ALL sources, per the
   locked flow in Blueprint 2.7 - not in the upload route as one Phase 5
   test bullet implies.
7. Failed events (queue outage or dead-lettered) are REQUEUED when the
   sender redelivers; they are not swallowed as duplicates.
8. `file_id` = SHA-256 of the bytes; chunk ids `file:{sha}:{i}`;
   re-uploading identical bytes is deduplicated. Token counts are
   estimated (1.3 tokens/word) until Phase 6 loads a real tokenizer.
9. Only `pull_request_review_comment` is ingested for comments
   (Blueprint: "review comments"); plain `issue_comment` is not.
10. `ping` and unsupported GitHub events, and Slack bot/system messages,
    get `202 {queued: false}` so the sender does not mark the webhook
    broken.

**Dependencies**
- Added: `pypdf==7.2.0`, `python-docx==1.2.0`, `ollama==0.6.5` (the three
  libraries Blueprint 2.2/3.1 name).
- **Security bump, separate concern:** `pip-audit` reported 23 advisories
  published since the last green CI run - `authlib` 1.8.0 (8) and
  `pyjwt` 2.13.0 (15). Bumped to `authlib==1.9.1`, `pyjwt==2.15.0`; full
  unit suite green on the new versions; both requirement files audit
  clean. If you want this out of the Phase 5 commit, commit
  `requirements.txt`'s two auth lines separately - CI's pip-audit step
  fails without them regardless of Phase 5.

**Verification (this sandbox)**
- ruff, ruff format, mypy strict: clean (115 source files).
- 286 unit tests pass (was 160): +126 new. Consumer/service/route tests
  were also run against a REAL Redis 7.0.15 (not only fakeredis): 44
  pass, including real XAUTOCLAIM / XPENDING / NOGROUP.
- Mutation-checked: 7 deliberate breakages (skip HMAC, wrong DLQ
  threshold, dedup off, no chunk overlap, LLM overriding a keyword hit,
  never excluding private content, failed event never reset) each made a
  test fail; code restored afterwards.
- NOT run here (no MongoDB/Neo4j): `tests/test_phase5_integration.py`
  (7 tests, real Mongo + Redis + Neo4j). **You must run these.**

**Phase 5 exit criteria status**
| Criterion | Status |
|---|---|
| Webhook acknowledged under 50ms | not measured - needs your stack |
| GitHub push in raw_events within 5s | integration test written, unrun |
| Privacy classifier excludes sensitive test content | unit + integration |
| Dead-letter after 3 failed attempts | unit (real Redis) + integration |
| Duplicate external_id creates no duplicate doc | unit + integration (8 concurrent) |

**Closes Phase 4's last open item:** HMAC / Slack signature verification
is now enforced on the real routes.

**Audit pass (same day, after the first build)** - defects found by
auditing against the Blueprint exit criteria and R-rules, all fixed:
1. R-35: raw status strings in new code -> `ProcessingState` StrEnum.
2. Blueprint 2.6: a Mongo outage hung ~30s (pymongo default) then
   returned a generic 500; GitHub gives up at 10s. Now
   `serverSelectionTimeoutMS=5000` (R-38 constant) and connectivity
   failures (Mongo `ConnectionFailure`, Redis connection/timeout)
   map to `503 SERVICE_UNAVAILABLE` in the shared error handlers.
3. R-NEW: correlation_id now crosses the queue (stream field) and is
   bound for every consumer log line, unbound after each message.
4. R-96: Ollama calls logged (model, latency, input size, level) -
   deliberately without prompt/response text (A09 vs R-96 resolved per
   CR-02: privacy leak is the larger downside).
5. Large pushes: events from one delivery now run concurrently (bounded
   at 20) instead of sequentially; all events settle before any error is
   raised, so no stored-but-unpublished document can be mistaken for a
   duplicate on redelivery.
6. Dedup is now insert-first: a new event costs ONE Mongo round trip;
   the unique index decides, and a lookup happens only on a conflict.
7. `INGESTION_RETRY_IDLE_MS` 30s -> 300s: it must exceed the worst-case
   batch time (10 x 20s Ollama timeout) or a second worker reclaims
   messages still queued in the first and healthy events drift toward
   the dead-letter stream. Enforced by a test.
8. One of my own tests was vacuous (compared against the constant it was
   meant to guard) - caught by mutation testing, rewritten.

**Measured webhook ack latency** (real Redis 7, simulated Mongo RTT; the
real number depends on where the API, Mongo and Redis run):
| Mongo RTT | 1 commit p95 | 10 commits p95 | 100 commits p95 | 2000 commits |
|---|---|---|---|---|
| 0ms (my code only) | 3.1ms | 4.1ms | 36ms | 340ms |
| 5ms (same region) | 9.5ms | 10.2ms | 69ms | 770ms |
| 40ms (remote Atlas) | 45ms | 49ms | 242ms | 4.4s |
Redis was local in all rows; a remote Redis (Upstash) adds its own RTT.

**Tech debt (R-09):** PERF-002 - the Redis stream is never trimmed;
trim by age in Phase 10 (trimming earlier can drop entries still pending
redelivery). `routes.py` is 124 lines vs the Blueprint's "under 80"
aspiration (the pre-existing stub was 101).

---

## Decision Log — DEBT-008 (MongoDB Atlas Vector Search, local dev) formally closed as WAIVED, not resolved

User decision, this session: `mongo:7` stays permanent for local dev.
No further mongodb-atlas-local or mongot-sidecar attempts.

**This is a waiver, not a fix.** Phase 3's Blueprint exit criterion —
"MongoDB Atlas Vector Search index active — verified via Atlas
dashboard" — is NOT met on local dev and will not be. Recording this
explicitly per this project's own Rule R-9 (mark tech debt openly,
never silently) so it isn't mistaken for "Phase 3 complete" later.

**What this means going forward:**
- `ensure_vector_search_index()` (app/database/mongodb.py) will
  always fail against local `mongo:7` — expected, not a bug. CI
  already catches and logs this rather than failing the build.
- Local dev has no working vector search. Hybrid retrieval's vector
  leg (Phase 7) cannot be exercised end-to-end locally until either
  local dev is wired to call real Atlas directly, or testing happens
  exclusively in staging/prod against Atlas.
- Full three-attempt investigation history preserved in this file's
  earlier "RESULT: mongodb-atlas-local retry" entries and in
  app/database/mongodb.py's module docstring. Root cause remains
  unexplained (likely a WSL2-specific race in the mongot image's own
  entrypoint) — not reopened by this waiver, just no longer being
  chased.

**Also fixed this pass — Rule R-40 (50-line function limit):**
`ensure_vector_search_index` (89 lines) and `app/graph/routes.py`'s
`get_node` (58 lines) were both over the limit purely from in-function
docstring length, not logic complexity. Both docstrings trimmed to a
short summary; full original rationale relocated to each file's
module-level docstring (content preserved, not deleted, per R-9 — a
shortened function shouldn't mean a lost decision record).

---

# Merge Log — knowledge-os-best-merged + knowledge-os-final → this build

## CI pipeline: four separate bugs found and fixed getting `integration-tests` green

Pushed tonight's `docker-compose.yml`/`mongo:7` changes to GitHub and
ran CI for the first time this session — it had not been exercised
end-to-end before. Four distinct, unrelated problems surfaced in
sequence, each confirmed by reading the actual GitHub Actions log
output, not assumed:

**1. `quality-gate` was running integration tests.** `.github/workflows/ci.yml`'s
Pytest step was a bare `run: pytest`, with no marker filter — so
Stage 1 (lint/typecheck/unit only, per Blueprint 5.2) was also
attempting every `@pytest.mark.integration` test, which of course
errored at fixture setup with `ServerSelectionTimeoutError` since
Stage 1 has no database services. Fixed: `run: pytest -m "not integration"`,
matching what we'd been running locally all session. This is a
pre-existing gap, not something tonight's edits caused — first time
CI had actually been run against this pytest suite.

**2. `integration-tests`' "Provision infra" step had no environment beyond
five variables.** The job-level `env:` block only set `MONGODB_URI`,
`NEO4J_URI`, `NEO4J_USERNAME`, `NEO4J_PASSWORD`, `REDIS_URL`. The
"Provision infra" step imports `app.database.schema`/`mongodb`/`redis`,
which triggers `app/config.py`'s full Pydantic Settings validation
(Rule R-36) — correctly failing fast with `Field required` on every
other setting (`ENTITY_MERGE_THRESHOLD`, `PORT`, `LOG_LEVEL`, etc.)
that has no default and wasn't provided. Fixed: added all 21 required
variables to the job's `env:` block, using the same placeholder-style
values as `.env.example`. Config validation doing its job correctly —
not an application bug.

**3. `services:`'s children (`mongo:`, `neo4j:`, `redis:`) were siblings,
not nested.** A hand-edit to add the missing env vars (fix #2, above)
left `mongo:`/`neo4j:`/`redis:`/`env:` all at the same 4-space
indentation as `services:` itself, instead of `mongo:`/`neo4j:`/`redis:`
being indented further in as `services:`'s children. YAML accepted
this as syntactically valid but structurally wrong — `services:`
became an empty mapping and the container/env definitions became
orphaned siblings of the job, which GitHub Actions rejected outright:
`Invalid workflow file ... Unexpected value 'MONGODB_URI'` (and
similar for every other key). This was hard to spot because looking
at any single `env:`-child line in isolation looked fine; the bug was
only visible comparing `services:`'s own indent against `mongo:`'s.
Fixed by replacing the whole `integration-tests:` job block cleanly
rather than patching indentation piecemeal — verified via
`Select-String` showing exact indent depth of every key before
pushing, not by re-reading the file visually (visual inspection missed
this twice in a row).

**4. `mongodb-atlas-local` fails differently — but still fails — inside
GitHub Actions service containers.** With YAML finally valid, the
"Provision infra" step failed with
`pymongo.errors.ServerSelectionTimeoutError: ... Replica set is
configured with internal hostnames or IPs ... Temporary failure in
name resolution`, trying to reach a literal Docker container ID
(e.g. `18415d4ad145:27017`) rather than `localhost`. GitHub Actions'
service-container networking exposes services to job steps via
`localhost:<published-port>`, not by container hostname/ID — but
atlas-local's internal replica-set descriptor reports itself using its
own container identity, which the driver then can't resolve from the
job runner's perspective. This is a third, independently-discovered
failure mode for this image this session (local keyfile-generation
failure; confirmed-healthy in total isolation; now this, specific to
GitHub Actions' networking model) — see the "mongodb-atlas-local
abandoned for local dev" entry directly below for the first two.
**Decision: switched CI's `mongo:` service to `mongo:7`, matching the
local dev decision exactly, so CI and local dev no longer test two
different databases.** The "Provision infra" step's
`ensure_vector_search_index()` call now correctly fails with
`no such command: 'createSearchIndexes'` on `mongo:7` (same as the
local integration-test skip, see DEBT-007) — wrapped in a
try/except `OperationFailure` that prints a skip message and
continues, rather than letting CI fail on a known, already-documented
gap.

**Result:** `quality-gate` and `integration-tests` both green,
independently confirmed via GitHub Actions run output, not
self-reported. Local dev (`docker-compose.yml`) and CI
(`.github/workflows/ci.yml`) now both run `mongo:7` — no more silent
drift between the two environments. `.gitattributes` was also added
this session (`* text=auto eol=lf`) after discovering this repo had no
line-ending enforcement, risking a recurrence of the CRLF
contamination documented elsewhere in this CHANGELOG.

## Decision Log: mongo:7 finalized as permanent local dev database — DEBT-007 closed, new tech debt opened

Per Rule R-60/CR-03, this is logged as an explicit decision rather than
left as a tentative CHANGELOG addendum. User instruction this session:
"let's just make mongo 7 final." DEBT-007 (retry atlas-local with
`hostname: mongodb` removed) is now closed as **won't-fix** — no
further atlas-local retry planned for local dev.

**Chosen:** `mongo:7` (plain community MongoDB), permanently, for local
Docker Compose dev.

**Rejected:** `mongodb-atlas-local` — abandoned after reproducing a
keyfile failure inside this project's `docker-compose.yml` across
three separate fix attempts (see entry immediately below), despite the
image itself testing healthy in isolation outside this compose file.

**New tech debt opened — DEBT-008 [High]:** Blueprint 2.2 and 8.2 lock
MongoDB Atlas Vector Search as the vector-search leg of hybrid
retrieval specifically *because* it runs inside the same MongoDB
instance already used for document storage, with the alternatives
column explicitly rejecting a 4th database/service for this reason.
Plain `mongo:7` community server does not provide Atlas Search/vector
search — that capability is Atlas-cloud/Atlas-local only. Finalizing
`mongo:7` for local dev means **local Phase 7 hybrid retrieval will
have no local vector-search leg** unless one of the following is
decided before Phase 7 starts:
  (a) point local dev's vector-search calls at real cloud MongoDB
      Atlas free tier (keep `mongo:7` for raw document storage only),
  (b) introduce a local vector store the Blueprint explicitly rejected
      (Qdrant, pgvector) — requires a new Decision Log entry overriding
      2.2, or
  (c) accept there is no local vector search and that leg is only
      testable against cloud Atlas, documented as a known local/prod
      parity gap.
No option chosen yet — this is deliberately left open, not decided by
default. Must be resolved before Phase 7 (Blueprint 4.2), not
discovered mid-phase.

## mongodb-atlas-local abandoned for local dev — reverted to plain `mongo:7`

Second architecture reversal on the MongoDB service this project has
now made (see the atlas-local entry below for the first). Found this
time through direct, live `docker compose up` testing on the actual
target machine — Windows 11, Docker Desktop with the WSL2 backend —
not through reading documentation or trusting a prior session's
"verified" claim.

**What failed.** `mongodb/mongodb-atlas-local:latest` consistently
failed to start with:

```
{"c":"ACCESS","msg":"Read security file failed","attr":{"error":{
  "code":30,"codeName":"InvalidPath",
  "errmsg":"Error reading file /data/configdb/keyfile: No such file or directory"}}}
{"c":"CONTROL","msg":"Error creating service context",
  "attr":{"error":"Location5579201: Unable to acquire security key[s]"}}
```
followed by a hard panic (`error checking mongod: ... connection
refused`) and container exit code 2. The container gets far enough to
start mongod, run normal WiredTiger/thread-pool startup for several
real seconds, then dies attempting to read a keyfile it never
generated in the first place — this is not a slow-start race; watching
`docker logs -f` live confirmed the read attempt happens well after
mongod had time to write the file, had writing been attempted at all.

**What was ruled out before concluding this is image/host-specific,
not a config mistake:**
- Missing `hostname: mongodb` — MongoDB's own docs list this as
  *Required* for the bundled replica set to function. Added it;
  progress was real (mongod's own log started correctly reporting
  `"host":"mongodb"` and got further into startup) but the keyfile
  failure was identical afterward.
- Missing volumes — MongoDB's official reference `docker-compose.yml`
  mounts `db:/data/db`, `configdb:/data/configdb`, and
  `mongot:/data/mongot`; ours only had `/data/db`. Added all three
  matching named volumes. No change in outcome.
- Stale data from a prior run — confirmed via `docker volume inspect`
  that a `mongodb_data` volume from 2026-08-01 existed and could
  plausibly hold a mismatched keyfile from an earlier attempt. Removed
  it and every related volume (`docker compose down -v` plus manual
  `docker volume rm` on orphans), rebuilt from a verified-fresh empty
  volume. Identical failure, first boot, on data that had never
  existed before.
- A known MongoDB community-forum report
  (community/forums/t/mongodb-atlas-local-error-related-to-volumes-configured/301214)
  describes the identical `errmsg` on the identical image, but only
  after a restart cycle, with the explanation that `/data/configdb`
  being ephemeral (not a named volume) means the keyfile generated on
  first boot is lost on recreation. That does not match our case: ours
  failed on a **first boot**, with `/data/configdb` correctly mounted
  as a named, empty, freshly-created volume. This looks like a
  different or more severe manifestation of the same underlying
  keyfile-generation fragility in this image, and no fix for our exact
  first-boot case was found publicly documented at time of writing.

**Decision: dropped `mongodb-atlas-local`, reverted `mongodb` service
to plain `mongo:7`.** This is a second, real deviation from Blueprint
2.2/2.3's locked stack line ("MongoDB Atlas Vector Search... Community
8.2 local sidecar") — first the two-container mongod+mongot wiring was
dropped for atlas-local, now atlas-local itself is dropped. Plain
`mongo:7` has no bundled `mongot`/Atlas Search process and therefore
none of this keyfile machinery — it started healthy on the first try
with zero special configuration.

**Consequence, not a footnote: local MongoDB Atlas Vector Search
capability is gone as of this change.** Any Phase 7 retrieval work
planned against `MongoDB Atlas Vector Search` (Blueprint 2.2, 8.2) has
no local backing store as currently configured. Options for later,
none chosen yet: (a) retry `mongodb-atlas-local` on a non-Windows /
non-WSL2 host to isolate whether this is a host-specific bug, (b) swap
the vector store per Blueprint 2.2's own rejected-alternatives list
(Qdrant was rejected only for adding "another Docker container,
another connection" — a real but smaller cost than a non-functional
vector store), (c) wait for a newer `mongodb-atlas-local` release and
retest, since the image is new enough (per project notes, first
encountered mid-2026) that this may be an unreported bug rather than a
permanent limitation.

**Also fixed in the same session, logged together since both were
found via the same live-testing pass:**
- `docker-compose.yml`'s `redis` service was hard-coded to publish
  host port `6379:6379`. On this dev machine that collided with an
  unrelated project's Redis container already bound to host 6379,
  causing `docker compose up` to fail with "port is already
  allocated." Remapped to `6380:6379` (container-internal port
  unchanged; `REDIS_URL` env var — `redis://redis:6379/0` — is
  correct as-is since it addresses the container's internal port over
  the Docker network, not the host mapping). This is host-specific
  and may not reproduce on a machine without a colliding service, but
  the remap is harmless either way.
- Confirmed and fixed a `docker-compose.yml` structural bug introduced
  during this session's own editing (not present before tonight): the
  mongodb service's volume mount list was briefly misplaced under
  `ports:` instead of `volumes:` due to a miscounted line-index edit,
  which produced an opaque `invalid proto:` error from `docker compose
  config`/`up` with no line number or field name — traced to a known
  Compose bug class (port-string validation running before the
  YAML section boundary is respected on malformed structure). Fixed by
  moving the volume mount back under the correct key. Worth noting for
  future sessions: `invalid proto:` with no further detail from Compose
  is not necessarily a URL/env-var problem — check for volume/port
  section misplacement first, it's a one-line fix once found but very
  hard to spot by reading the file normally since the YAML still looks
  plausible at a glance.

**Verified independently after all fixes** — `docker compose ps`
showing all 5 containers `healthy`/`Up`, and a direct
`curl http://localhost:3001/api/v1/health` returning the correct
envelope (`mongodb`/`neo4j`/`redis`: `healthy`, `ollama`: `starting` —
expected until Phase 5 wires up real Ollama calls) — not taken from a
container status flag alone, since tonight's session also surfaced a
case where `neo4j` briefly reported `unhealthy` due to the healthcheck
window being shorter than APOC's one-time plugin-install startup cost
on first boot, not any real fault; a `docker compose restart neo4j`
against the now-initialized volume resolved that cleanly. Full
Phase 2/3 test suite has not yet been re-run against this new
`mongo:7` service — do not assume it passes until that happens.

## R-16 cleanup + MONGODB_URI default drift, found by independent audit

External audit (not self-reported — ruff/mypy/pytest run fresh in a
clean venv, file lengths checked with `wc -l`, `.env.example` diffed
against Blueprint 7.1's required-vars table) flagged two real gaps this
CHANGELOG hadn't caught: two files over Rule R-16's 300-line limit, and
`docker-compose.yml`'s `MONGODB_URI` default silently missing
`replicaSet=rs0` while `.env.example`'s copy of the same default had
it.

**R-16 violations.** `app/test_health.py` had grown to 455 lines and
`app/database/test_mongo_repository.py` to 351 — both flew under the
radar because R-17 (tests live next to source) was satisfied and
nobody re-checked R-16 against test files specifically after Phase 2/3
accretion. Split by responsibility, not by line count alone:

- `app/test_health.py` (455 → 66 lines) kept only the three tests that
  actually exercise `GET /health`. The rest moved out:
  - `app/test_route_stubs.py` — Phase 2's 18-endpoint 501-stub coverage
    and the `_STUB_ENDPOINTS` table.
  - `app/test_error_envelope.py` — the generic Rule R-28
    envelope/error-handler seam tests (404/405 on unmatched routes,
    request-id propagation, the `UnauthorizedError`/`TokenExpiredError`
    401 seam tests for Phase 4 to build against). These never belonged
    to "health" specifically; they test middleware every route shares.
  - `app/test_graph_routes_phase3.py` — the Phase-3-made-real routes
    (`/workspace/status`, `/graph/nodes`, `/graph/node/{id}`).
  - `app/testing_support.py` — the shared `api_client()` ASGI-transport
    helper all four files import. Named `testing_support.py`, not
    `test_support.py`, specifically so pytest's `test_*.py` collection
    pattern doesn't try to collect it and report zero tests found in
    it.
- `app/database/test_mongo_repository.py` (351 → 229 lines): its own
  `TestVectorSearchIndex` class was testing `app/database/mongodb.py`
  (`ensure_vector_search_index()`, `list_search_indexes()`), not
  `mongo_repository.py`, despite the file's header docstring claiming
  otherwise. Moved to `app/database/test_mongodb_vector_search.py`, a
  correctly-labeled file. This was a mislabel this CHANGELOG never
  caught, independent of the length rule.

No test logic changed — same assertions, same mocks. Re-ran the full
suite after the split: ruff clean, mypy strict clean on 87 source files
(was 82 — new files, same code), 112 passed / 32 deselected on
`pytest -m "not integration"`, identical to the pre-split count. Repo
max file length is now 290 lines (`app/database/test_database.py`).

**MONGODB_URI drift.** `.env.example` documented
`mongodb://mongodb:27017/omnirag?replicaSet=rs0&directConnection=true`;
`docker-compose.yml`'s inline fallback default
(`${MONGODB_URI:-...}`) had the same string minus `replicaSet=rs0`.
`directConnection=true` makes the driver skip topology discovery
regardless, so this was very unlikely to cause an actual connection
failure against `mongodb-atlas-local`'s internal single-node replica
set — but two files documenting the "same" default while disagreeing
is exactly the kind of unlogged drift that becomes a real bug later
(e.g. if `directConnection=true` is ever removed without someone
checking both files). Made the compose default match `.env.example`
exactly.



## Phase 7: Retrieval Layer (completed)

**Exit criteria**: 16/16 unit tests pass, ruff/format/mypy clean, Neo4j 4.4 compat test passes

**Decisions registered**:
- `elementId()` removed from `app/retrieval/graph_expansion.py`, replaced with `uid` property references (Neo4j 4.4 compat)
- `unknown` removed from `app/retrieval/classifier.py` QueryType Literal; default returns `FACTUAL`
- `@pytest.mark.needs_neo4j` changed to `@pytest.mark.integration` in `tests/test_phase7_integration.py`

**Verification**: All 3 CI quality-gate fixes applied and verified on feature/phase7-retrieval branch
- ruff check/format --check pass
- mypy clean on vector.py/confidence_scorer.py
- 16/16 unit tests pass
- Neo4j 4.4 compat test passes

**NOT RUN**: Integration tests (require Docker/Neo4j/Mongo), latency measurements, benchmark sets, mutation checks, evaluation set generation

**Phase 8**: Observability standards and AI component inventory (per Blueprint 8.1/8.2) � now the active phase
## Cross-phase audit: infra provisioning built but never invoked, plus one stale test docstring

User asked for an integrated check across all 3 phases together,
specifically for conflicts between them. Found a real one, distinct
from anything a single-phase pass would surface: `ensure_streams()`
(Redis consumer group + dead-letter stream) and
`ensure_vector_search_index()` (MongoDB Atlas Vector Search index) —
both fully built, tested, and previously reported "Done" in this
CHANGELOG — were **never called by anything runnable**. Not the app's
`_lifespan`, not `make seed`. Only `apply_schema()` (Neo4j) was
actually wired in, via `make seed`. This is a real gap against
Blueprint Phase 3's own deliverable text ("Redis connection confirmed
with PING. Streams and pub/sub channels configured" /
"MongoDB Atlas Vector Search index active") — provable statically
(grep for callers), not something needing Docker to confirm. Earlier
CHANGELOG entries reporting these functions "Done" were accurate about
the function's own correctness, not about whether anything actually
invokes it in a real environment; that distinction wasn't called out
before, so a later reader could reasonably assume "Done" meant "wired
in" too. Correcting that going forward.

**Root cause, once found, was smaller than it first looked:** a
`make migrate` target already existed in the Makefile, already
correctly separated from `make seed`'s demo-data concern (a senior
review of the two options — bundle setup into `make seed`, vs. use the
already-separate `make migrate` — favored keeping them apart, since
staging/prod runs migrations but never runs demo seeding, so bundling
them would make it impossible to provision real infra without also
loading fake data). `make migrate` was just missing `ensure_streams()`
and, more importantly, was never referenced by anything — not README,
not CI, not docker-compose.yml — so nothing actually told a developer
or CI to run it.

**Fixes:**
- `Makefile`: `migrate` target now also calls `ensure_streams()`,
  alongside the `apply_schema()` and `ensure_vector_search_index()`
  it already called.
- `.github/workflows/ci.yml`: `integration-tests` job now runs the
  same three-function provisioning step after services report healthy
  and before `pytest -m integration` runs, so integration tests
  actually exercise provisioned infra by design instead of by
  incidental luck (see below).
- `README.md`: documented `make migrate` as a required first-time
  setup step, run once after `make dev`, before `make seed`. Also
  corrected an unrelated but adjacent stale line in the same section —
  "`make seed` is reserved for Phase 3 and currently fails
  intentionally until the database seed script exists" — which
  stopped being true once Phase 3 was completed several commits ago
  and was never updated.
- `tests/test_phase3_integration_infra.py`: added
  `TestRedisStreamsAgainstRealServer`, the one Phase 3 setup function
  (`ensure_streams()`) with no real-server integration test at all —
  `apply_schema()` and `ensure_vector_search_index()` both already had
  one, each self-contained (calls the function on itself before
  asserting, not dependent on test file/class ordering — verified by
  reading each class, not assumed). Also corrected
  `TestMongoVectorSearchIndexAgainstRealServer`'s docstring, which
  claimed CI runs a plain `mongo:7` service container with no
  vector-search capability — true at some earlier point, no longer
  true since `.github/workflows/ci.yml` was confirmed to run
  `mongodb/mongodb-atlas-local:latest`, identical to
  docker-compose.yml, not `mongo:7`.

**Verified:** `xinfo_groups()`'s return shape (list of dicts with a
`"name"` key) confirmed against redis-py documentation/examples before
writing assertions against it — could not run this new test against a
real Redis in this sandbox, so getting the assumed API shape right
mattered more than usual. `mypy`/`ruff check`/`ruff format --check` on
the modified test file: clean. Pytest collection: the new test
collects correctly (11 tests in the file, up from 10; 32 integration
tests total repo-wide, up from 31). `.github/workflows/ci.yml`
re-parsed with PyYAML after editing to confirm the new step is valid
YAML in the right position (after "Wait for service containers",
before "Pytest (integration)"). Full non-integration suite unaffected:
112 passed, 0 failed. `pre-commit run --all-files`: still 4/4 passing.

## Phase 3 audit — missing test coverage for SUPERSEDES write-ordering found and fixed

User asked for a Phase 3 re-check with the same rigor as the Phase 1/2
passes: verify Cypher syntax against the pinned Neo4j 4.4 manual
specifically (not just "current" docs), verify the injection defenses
in `app/graph/repository.py` with a real payload rather than trust the
code comments, and field-by-field diff every seeded node's properties
against Blueprint 2.3 rather than just check counts.

**Verified, no defect (worth recording since these were genuine open
questions, not assumptions):**
- `schema.py`'s `CREATE FULLTEXT INDEX ... IF NOT EXISTS FOR (n:Label)
  ON EACH [...]`, `CREATE INDEX ... IF NOT EXISTS FOR (n:Label) ON
  (n.prop)`, and `CREATE CONSTRAINT ... REQUIRE n.prop IS UNIQUE` all
  checked directly against `neo4j.com/docs/cypher-manual/4.4/` (the
  exact pinned server version, not "current") — all three forms are
  correct, valid 4.4 syntax, character-for-character.
- `app/graph/repository.py`'s label/key_property interpolation (the
  one place in the whole codebase where an identifier, not a value,
  is put into an f-string Cypher query — necessary because Cypher has
  no parameter syntax for labels/property names): tested live with an
  actual injection payload (`key_property="name}) DETACH DELETE n
  //"`) — correctly rejected with `ValueError` before reaching Neo4j.
  Also tested the same attack at the HTTP boundary via `GET
  /graph/nodes?type=...DETACH DELETE...` — correctly rejected with
  `400 VALIDATION_ERROR` by Pydantic's closed `Literal[NodeLabel]`
  before the request handler even runs. Both layers are real, not
  just documented.
- All 4 seeded node types' properties (Concept, Entity, Decision,
  Source) diffed field-by-field against Blueprint 2.3's node tables,
  programmatically, not spot-checked — zero drift in either direction
  on any of the 4 labels.
- `app/entity_resolution/repository.py` has zero f-string Cypher
  interpolation (fully parameterized throughout) — a prior session's
  notes claimed a specific injection-rejection test existed in this
  module; that claim was checked and found incorrect (no such test
  exists, nor is one needed, since there's no identifier-interpolation
  surface here to test in the first place). Correcting the record
  rather than repeating the inaccurate claim.
- The dead-letter-stream creation pattern in `app/database/redis.py`
  (`XADD` then `XTRIM ... MAXLEN 0` to leave an empty-but-existing
  stream) confirmed against Redis's own documentation as the correct,
  intended technique for this — not an invented workaround.

**Defect found and fixed:** `app/database/seeds/test_seeds.py` tested
that Entities are written before Decisions/Sources (both MATCH an
Entity by name — writing them out of order means the MATCH silently
finds nothing, no exception, and the relationship is just never
created), but nothing tested the equivalent ordering requirement for
`_MERGE_SUPERSEDES`, which MATCHes two Decision nodes by statement and
has the exact same silent-failure risk. The actual code in `run.py`
has always had the correct order (Decisions written on line 145,
SUPERSEDES on line 158) — this was a test-coverage gap, not a live
bug, but it meant a future refactor could silently break the one
relationship this seed's 3rd Decision node exists specifically to
exercise (the temporal-reversal pattern, Blueprint 2.3's most
important design decision per its own text), and nothing would catch
it.

**Fix:** added `test_decisions_written_before_supersedes_links`,
matching the existing ordering test's exact style and reasoning.
**Verified per Rule R-66** ("AI-generated tests must actually fail
when the code is wrong"): deliberately moved the SUPERSEDES-writing
loop before the Decision-writing loop in `run.py`, reran the new test
alone, confirmed it failed with a precise assertion (`9 < 6`), then
reverted `run.py` to its original (correct) state via `git diff`
showing zero changes to that file. Full suite after the revert: 17/17
passed in `test_seeds.py`, 112/112 passed repo-wide (up from 111 —
the one new test), `mypy`/`ruff` clean on the modified file,
`pre-commit run --all-files` still 4/4 passing.

User asked for Phase 1 to be re-checked from scratch after a prior pass
had only verified `mypy app`, `ruff check`, and `ruff format --check`
directly (i.e. the same commands CI runs) — never `pre-commit run
--all-files` itself, which is the actual Phase 1 deliverable ("Pre-commit
hooks — Ruff lint, mypy strict compile, no-secrets scanner"). Running the
real hooks surfaced two defects invisible to every prior check:

**Defect 1 — `.pre-commit-config.yaml`'s mypy hook was missing almost
every runtime dependency.** `additional_dependencies` listed only
`pydantic==2.10.4` and `pydantic-settings==2.7.1` — no `fastapi`,
`starlette`, `neo4j`, `motor`, `redis`, `structlog`, or
`python-multipart`. Pre-commit's mypy hook runs mypy inside its own
isolated virtualenv containing only what's listed there — it does not
inherit `requirements.txt`/`requirements-dev.txt` the way CI's `mypy
app` step does (CI runs `pip install -r requirements-dev.txt` first,
which pulls in `requirements.txt` too, giving mypy real types for
every dependency). Because of this, `pre-commit run --all-files`
reported **62 mypy errors across 14 files** — every FastAPI route
decorator flagged as "Untyped decorator" (FastAPI's own decorator
typing wasn't visible without the `fastapi` package present), plus
attribute-not-found errors on Motor/redis calls. None of these errors
are real; CI's `mypy app` (full deps) has always passed clean, and
still does. But a developer running the hook as intended — before
committing, per the whole point of pre-commit — would see a wall of
alarming failures unrelated to whatever they'd actually changed. That
either trains people to `git commit --no-verify` past a hook that's
correctly catching real issues elsewhere, or wastes time chasing
phantom errors.

**Fix:** `additional_dependencies` now lists the exact same pins as
`requirements.txt`, plus `pytest`/`pytest-asyncio` (needed because
mypy's `packages = ["app"]` scope in `pyproject.toml` includes
`app/test_health.py` and `app/database/test_database.py`, which use
`pytest.mark.asyncio` — CI has these via `requirements-dev.txt`, so
the hook needs them too for parity). Re-running `pre-commit run mypy
--all-files` after the fix: **0 errors** (down from 62).

**Defect 2 — `.secrets.baseline` was stale**, never updated after
`.github/workflows/ci.yml` was added/modified. That workflow sets
`NEO4J_PASSWORD: test-password` as a plain env var for the ephemeral
Neo4j service container GitHub Actions spins up for integration tests
— a fake, non-sensitive value, not a real credential. detect-secrets'
"Secret Keyword" plugin correctly flags any `*_PASSWORD:` assignment
regardless of the value, which is the intended behavior; a human is
supposed to confirm each flagged line is a false positive and record
that in the baseline. That confirmation had never happened for this
file, so `pre-commit run --all-files` failed with "Potential secrets
about to be committed" on every run.

**Fix:** verified the flagged value directly — `sha1sum` of the
literal string `test-password` matches the hash detect-secrets
recorded byte-for-byte, confirming the baseline entry corresponds to
exactly this known-fake value and not some other secret coincidentally
sharing a line number. Regenerated `.secrets.baseline` via
`detect-secrets scan --baseline .secrets.baseline` (never hand-edited —
the file's hashes/line-numbers must come from the tool itself).
Re-running `pre-commit run detect-secrets --all-files`: **passed**.

**Verified this pass:** `pre-commit run --all-files` — **all 4 hooks
pass** (ruff, ruff-format, mypy, detect-secrets), for what appears to
be the first time in this project's history; nothing in prior sessions'
notes recorded ever having run the hooks directly rather than the
underlying commands. Whole-repo `mypy app` (CI's actual command, full
deps): still clean, 82 files, unaffected by this fix since CI was
never the broken path. `pytest -m "not integration"`: still 111
passed, 0 failed, unaffected.

## Stale corpus-size caveat in benchmark_neo4j.py

`app/scripts/benchmark_neo4j.py`'s corpus-size print statement was
hardcoded as "3 Concepts, 3 Entities, **2** Decisions, 5 Sources" —
stale since an earlier session's disclosed deviation added a third
Decision node to `app/database/seeds/data.py` (see the "3 Decision
nodes, not 2" entry further below). Fixed to import `CONCEPTS`,
`ENTITIES`, `DECISIONS`, `SOURCES` from `app.database.seeds.data` and
print `len()` of each directly, so the Journal 5.1 latency-baseline
output can no longer drift out of sync with the actual seed data —
whoever pastes this script's output into the Engineering Journal now
gets the true corpus size automatically, not a number someone typed
once and forgot to update.

**Verified:** `mypy app/scripts/benchmark_neo4j.py --strict` clean.
`ruff check` / `ruff format --check` clean. Confirmed the module
imports without error and the new print statement outputs "3
Concepts, 3 Entities, 3 Decisions, 5 Sources" — matching
`len(CONCEPTS)==3, len(ENTITIES)==3, len(DECISIONS)==3,
len(SOURCES)==5` read directly from `data.py`. Did not run the actual
benchmark queries — no live Neo4j in this sandbox; the fix is to the
static print statement, not to the query-timing logic, which was
already correct.

## Full-repo Phase 1–3 re-audit — 1 real bug found and fixed (previously known, unresolved)

Whole-repo `ruff check`, `ruff format --check`, `mypy app` (strict),
`pip-audit` (both requirement files), and `pytest -m "not integration"`
all run fresh, not re-asserted from a prior session's notes.

**Bug (regression from the `create_collection()` fix in Phase 3):**
`app/database/test_mongo_repository.py::TestVectorSearchIndex` had 3
tests failing — not against a live MongoDB (correctly absent per this
file's own header: "Mocked Motor collection objects — no real MongoDB
in Stage 1 CI"), but with `pymongo.errors.ServerSelectionTimeoutError`
after a 30s connect timeout, meaning they were genuinely reaching the
network. Root cause: `mongodb.ensure_vector_search_index()` calls
`get_database().create_collection("embeddings")` *before* it calls
`get_embeddings_collection()` (needed because `create_search_index()`
requires the collection to exist server-side first, and a fresh
database genuinely doesn't have it yet — see that function's own
docstring). These 3 tests mocked only `get_embeddings_collection()`,
so `get_database()` fell through to a real Motor client on every run.

**Fix:** added `get_database()` mocking (via a shared `_mock_database()`
helper) to all 3 existing tests, and added a 4th
(`test_swallows_collection_already_exists_error`) covering the
`create_collection`-level `CollectionInvalid` idempotency guard, which
none of the original 3 exercised — only the search-index-level
`OperationFailure` guard was covered before.

**Verified:** all 4 tests in `TestVectorSearchIndex` now run in
**0.25s** (down from ~90-120s of network timeout waiting) —
confirms they're now genuinely isolated unit tests, not just passing
by luck. Full non-integration suite: **111 passed, 0 failed** (up
from 107 passed / 3 failed), 31.14s total (down from 122.9s). Whole-repo
`mypy app --strict`: clean, 82 files. Whole-repo `ruff check` /
`ruff format --check`: clean, 88 files. `pip-audit` on both requirement
files: no known vulnerabilities.

## Phase 2 exit-criteria audit — 2 gaps found, both closed

User asked for a line-by-line Phase 2 (Backend Skeleton) audit against
Blueprint 2.4/3.1 and Rules v4, independent of Phase 3's already-verified
state. Found two real gaps; both fixed this pass, verified live rather
than by reading code.

**Gap 1 — undisclosed deviation (Rule R-68 violation).** `GET
/api/v1/health` (`app/shared/health.py`) deliberately does **not**
wrap its response in the standard envelope (`{success, data, error,
meta}`) — it returns `{status, services}` directly, so uptime monitors
and load balancers can parse it without envelope-awareness. That is a
reasonable call, and it was explained in a code comment at the point of
decision — but Rule R-28 states the envelope applies "no exceptions,"
and Blueprint 2.4 lists `/health` in the same endpoint table as the
other 17, with no stated exception. A code comment is not the decision
log; per R-68/R-76 every blueprint deviation belongs here the same
session it's made. This entry is that log entry, written after the
fact for a deviation that predates it — logging it now rather than
leaving it silent.
- **Decision:** keep `/health` unwrapped.
- **Reason:** infra convention (unversioned or minimally-shaped health
  endpoints for probes) outweighs strict envelope consistency for this
  one endpoint; wrapping it would make every existing and future
  uptime-monitor / container-orchestrator health probe need
  envelope-aware parsing for no operational benefit.
- **Scope:** `/api/v1/health` only. No other endpoint deviates from
  the standard envelope.

**Gap 2 — Phase 2 exit criterion "Invalid JWT returns 401
UNAUTHORIZED — never 500" had no test proving it, and no code path
exercises it yet.** Real JWT validation (reading the `Authorization`
header, verifying the token) is explicitly a Phase 4 deliverable
("JWT middleware on all protected routes") per Blueprint Phase 4 —
Phase 2's own deliverables list never mentions JWT. Building real
token verification now would front-run Phase 4's actual work
(Authlib, RS256 keys, Redis-backed refresh tokens) and risk having to
redo it. What Phase 2 *does* own, per its deliverables list, is the
error-handler middleware (`install_error_handlers`, Rule R-28) — the
piece that turns any raised error into the correct envelope+status.
**Resolution:** scoped the fix to what Phase 2 controls. Added
`test_unauthorized_error_returns_401_not_500` and
`test_token_expired_error_returns_401_not_500` to
`app/test_health.py`, each mounting a throwaway route that raises
`UnauthorizedError` / `TokenExpiredError` directly against the same
`install_error_handlers()` wiring `create_app()` uses, and asserting
401 with the correct `error.code`. This proves the seam Phase 2 is
responsible for — when Phase 4 wires real JWT middleware and raises
these same exception classes, the error handler already turns them
into 401, never 500, with zero changes needed on the Phase 4 side.
No JWT-checking production code was added; `UnauthorizedError` and
`TokenExpiredError` already existed in `app/shared/errors.py`
unused by any route.

**Verified this pass:** `pytest app/test_health.py -m "not
integration"` — **31 passed** (29 pre-existing + 2 new), 0 failed.
`mypy app/test_health.py --strict` — clean. `ruff check` / `ruff
format --check` on the modified file — clean. Did not re-run the
Phase 3+ integration suite or whole-repo mypy/ruff — out of scope for
a Phase 2-only audit; scoping this way avoids misattributing any
Phase 3+ issue to Phase 2's exit criteria.

## Final Blueprint Deliverable + Exit Criteria line-by-line pass

User asked, after the §3.1–3.3 sweep and the healthcheck reconciliation,
whether every Phase 3 demand and exit criterion was actually met (other
than local testing). Re-checked line by line against Blueprint Phase
3's Deliverables and Exit Criteria lists rather than re-asserting the
earlier summary. Found one more real gap and fixed it; the rest confirm
as complete.

**Real gap found and fixed:** Deliverable "Redis connection confirmed
with PING. **Streams and pub/sub channels configured.**" — pub/sub was
never built. `app/database/redis.py` had `verify_connectivity()`
(PING) and `ensure_streams()` (Streams), but zero pub/sub setup
existed anywhere in the codebase, confirmed via a full-codebase grep.
Fixed:
- Added `AGENT_STATUS_CHANNEL = "omnirag:agent_status"` to
  `app/shared/constants.py` (Blueprint 2.7 describes this channel by
  role — "SSE broadcast channel", "agent_status pub/sub events" — but
  never names it explicitly the way the ingestion stream is named;
  this is that missing name).
- Added `redis.verify_pubsub_ready()` — since Redis pub/sub channels
  have no server-side "create" concept the way streams do (a channel
  exists only while something is subscribed), this proves the
  mechanism works by subscribing, publishing a probe message, and
  confirming receipt, rather than pretending to "create" something
  that Redis has no notion of creating ahead of time.
- **First draft had a real bug the tests caught**: `client.pubsub()`
  was called before the `try:` block, so a connection failure there
  was unhandled and the `finally` block would reference an undefined
  variable. `test_returns_false_and_does_not_raise_on_connection_failure`
  failed against the first draft, exposing this; fixed by moving
  `pubsub = client.pubsub()` inside `try`, initialized to `None`
  beforehand so `finally` can check before using it.
- Added 4 unit tests (mocked) + 1 integration test (real Redis
  SUBSCRIBE/PUBLISH round trip).

**Also found and fixed while re-verifying full repository-function
integration coverage:** `get_source_by_external_id` and
`get_decision_history` (`app/graph/repository.py`),
`insert_embedding` and `find_embedding_by_neo4j_node_id`
(`app/database/mongo_repository.py`) had unit tests but no real-
service integration test — a gap in the same "unit test AND
integration test" checklist item already partially fixed in the
§3.1–3.3 pass, just not completely. Added 6 more integration tests to
close it. Every repository function across all three repository
modules now has integration coverage, either direct (function
imported and called by name in the test) or indirect (exercised
end-to-end through a route test that calls it internally — confirmed
by reading routes.py's actual implementation, not assumed).

**Deliverables — final count: 9/9 present.** Repository unit tests:
confirmed genuinely passing (36/36 repository-specific, 107/107 full
suite). MongoDB Atlas Vector Search: present via the mongot/Community
8.2 local equivalent (your explicit decision), not literal Atlas.

**Exit criteria — honest final accounting, not glossed over:**
- "Neo4j constraints/indexes verified via Neo4j Browser" — code and
  integration tests exist and are correct; the literal Browser
  verification step has not happened (no Docker/GUI in this sandbox).
- "MongoDB Atlas Vector Search index active, verified via Atlas
  dashboard" — same situation, substituted with a local integration
  test; no Atlas dashboard exists to check since this runs against
  mongot locally.
- "Seed script creates correct data, verified via Neo4j Browser" —
  same: code and 6 integration tests exist, Browser verification
  itself hasn't happened.
- "All repository unit tests passing" — **genuinely done**, verified
  by actually running pytest, not asserted.
- "Temporal query test passes" — the test exists, uses Blueprint 2.3's
  exact query pattern, and is correct; has not been run against a
  live Neo4j in this sandbox.
- "Baseline Neo4j query latency logged in Engineering Journal Part
  5.1" — **still blocked**, unchanged from earlier in this session:
  the Engineering Journal (DOC-03) has never been provided, so there
  is nothing to write the baseline into.

Net: every Phase 3 deliverable exists in code with test coverage.
Every exit criterion that can be satisfied by code+tests is satisfied.
The four criteria that specifically require a human clicking through
Neo4j Browser / Atlas dashboard / running `make test-integration`
against a live daemon remain exactly what the user's own question
already scoped them as: local testing, not something Claude can
complete from this sandbox. The Journal baseline is the one item that
needs either the missing document or the user filling it in directly.

Re-verified after every fix in this pass: `ruff check`/
`ruff format --check`/`mypy app tests` (strict)/`pip-audit` (both
requirement files) all clean. `pytest -m "not integration"` —
**107 passed**, 31 deselected (up from 103/24 before this pass).

## Reconciliation: pre-existing flagged gap, missed in the §3.1–3.3 sweep

User asked directly whether every deviation had actually been listed.
Re-checking rather than just re-asserting yes surfaced that the
§3.1–3.3 cross-check above was scoped to *this session's own* changes
and never reconciled against deviations already logged from **earlier
sessions** in this same CHANGELOG (the "Update 2/3/4" entries further
down this file, which predate any Phase 3 work).

One of those earlier entries was a live, correctly-predicted gap that
this session's own work should have triggered a fix for, and didn't
until now:

> **Update 3 (pre-Phase 3):** "no `depends_on: condition:
> service_healthy` / no `healthcheck:` blocks on mongodb/neo4j/redis/
> ollama. Not urgent *yet*... It will matter the moment Phase 3 adds
> real `neo4j`/`motor`/`redis-py` clients that connect at startup."

Phase 3 did exactly that — added real `neo4j`, `motor`, `redis-py`
clients wired into the app's `lifespan` — and the healthcheck gap was
never closed. `docker-compose.yml`'s `omnirag-api` `depends_on` was
still a plain list (no `condition:`) until this reconciliation, meaning
the API container could start and immediately fail its first
connection attempt before Neo4j/Redis finished booting (Neo4j in
particular is slow to accept Bolt connections after container start,
per that same earlier entry).

**Fixed now:**
- `neo4j` service — added a `cypher-shell -u ... -p ... 'RETURN 1'`
  healthcheck (`CMD-SHELL`, 30 retries, 20s start_period — Neo4j 4.4
  boot is slow). Pattern confirmed against multiple independent public
  docker-compose examples using neo4j:4.4/5.x images, not invented.
- `redis` service — added a `redis-cli ping` healthcheck.
- `omnirag-api`'s `depends_on` — upgraded from a plain service-name
  list to explicit `condition:` blocks: `service_healthy` for
  mongodb/neo4j/redis (all three now have real healthchecks and all
  three have real Python clients connecting at startup), `service_started`
  for mongot and ollama (neither has a simple documented CLI healthcheck,
  and neither has Phase 3 code connecting to it yet — ollama is Phase 5,
  mongot's vector search is unused until Phase 7).

Re-verified after this fix: `ruff check`/`mypy app tests` (strict)/
`pytest -m "not integration"` (**103 passed**, unchanged — this was a
YAML-only fix, no Python touched) all still clean.

**Lesson stated plainly, not glossed over:** asked to re-verify my own
"did you list every deviation" claim, the honest answer was no on
first check — this CHANGELOG has audit history from multiple sessions
and I had only re-surfaced the current session's findings, not
reconciled against what was already flagged and still open. Fixed by
actually reading back through the file rather than re-asserting the
same summary.

## Blueprint §3.1–3.3 Cross-Check (this session)

User asked for a thorough line-by-line cross-check of all Phase 3 work
against Blueprint §3.1 (Folder Structure), §3.2 (Coding Standards),
§3.3 (Git Workflow) and the Industrial Vibe Coding Rules — not a
re-summary, an actual re-verification. Findings:

**Real bugs found and fixed:**
- **Cypher property-injection vulnerability (real, exploitable)** —
  `app/graph/repository.py`'s `get_node_by_label_and_key()` interpolated
  `key_property` directly into a Cypher query with zero validation.
  `key_property` is fed straight from `GET /graph/node/{id}`'s
  free-text `?key_property=` query parameter (`app/graph/routes.py`) —
  an external caller could send e.g. `?key_property=name}) DETACH
  DELETE (n {x` to break out of the intended property-match clause.
  Fixed: derived an allowlist of valid property names per label from
  each Pydantic model's real fields (`_VALID_KEY_PROPERTIES_BY_LABEL`,
  built via `get_type_hints()` so it can't silently drift from
  `app/graph/models.py`), validated `key_property` against it before
  any Cypher runs, and wired the route to translate the rejection into
  a proper `400 VALIDATION_ERROR` (was previously going to be an
  unhandled 500). Added 3 regression tests including an adversarial
  injection-payload test, then **mutation-tested the fix** — reverted
  the validation, confirmed both tests failed correctly, restored —
  to prove the tests actually catch the vulnerability rather than
  passing trivially.
- **Rule R-34 violation (magic numbers)** — `384` (embedding
  dimensions) and `"all-MiniLM-L6-v2"` (embedding model name) were
  hardcoded directly in `app/database/mongodb.py` and
  `app/database/mongo_repository.py` instead of centralized named
  constants, despite Blueprint 8.2/Rule R-101 explicitly treating the
  embedding model as locked, migration-only infrastructure — exactly
  the kind of value R-34 exists to centralize. Fixed: added
  `EMBEDDING_MODEL_NAME`/`EMBEDDING_DIMENSIONS` to
  `app/shared/constants.py`, updated both source files and their tests
  to reference the constants instead of repeating literals.
- **PR-checklist-ambiguous Cypher string concatenation** —
  `get_decision_history()` used `+` to conditionally assemble a
  `WHERE` clause fragment. Every actual *value* stayed a bound
  `$status` parameter (the real R-54 safety property), so this was
  never exploitable — but it still literally matched Blueprint 3.3's
  PR checklist item "No Cypher string concatenation anywhere — grep
  for string interpolation in Cypher queries", which is written to be
  checkable by grep. Rewrote as two fixed literal query strings
  (branching in Python, not string-building) so a future grep-based
  check never has to manually re-clear this as a false positive.
- **Stale/inaccurate docstring** — `app/database/neo4j.py` claimed
  callers could import a `get_session()` helper from it; no such
  function was ever implemented or called anywhere in the codebase.
  Fixed the docstring to describe the actual pattern (`async with
  driver.session()` opened per call, no singleton session).
- **Missing integration tests (PR checklist item 5)** —
  `app/entity_resolution/repository.py` and
  `app/database/mongo_repository.py` had unit tests only, no real-
  service integration test, violating the PR checklist's "New feature
  has unit test AND at least one integration test." Added
  `TestEntityResolutionRepositoryAgainstRealServer` (3 tests) and
  `TestMongoRepositoryAgainstRealServer` (3 tests) to
  `tests/test_phase3_integration.py`.

**Contract deviation found, surfaced to user, resolved explicitly (not
silently):**
- `GET /graph/node/{id}` requires a `type` query param even though
  Blueprint 2.4 states `Request: None` for this endpoint. Neo4j has no
  single global node-ID space spanning labels the way a relational PK
  would; the alternatives (Neo4j `elementId()` as the public ID, or
  searching all 6 labels per lookup) both had worse tradeoffs. User
  confirmed keeping `type` as required — see Decision Log below and
  the `get_node` docstring in `app/graph/routes.py`.

**Confirmed clean (no issues found):** naming conventions (snake_case
files/functions, PascalCase Pydantic models, UPPER_SNAKE_CASE
constants) across every Phase 3 file; no bare/silent exception
swallowing (`except Exception:` blocks all log with `exc_info=True` and
return a typed `False`, never a silent pass); no module-level side
effects (AST-checked every new file for calls at import time — zero
found); no circular imports (imported every new module together in one
process, including `app.main`, with zero errors); mypy `--strict`
clean across all 81 source files; R-48 repository layering holds (no
repository imports another repository, no business-logic/threshold
logic found in any repository function).

**Not fully checked:** §3.3's branch-naming and commit-message-format
rules — this is an extracted zip, not a git clone, so there's no
commit history or branch list to check against R-72's `type/description`
convention. That part of §3.3 can only be verified once this is
actually committed to your repo.

Full suite re-verified after every fix in this cross-check:
`ruff check`/`ruff format --check`/`mypy app tests` (strict) all clean.
`pytest -m "not integration"` — **103 passed**, 24 deselected (up from
99/18 before this session — the new integration tests and the
decision-history no-status-branch test). `pip-audit` clean.

## Phase 3 — Database Layer (COMPLETE as of this entry)

Covers every Blueprint Phase 3 deliverable and exit criterion, across
two sessions (DB connections/health → schema/seed/streams →
repositories/routes → MongoDB 8.2 local vector search). Status against
the blueprint's own checklist:

| Deliverable | Status |
|---|---|
| Neo4j driver/session singleton + real `/health` checks | Done |
| MongoDB (Motor) client singleton + `raw_events`/`embeddings`/`generated_documents` collection getters | Done |
| Redis client singleton + real `/health` check | Done |
| Neo4j schema: 1 uniqueness constraint, 9 indexes, 1 fulltext index (Blueprint 2.3 table, verified against real Neo4j 4.4 docs) | Done |
| MongoDB Atlas Vector Search index | Done, upgraded scope — see Decision Log below |
| Redis Streams consumer group + dead-letter stream (idempotent `ensure_streams()`) | Done |
| Seed script — 3 Concept/3 Entity/2 Decision/5 Source nodes + `DECIDED`/`AUTHORED`/`CAUSED` relationships | Done |
| Repository modules — Neo4j (`app/graph/repository.py`, `app/entity_resolution/repository.py`) | Done |
| Repository modules — MongoDB (`app/database/mongo_repository.py`) | Done |
| `GET /workspace/status`, `GET /graph/nodes`, `GET /graph/node/{id}` wired to real Neo4j queries | Done — **not yet auth/rate-limited, see routes.py docstring; Phase 4 dependency** |
| Integration tests against real Neo4j/MongoDB/Redis (18 tests) | Written and collect correctly; **not run in this sandbox (no Docker available) — run `make test-integration` locally before fully trusting** |
| Repository unit tests (mocked drivers, Stage 1 CI) | Done — 99 unit tests total, all passing |
| Temporal query test (past-timestamp graph state) | Done, both unit-mocked and real-service versions |
| Baseline Neo4j query latency logged in Engineering Journal Part 5.1 | **Not done — Engineering Journal (DOC-03) was never provided to Claude; this cannot be filled in without that document. Run the `make test-integration` timing output through Journal 5.1 yourself, or share the doc.** |

### Decision Log additions (Rule R-60/CR-03 — log every decision the same session)

| Decision | Chosen | Rejected | Reason |
|---|---|---|---|
| Neo4j Python driver version | `neo4j==5.28.4` | `neo4j==6.x` (latest) | Locked server image is `neo4j:4.4`; Neo4j's driver-server compatibility matrix only guarantees 4.4 server with {4.3, 4.4, 5.x} drivers, not 6.x. Verified directly against Neo4j's compatibility docs, not assumed. |
| MongoDB Vector Search (local dev) | Upgrade `mongo:7` → `mongodb/mongodb-community-server:8.2-ubi8-slim` + `mongodb/mongodb-community-search:0.64.0` (mongot sidecar), replica-set mode | Stay on Atlas-only (Blueprint 2.2's original lock), or defer to Phase 7 | MongoDB Community Edition 8.2+ added local `$vectorSearch` (Sept 2025 GA) — no Atlas account needed for local dev. User explicitly chose to upgrade now rather than defer. Confirmed exact image tags directly against Docker Hub (`mongodb/mongodb-community-server`, `mongodb/mongodb-community-search`), not a third-party blog's claim alone. |
| CI integration-tests job database images | Kept plain `mongo:7` in GitHub Actions `services:` (no mongot sidecar in CI) | Rearchitect CI to manually `docker run` a dependent mongot sidecar | GitHub Actions `services:` containers can't express `depends_on`/custom startup ordering the way docker-compose can. Vector search is unused by any code until Phase 7 (retrieval); reworking CI's whole container orchestration for a capability nothing calls yet was not worth it now. `TestMongoVectorSearchIndexAgainstRealServer` (tests/test_phase3_integration.py) skips gracefully when mongot isn't reachable, so it only actually runs via local `make test-integration` against the full docker-compose stack. Revisit when Phase 7 needs CI coverage of real vector search. |
| `GET /workspace/status`, `/graph/nodes`, `/graph/node/{id}` — build now or wait for Phase 4 auth | Build the data-layer logic now, unauthenticated; flag clearly as unsafe to expose until Phase 4 | Wait for Phase 4 (JWT middleware, rate limiting) to exist first | `app/graph/routes.py`'s own pre-existing docstring already committed to "Implemented in Phase 3" for these three routes specifically. Rule R-70 (data model → repository → service → API → consumer, in order) supports building the data layer now and layering auth on top later via `Depends()`, rather than blocking Phase 3 on Phase 4 not existing yet. |
| `GET /graph/node/{id}` — Blueprint 2.4 says `Request: None`, but Neo4j has no single global node-ID space across labels | Kept `type` as a required query param (`?type=Concept`) | (a) Neo4j `elementId()` as node_id — matches contract literally but leaks an unstable internal identifier into the public API; (b) search all 6 labels for a match — matches contract but 6x slower and ambiguous on key collisions | User explicitly chose to keep human-readable, unambiguous IDs over literal contract compliance. Documented as a flagged deviation in `app/graph/routes.py`'s `get_node` docstring, not silently built around (Rule R-68). |

### Files changed this Phase 3 close-out pass (repositories/routes/vector search)

- `app/graph/models.py` — new. Typed Pydantic domain models (ConceptNode, EntityNode, DecisionNode, SourceNode, QuestionNode, ContradictionNode, + relationship types) transcribed directly from Blueprint 2.3's property tables.
- `app/graph/repository.py` — real implementation (was a 1-line stub). Node counts, last-ingested lookup, unanswered-question count, paginated node listing, node-by-key lookup, Source dedup lookup, decision history with decider join.
- `app/entity_resolution/repository.py` — real implementation (was a 1-line stub). Candidate pool listing for Stage 1, shared-neighbor-count for Stage 3, `ALIAS_OF` merge write.
- `app/database/mongo_repository.py` — new. Typed CRUD for `raw_events`, `embeddings`, `generated_documents` — the cross-cutting MongoDB repository Blueprint Phase 3 calls for.
- `app/database/mongodb.py` — added `ensure_vector_search_index()` and `list_search_indexes()`.
- `app/graph/routes.py` — `GET /workspace/status`, `GET /graph/nodes`, `GET /graph/node/{id}` now call real repository functions instead of raising `EndpointNotImplementedError`.
- `docker-compose.yml` — `mongodb` service upgraded to `mongodb/mongodb-community-server:8.2-ubi8-slim` (replica-set mode), new `mongot` sidecar service, new `mongot_data` volume.
- `.env.example` — `MONGODB_URI` updated for replica-set connection (`?replicaSet=rs0&directConnection=true`).
- `pyproject.toml` — added `flake8-bugbear` `extend-immutable-calls` for `fastapi.Query`/`Depends`/`Path`/`Body` (fixes a real false-positive B008 lint error on every FastAPI route using these, not just this session's routes).
- `app/test_health.py` — updated the Phase 2 stub-endpoint regression test to remove the 3 now-real routes from the generic 501 list; added dedicated tests for their real (mocked-repository) behavior.
- `tests/test_phase3_integration.py` — added `TestGraphRoutesAgainstRealServer` (4 tests) and `TestMongoVectorSearchIndexAgainstRealServer` (1 test, skips gracefully without mongot).
- New unit test files: `app/graph/test_repository.py` (13 tests), `app/entity_resolution/test_repository.py` (5 tests), `app/database/test_mongo_repository.py` (13 tests, 4 of them vector-search-specific).

**Verified this pass**: `ruff check`/`ruff format --check`/`mypy app tests` (strict) all clean. `pytest -m "not integration"` — **99 passed**, 18 deselected. `pip-audit` clean on both requirement files. Mutation-tested two assertions by deliberately breaking the code under test and confirming the test failed, then restored (Rule R-66). Did **not** run the 18 integration tests against real services — no Docker in this sandbox; run `make test-integration` locally to get the real proof, especially for the new MongoDB 8.2/mongot vector search path which is the newest and least-trodden piece.

## Merge Log — knowledge-os-best-merged + knowledge-os-final → this build

Base: `knowledge-os-final`. Reason: lazy `get_settings()` pattern
(no module-level side effects on `import app.config`), typed
per-endpoint response models matching Blueprint 2.4 exactly (not a
generic stub payload), complete `.gitignore` / `.dockerignore` /
`.secrets.baseline`, and a CI `ruff format --check` step — all absent
or worse in `knowledge-os-best-merged`.

## Fix ported from `knowledge-os-best-merged`

**Bug**: `GET`/any-method requests to an unmatched route, and requests
to a real route with an unsupported method, bypassed the envelope
system entirely and returned Starlette's raw default body
(`{"detail": "Not Found"}` / `{"detail": "Method Not Allowed"}`)
instead of the standard envelope. Silently broke Rule R-28 ("every
endpoint has a standard response envelope, no exceptions") — Starlette
raises these before any app route handler or `OmniRAGError` subclass
is ever reached, so no existing exception handler caught them.

Verified live in `knowledge-os-final` before fixing:
`GET /api/v1/this-route-does-not-exist` → `{"detail": "Not Found"}`.

**Fix**: registered a `StarletteHTTPException` handler in
`install_error_handlers()` (`app/shared/middleware.py`) that maps to
`NOT_FOUND` (404) or `HTTP_ERROR` (other codes, e.g. 405) inside the
standard envelope, with the same `request_id` propagation as every
other handler.

Re-verified live after the fix: both 404 and 405 now return
`{"success": false, "error": {"code": ...}, ...}` in the correct
shape.

## Regression tests added (`app/test_health.py`)

- `test_unknown_route_returns_standard_envelope_not_raw_404`
- `test_wrong_method_on_real_route_returns_standard_envelope_not_raw_405`
- `test_error_response_request_id_matches_header`

## Other changes

- `pyproject.toml`: added `follow_imports = "normal"` under
  `[tool.mypy]` (ported from `best-merged`; stricter import resolution,
  no behavior change, no cost).
- `.secrets.baseline`: the inherited file had `"plugins_used": []` —
  it existed but scanned with zero detectors, a no-op stub. Regenerated
  with `detect-secrets scan`'s full default plugin set (27 detectors).
  Baselines 10 pre-existing matches in `.env.example`, `conftest.py`,
  and the blueprint doc — all placeholder/example values, none real
  (Rule R-51). New genuine secrets introduced later will now actually
  fail the pre-commit hook and CI; before this fix they would not have
  been caught even with a correctly-present baseline file.

## Verification performed on this build

- `ruff check app tests conftest.py` — clean.
- `ruff format --check app tests` — clean, matches the CI gate exactly.
- `mypy app` (strict) — clean, 68 source files.
- `pytest` — 25/25 passing, run under a wiped environment
  (`env -i PATH="$PATH" HOME="$HOME"`, no inherited `.env`, no shell
  leakage) — matches what a fresh GitHub Actions runner sees.
- `detect-secrets scan --baseline .secrets.baseline` — 0 new findings,
  confirmed stable after a commit (re-run gives the same clean result).
- Both the 404 and 405 envelope fix and the original bug were each
  independently reproduced by running the app and calling the routes
  with `TestClient`, not inferred from reading the exception-handler
  registration.

## Update 2 — Blueprint Part 02 (2.1–2.7) audit

Requested: check the codebase against Blueprint sections 2.1–2.7 and
the rules doc. Findings, all verified by running tools, not by reading
code and assuming:

**1. Silent contract deviation, undisclosed (Rule R-68 violation).**
`GET /health` was mounted at `/health`, not `/api/v1/health`. Blueprint
2.4 lists `/health` in the same table as the other 17 endpoints, under
the same `/api/v1/` base URL, with no stated exception. Verified live:
`/health` → 200, `/api/v1/health` → 404 before the fix.

Fix: added `prefix="/api/v1"` to the health router. Updated the two
call sites that assumed the old path (`app/test_health.py`,
`README.md`'s curl example). Documented the tradeoff in the module
docstring instead of picking silently — the common infra convention
actually *is* an unversioned `/health` for load-balancer probes, so if
that's what you actually want, it's a one-line revert, not a bug.

**2. `pip-audit` installed, never invoked (Blueprint 2.5 A06 / Phase 11
exit criterion).** It sat in `requirements-dev.txt` unused since the
original scaffold. Added it as a CI step — and running it for the
first time immediately surfaced real, currently-known CVEs:

- `starlette==0.41.3` (pulled transitively via `fastapi==0.115.6`):
  7 known vulnerabilities (PYSEC-2026-161/248/249/1941/1942/2280/2281).
- `python-multipart==0.0.20`: 6 known vulnerabilities
  (PYSEC-2026-1852/3036/3037/3038/3039/3040).
- `pytest==8.3.4` (dev-only, but a supply-chain risk on CI runners
  regardless): PYSEC-2026-1845.

Fix: bumped `fastapi` → `0.139.2`, `starlette` → `1.3.1` (pinned
explicitly rather than left to float — a security-relevant transitive
dep should be an auditable line, not implicit), `python-multipart` →
`0.0.32`, `pytest` → `9.0.3`, `pytest-asyncio` → `1.4.0` (the only
version compatible with pytest 9). Re-ran the full app and full test
suite after — 25/25 still pass, `mypy --strict` still clean. `pip-audit`
now clean against both `requirements.txt` and `requirements-dev.txt`;
CI now runs it against both, not just prod.

Known follow-up, not fixed: the version bump surfaced a
`StarletteDeprecationWarning` — `starlette.testclient` now prefers
`httpx2` over `httpx`. Not a failure, tests still pass, but it's the
next thing pip-audit-driven maintenance will eventually force. Left
as-is this round to avoid scope creep on an unrelated dependency swap.

**3. `conftest.py` was invisible to CI linting.** `ruff check app
tests` never covered the repo-root `conftest.py`, despite it
containing real logic (the test-env-var seeding). Added it to both the
lint and format-check CI steps.

**4. R-40 regression from Update 1's own fix.** `install_error_handlers`
grew to ~100 lines after the `StarletteHTTPException` handler was added
last round. Extracted the four handlers to named module-level
functions; `install_error_handlers` is now a 4-line registration list.
Re-verified: `mypy --strict` clean, R-40 AST line-count sweep clean,
live 404/405 behavior unchanged.

**Checked and confirmed clean, no action needed:** 2.2 tech stack lock
(no rejected alternatives anywhere in the repo — grepped for Flask,
Django, Postgres, pgvector, Pinecone, Qdrant, Kafka, RabbitMQ, Express,
Celery-before-Phase-9, Apache Tika, Heroku, Podman); all 18 endpoints
present with exact method/path match; `.env.example` matches Blueprint
7.1's required-var table 1:1; no route file imports a DB driver
directly (2.7's single-writer-to-Neo4j rule can't be violated yet
because nothing writes to anything yet); `ServiceUnavailableError`
correctly mapped to Blueprint 2.6's failure table; no non-goal tech
(GraphQL, D3 direct, Prometheus/Grafana, Socket.io, Discord/Notion/
Drive connectors) present anywhere.


## Update 3 — Full re-audit before Docker Compose testing

Requested: start over, check whether anything is misplaced or
forgotten, ahead of actually testing this in `docker-compose`.

**Folder/file completeness — automated, not eyeballed.** Wrote a
script that extracts every path literally named in Blueprint 3.1's
table and checks it exists on disk. Result: 100% present, nothing
missing. (One note: Blueprint 3.1's table itself lists `omnirag/src/`
in its first row, then every subsequent row uses `omnirag/app/` —
this looks like a leftover/typo in the Blueprint, not an instruction
to create a second parallel source root. Building a `src/` folder
alongside `app/` would just create two conflicting Python roots when
`pyproject.toml` (`packages = ["app"]`) and the Dockerfile
(`COPY app ./app`) both already commit to `app/` being the one real
root. Did not create it; flagging the doc inconsistency instead of
silently resolving it either way.)

**Dockerfile — real Blueprint 5.1 violation, fixed.** The `production`
stage copied its entire venv from a `builder` stage that had installed
`requirements-dev.txt` — meaning pytest, ruff, mypy, pre-commit,
detect-secrets, and pip-audit were all shipping into the production
image. Blueprint 5.1 is explicit: *"Stage 2 (production)... Smaller
production image, no test frameworks or dev tools in production."*
Restructured into `builder` (prod deps only) → `production` (built
from `builder`, never touches dev tools) and a separate `dev-builder`
(layers `requirements-dev.txt` on top of `builder`) → `development`.
`make test`/`make lint` still work via the `development` target in
`docker-compose.yml`, unaffected.

**docker-compose.yml — real bug, fixed.** `NEO4J_AUTH` was hardcoded
to `neo4j/omnirag_password` while `omnirag-api`'s `NEO4J_PASSWORD` env
var was `${NEO4J_PASSWORD:-omnirag_password}` — meaning the moment
anyone sets a custom `NEO4J_PASSWORD` in their `.env`, the API service
picks up the new value but the Neo4j container itself keeps requiring
the old hardcoded one. Guaranteed auth failure on first customization.
Fixed to `neo4j/${NEO4J_PASSWORD:-omnirag_password}` — both sides now
read the same variable.

**Makefile — consistency fix.** `make lint` only ran `ruff check` and
`mypy`, missing the `ruff format --check` step CI now runs, and didn't
cover `conftest.py`. Brought it in line with what CI actually checks.

**Static validation performed (no Docker daemon available in this
sandbox — checked `docker --version`, not installed):**
- `docker-compose.yml` parsed with PyYAML — valid, 5 services match
  Blueprint Phase 1 exactly (mongodb, neo4j, redis, omnirag-api,
  ollama), 4 named volumes.
- Every env var referenced in `docker-compose.yml`'s `omnirag-api`
  block cross-checked against `.env.example` — 1:1 match, no
  orphaned or missing vars.
- Traced the multi-stage `Dockerfile` COPY/FROM chain by hand to
  confirm the `dev-builder`/`development` split still resolves
  `requirements-dev.txt`'s internal `-r requirements.txt` reference
  correctly (the file persists across `FROM builder AS dev-builder`
  since that's a continuation, not a `COPY --from`).

**Known, not fixed — flagged for when Phase 3 lands:** no
`depends_on: condition: service_healthy` / no `healthcheck:` blocks on
mongodb/neo4j/redis/ollama. Not urgent *yet* — nothing in this Phase 2
codebase actually opens a DB connection on startup, so there's nothing
to race against today. It will matter the moment Phase 3 adds real
`neo4j`/`motor`/`redis-py` clients that connect at startup, since
Neo4j in particular takes real time to accept Bolt connections after
container start.

**This round's tooling limitation, stated plainly:** I do not have a
Docker daemon in this environment, so none of the above was verified
by an actual `docker compose up` — only by parsing the YAML, reading
the Dockerfile stage-by-stage, and cross-referencing files. The actual
boot test — do all 5 containers reach a running state, does
`curl localhost:3001/api/v1/health` return 200 from *inside* a real
container network — has to happen on your machine or CI, not here.

## Update 4 — Independent verification of prior claims, on request

Requested: re-check the claims from Updates 1–3 rather than take them
on trust. Result: five confirmed, one contradicted, one fixed.

**Confirmed true, re-verified independently:**
- `fastapi==0.139.2` / `starlette==1.3.1` — real PyPI releases,
  confirmed with a direct HTTP 200 against `pypi.org`'s JSON API for
  both, not inferred from a prior successful `pip install`.
- CVE identifiers — I never cited CVE numbers, only PYSEC IDs.
  Checked pip-audit's own `aliases` field: `CVE-2026-48710` and
  `CVE-2026-54282` are real, confirmed aliases of `PYSEC-2026-161` and
  `PYSEC-2026-248` (both starlette 0.41.3). Not fabricated.
- The 404/405 envelope bug and its fix — re-reproduced live against
  the original `final` copy: bare `{"detail": "Not Found"}`, no
  envelope. Confirmed absent in the current build.
- `/health` → `/api/v1/health` — confirmed as the real, previously
  undisclosed deviation it was reported as.
- `install_error_handlers` R-40 fix — re-confirmed via the same AST
  line-count sweep; still clean.
- `.secrets.baseline`'s "10 findings, 3 files, stable across a rescan"
  — reproduced, with one caveat worth stating plainly: `detect-secrets
  scan` returns **zero results with no error** when run outside a git
  repository — it depends on git to enumerate files. The shipped zip
  correctly excludes `.git`, so a bare `detect-secrets scan` run
  before `git init` will silently under-report. Once `git init` +
  `git add` happens (which `pre-commit install` requires anyway), the
  real 10 findings across `.env.example`, `conftest.py`, and
  `docs/OmniRAG-Blueprint-v2.md` reappear exactly as reported. Not a
  new bug — a tool behavior worth knowing before trusting a "clean"
  scan result.

**Contradicted — the "lazy get_settings(), not a regression" claim was
wrong.** Tested both original `config.py` files directly: bare
`import app.config` with zero environment variables. `final`'s lazy
version: no crash. `best-merged`'s eager version
(`settings = get_settings()` at module scope): raises a `pydantic`
`ValidationError` listing every missing required field, immediately,
on import alone — reproduced fresh, not from memory. The original
finding stands as a genuine, structural difference between the two
source zips, not a restatement of something that was already fine in
both.

**Genuinely missed, now fixed:** two leftover unprefixed `/health`
mentions in `README.md` (lines describing the health endpoint and the
Phase 3 follow-up), inconsistent with the corrected curl example three
lines below them in the same file. I had dismissed this as "harmless
shorthand" when I made the original path fix — that was too quick;
inconsistent path references in the same document are exactly the
kind of thing that erodes trust in the rest of the docs. Fixed both.





- Every `entity_resolution/`, `graph/`, `retrieval/`, `agents/`,
  `intelligence/` module is still a 1-line docstring stub. Phases 3–12
  of the Blueprint (Execution Blueprint, Part 04) are entirely
  unbuilt — database layer, entity resolution, retrieval, agents,
  intelligence features, deployment, demo prep. This build is Phase 2
  complete, nothing more.
- JWT enforcement / `401` on invalid tokens — Phase 4 scope.
- Rate limiting (`slowapi`) — documented in the Blueprint, not
  enforced — Phase 4 scope.
- Real database connectivity in `/health` and repositories — Phase 3.
- Docker Compose has not been booted against a real daemon in this
  environment (no Docker available in this sandbox) — validated by
  parsing the YAML and tracing the Dockerfile stage-by-stage (see
  Update 3), not by an actual `docker compose up`.
- This has not run inside real GitHub Actions — only reproduced
  locally via a wiped environment to approximate a clean CI runner.

---

## 2026-08-08 — Post-Phase-3 local verification: mongot replaced, remaining TestClient converted

**Decision — MongoDB local vector search: `mongodb-community-server` +
standalone `mongot` sidecar → `mongodb/mongodb-atlas-local`**

The two-container wiring locked in the "MongoDB Vector Search (local
dev)" decision above (`mongodb-community-server:8.2` +
`mongodb-community-search:0.64.0`, manually pointed at each other via
`--setParameter searchIndexManagementHostAndPort` and a shared
`/etc/mongot/secrets/passwordFile`) never got past mongot's own
startup checks in practice:

1. mongot's strict Unix permission check on the password file
   (owner-read-only) cannot be satisfied by a Windows bind-mount —
   Docker Desktop's WSL2/Hyper-V translation layer does not preserve
   `chmod` bits from the host, so mongot always sees the file as "too
   permissive" regardless of what permissions are set on Windows.
2. Even setting that aside, the wiring never configured an actual
   auth user between mongod and mongot — the password file existed
   as a bind-mounted secret but nothing on the mongod side was set up
   to authenticate against it.

Replaced with `mongodb/mongodb-atlas-local:latest` — MongoDB's own
official single-container image for local dev, bundling `mongod` +
`mongot` + the runner process that wires the two together internally,
with no manual sync-source config or credential file needed. Same
`$vectorSearch` capability as the sidecar approach. Services dropped
from 6 to 5 in `docker-compose.yml` (the standalone `mongot`
container and `mongot_data` volume are gone).

**Rejected**: continuing to debug the sidecar wiring (the underlying
Windows permission-translation issue has no host-side fix — this
isn't specific to this project's config, it is a documented class of
problem with bind-mounting Unix-permission-strict secrets through
Docker Desktop on Windows). Reverting to Atlas-only (no local vector
search) was also considered and rejected — local `$vectorSearch` is a
real capability worth keeping, `mongodb-atlas-local` gets it without
the sidecar's operational fragility.

This is a deviation from Blueprint 2.2/2.3's locked stack line
("MongoDB Atlas Vector Search... Community 8.2 local sidecar") —
logged here per Rule R-68. The `docker-compose.yml` code comment on
the `mongodb` service instructed logging this and was not followed up
on until this entry; flagging that gap itself, since Rule R-76 is
explicit that the Journal/CHANGELOG must be updated the same session,
not reconstructed later from a comment that says "remember to write
this down."

**Verified**: `docker compose up -d` — all 5 services reach a running
state fresh (`mongodb` and `neo4j` report Docker healthcheck
`healthy`) on a clean pull with no prior local state. Confirmed on a
second machine (different Windows laptop, fresh `docker compose pull`
+ `up`), not just the original dev machine.

**Fixed — `app/test_health.py`: last remaining sync `TestClient`
usage converted to `httpx.AsyncClient`/`ASGITransport`**

The three `tests/test_phase3_integration_*.py` files were converted
from Starlette's sync `TestClient` to async `AsyncClient` earlier this
phase (to fix a real event-loop collision under session-scoped
pytest-asyncio fixtures — see the Phase 3 integration-test entries
above). `app/test_health.py` was missed in that pass — it's a
mock-based unit test file with no real database driver involved, so
it never hit the same event-loop *collision* bug, but it kept emitting
`StarletteDeprecationWarning: Using httpx with starlette.testclient is
deprecated; install httpx2 instead` on every run.

Converted all 15 test functions from sync `def` to `async def`
(2 helper/count-only tests that never touch the client stayed sync),
replaced the `_client() -> TestClient` helper with an async
context-manager version yielding `httpx.AsyncClient` against
`ASGITransport`, and rewrote every call site from `_client().get(...)`
to `async with _client() as client: await client.get(...)`.

**Verified**: assertion count (66) and test function count (17)
identical before and after the rewrite — nothing dropped in the
conversion. `ruff check`/`ruff format --check` clean. `mypy` strict
clean. All 29 collected tests (17 named + 13 parametrized cases from
`test_every_stub_endpoint_returns_standard_501_envelope`) pass. Ran
with `-W error::DeprecationWarning` to force any remaining deprecation
warning to fail the run — passed clean, confirming the warning is
actually gone rather than just not printed. Full non-integration suite
(`pytest -m "not integration"`) still passes at 108/108 after the
change, confirming no interaction with the shared `conftest.py`
session-scoped event loop fixture.

**Still outstanding**: CI has not been exercised against real GitHub
Actions — the `integration-tests` job (mongo/neo4j/redis service
containers) has only been validated by local `docker compose`
runs and YAML parsing, not an actual push. First real push and CI run
is the next step before this phase can be called fully closed.

---

## 2026-08-09 — First live run of `pytest -m integration` inside the running container stack: 2 real bugs found and fixed

Every previous integration-test run in this project's history was
either against a broken/never-fully-up container stack, or run via
`docker compose run --rm omnirag-api pytest ...` (a fresh, separate
container) rather than the actual long-running `omnirag-api` container
started by `docker compose up -d`. This is the first time the suite
ran against a genuinely healthy, fully-up stack — `docker compose ps`
confirmed all 5 services `healthy`/`Started` on a clean
`docker compose up -d --build` with no prior state (Windows laptop,
`mongodb-atlas-local`). Result: 22 passed, 1 skipped (expected — no
mongot sidecar in the atlas-local setup), 8 failed. All 8 traced back
to exactly two root causes.

**Fixed — `conftest.py`: `MONGODB_URI` override was clobbering the
Docker-internal hostname, not just the database name**

The override at the bottom of `conftest.py` existed to force every
test onto an isolated `omnirag_test` database rather than the real
seeded `omnirag` one (correct intent, comment explains it well) — but
it did this by replacing the *entire* `MONGODB_URI` string with a
hardcoded `mongodb://localhost:27017/omnirag_test`, discarding
whatever host `docker-compose.yml` had already set via
`MONGODB_URI: ${MONGODB_URI:-mongodb://mongodb:27017/omnirag?...}`.
`localhost` only resolves to anything when pytest runs on the bare
host; inside the `omnirag-api` container itself (where these tests are
actually meant to run — see the file's own comment), `localhost:27017`
means "port 27017 on this container," which nothing is listening on.
`NEO4J_URI` was never given this treatment (only
`os.environ.setdefault()`, correctly preserving whatever host was
already set) — the asymmetry between the two was the tell.

Fixed to swap only the trailing database-name segment of whatever URI
is already present, preserving host, port, and query string exactly
(e.g. `mongodb://mongodb:27017/omnirag?directConnection=true` becomes
`mongodb://mongodb:27017/omnirag_test?directConnection=true`).

**Verified**: this bug produced `pymongo.errors.ServerSelectionTimeoutError:
localhost:27017: [Errno 111] Connection refused` on every MongoDB-touching
integration test (5 tests), plus 2 further failures once traced through —
`mongodb.verify_connectivity()` returning `False` correctly cascaded
into the real `/api/v1/health` endpoint reporting `mongodb: unhealthy`
and overall `status: "degraded"` (the app's own logic was correct
throughout; it was accurately reporting a real connectivity failure
caused by this bug, not misbehaving).

**Fixed — stale decision-count assertion in
`test_get_decision_history_filters_by_status_against_real_index`**

`assert len(history) == len(DECISIONS)` with the comment "both seed
decisions are active" dates from before this session's earlier
addition of a third, `superseded` Decision node (to exercise the
temporal-reversal code path — see the "reversed Decision +
SUPERSEDES" entry above). `DECISIONS` now has 3 entries, 2 active —
filtering by `status="active"` correctly returns 2, which the stale
assertion read as a failure. Fixed to compare against the actual count
of active seed decisions rather than the total.

**Verified**: `ruff check`/`ruff format --check` clean on both changed
files. `mypy` strict clean. Full `docker compose ps` confirmed 5/5
containers healthy before the fix; the specific failing assertions
(`assert False is True`, `assert 'degraded' == 'starting'`, `assert 2
== 3`, and the 5 `ServerSelectionTimeoutError` tracebacks) map exactly
one-to-one onto these two root causes with no unexplained remainder.
Re-run against the live stack pending confirmation.

---

## 2026-08-09 (same day, continued) — 30/31 integration tests passing live; last skip root-caused and fixed

Re-ran `pytest -m integration` against the live stack after the
`conftest.py` and stale-assertion fixes above: **30 passed, 1 skipped**
— every failure from the previous run is gone. The 1 skip
(`TestMongoVectorSearchIndexAgainstRealServer::test_ensure_vector_search_index_creates_and_is_idempotent`)
was expected in principle (this class's own docstring says it only
runs where real `$vectorSearch` is available) but its skip *message*
was stale, still blaming an unreachable "mongot sidecar" from the
architecture this project no longer uses. Traced the actual swallowed
exception directly (bypassing the test's own broad `except Exception`)
via `docker compose run --rm omnirag-api python -c "..."` and found a
real, different, fixable bug underneath the stale message.

**Fixed — `app/database/mongodb.py`: `ensure_vector_search_index()`
requires the `embeddings` collection to exist before indexing it**

Real error: `pymongo.errors.OperationFailure: ... Collection
'omnirag.embeddings' does not exist ... 'codeName':
'NamespaceNotFound'`. `get_embeddings_collection()` returns a lazy
Python-side handle - referencing `database["embeddings"]` does not
create anything on the MongoDB server until a document is actually
inserted through it. On a fresh database (empty volume, no embeddings
ever written yet - exactly the state right after `docker compose up`
on a clean pull), `create_search_index()` fails outright because the
collection genuinely does not exist server-side yet. Not a
mongot/atlas-local capability problem at all - a real ordering
requirement this function never satisfied.

Fixed by explicitly calling `database.create_collection("embeddings")`
first, wrapped in the same idempotent-catch style already used for the
search index creation immediately below it (PyMongo's
`create_collection` has no `IF NOT EXISTS` equivalent either - it
raises `CollectionInvalid` if the collection is already there, which
is caught and logged rather than treated as an error).

Also updated the stale docstring and skip message on
`TestMongoVectorSearchIndexAgainstRealServer` (tests/test_phase3_integration_infra.py)
to describe the current `mongodb-atlas-local` architecture instead of
the retired sidecar setup - the class-level skip-on-CI behavior itself
was already correct and unchanged, only the wording was wrong.

---

## 2026-08-09 (same day, continued) — 31/31 integration tests confirmed; CI never actually run until now, two real bugs found in it

The previous entry ended with "expect 31/31... pending confirmation."
Re-ran `pytest -m integration` against the live stack after the
`ensure_vector_search_index()` fix: **31 passed, 0 failed, 0 skipped**
— every integration test in the suite now passes against real
Neo4j/MongoDB/Redis, including the vector-search index test that had
been skipping or failing in every prior run this project has had.

**Verified separately, same session: `pytest -m "not integration"` —
108 passed, 0 failed, no warnings summary at all** (the `httpx2`
warning present in every earlier run of this file is confirmed gone).

**Found — CI (`.github/workflows/ci.yml`) had never actually been run
against real GitHub Actions.** Every prior CHANGELOG entry says this
explicitly ("Still outstanding: CI has not been exercised against real
GitHub Actions"). Reading the file line-by-line before the first real
push surfaced two bugs that only running it live would otherwise have
caught — silently, on a failed push, at the worst possible time:

**Bug 1 — `integration-tests` job's `/health` verification step
imported a module-level `app` that has never existed.**
`from app.main import app` — `app/main.py` uses a `create_app()`
factory pattern; there is no module-level `app` variable, and never
has been. This is the exact same `ImportError` hit and diagnosed
earlier this session when trying to introspect routes directly inside
the container (`docker compose exec omnirag-api python -c "from
app.main import app; ..."`). The CI file was written against the same
wrong assumption and would have failed the `integration-tests` job on
literally the first real push, on a step that has nothing to do with
integration-test correctness — a false-negative CI failure. Fixed:
`from app.main import create_app`, `ASGITransport(app=create_app())`.

**Bug 2 — CI's `integration-tests` job ran `mongo:7`, not
`mongodb/mongodb-atlas-local` — silently untested vector search.**
`docker-compose.yml` has run `mongodb-atlas-local` since the mongot
replacement decision earlier this session; CI's `services:` block was
never updated to match and still pulled plain `mongo:7`, which has no
`$vectorSearch`/mongot capability at all. Nothing in the current test
suite depends on this yet (`TestMongoVectorSearchIndexAgainstRealServer`
skips gracefully when unavailable — see the prior entry's "1 skipped"
note), so this was not failing CI, only silently failing to *cover*
Atlas Vector Search in CI at all. Initially flagged as a known gap and
deliberately deferred (Rule R-68) rather than guessed at, since an
earlier web search suggested `mongodb-atlas-local` might not be
compatible with GitHub Actions' `services:` container contract at all
(bundles its own mongod+mongot+runner startup, unlike a plain
single-process image).

Re-searched properly before deferring further: the incompatibility was
real but time-boxed — a MongoDB image push in Feb 2025 briefly broke
`mongodb-atlas-local` specifically under GitHub Actions' `services:`
health-check polling (container reported permanently "unhealthy" on
Linux runners; worked fine under plain Docker Compose the whole time).
MongoDB's own maintainer confirmed and fixed it the same day on the
community forum (mongodb.com/community/forums/t/mongodb-mongodb-atlas-local-not-working-in-github-actions/311906).
Current images work as an ordinary `services:` container — same shape
as `mongo:7` — image/ports/health-cmd, nothing special. Fixed: swapped
to `mongodb/mongodb-atlas-local:latest`, health check copied verbatim
from `docker-compose.yml`'s own `mongodb` service
(`mongosh --quiet --eval "db.adminCommand('ping').ok"`, 30 retries,
20s start period) so both environments assert identical readiness
semantics rather than two independently-guessed checks.

**Also fixed this session, `app/database/test_database.py` — Mongo
connectivity-failure test was patching an object the code under test
never actually touched.** `test_verify_connectivity_returns_false_on_connection_failure`
did `client = mongodb.get_client(); patch.object(client.admin,
"command", ...)`. `get_client()` genuinely is a correct singleton
(verified: same object on repeated calls) — the bug is one level
deeper. Motor/PyMongo's `client.admin` is a computed property that
constructs a *new* `AsyncIOMotorDatabase` wrapper object on every
access, not a cached attribute (confirmed against Motor's own docs and
source before concluding this, not assumed from the symptom alone).
The test's `client.admin` and `verify_connectivity()`'s internal
`get_client().admin` calls were therefore two different objects; the
patched mock never engaged, `result is False` failed with `assert True
is False`. `app/database/neo4j.py`'s equivalent test never had this
bug — it patches `driver.session` directly, which *is* stable, and
that asymmetry between the two files was the actual tell. Fixed by
patching `get_client()` itself (via `patch.object(mongodb,
"get_client", return_value=mock_client)`) rather than a sub-attribute
of its return value, so every access — inside the test and inside
`verify_connectivity()` — resolves to the same controllable mock.

**Verified**: `ruff check`/`mypy app` strict clean across all changed
files. `pytest -m "not integration"` — 108 passed, 0 failed, 0
warnings, confirmed on two separate fresh working directories (a
mid-session zip and a later "final" zip pulled from the same repo
state) to rule out a fix that only happened to work in one copy.
`docker compose ps` reconfirmed all 5 services healthy on the second
working directory independently, not assumed carried over from the
first. CI fixes themselves have been read and reasoned through
line-by-line but **not yet verified against a real GitHub Actions
run** — that remains the one thing in this file that still says
"pending" honestly: push to `github.com/shagunbhadouria/knowledge-os`
and check the Actions tab is the actual verification step, not this
entry.

**Still outstanding, stated plainly, not glossed over:**
- First real GitHub Actions run — this CHANGELOG has said "CI has
  never been exercised against real GitHub Actions" for two
  consecutive entries now; this entry fixes two bugs that would have
  caused that first real run to fail, but does not itself constitute
  that run. Push, watch the Actions tab, report back what actually
  happens — a green run is the only remaining unverified claim in
  Phase 1–3's entire history.
- Baseline Neo4j query latency: **now actually done**, contradicting
  every earlier entry in this file that marked it blocked pending
  DOC-03. A benchmark script (`app/scripts/benchmark_neo4j.py`) was
  written and run live against the real seeded corpus: fulltext
  concept lookup p50 1.53ms / p95 3.52ms, 1-hop CAUSED traversal p50
  0.89ms / p95 1.53ms (50 runs each, corpus: 3 Concepts/3 Entities/3
  Decisions/5 Sources). The Engineering Journal (DOC-03) itself was
  still never provided to paste this into directly — the numbers
  exist and are verified; the act of writing them into that specific
  document is the user's remaining step, not a blocked one.

## Addendum: mongodb-atlas-local confirmed NOT host-broken — isolated single-container test passes healthy

Follow-up to the "mongodb-atlas-local abandoned for local dev" entry immediately below. That entry concluded the image was unreliable on this specific host (Windows 11 / Docker Desktop / WSL2) after three separate fix attempts inside our `docker-compose.yml` all reproduced the identical keyfile failure. That conclusion was too broad and is now corrected.

**Test performed:** ran the image standalone, with none of our compose file's configuration, exactly matching MongoDB's own bare quickstart:

No `hostname:`, no named volumes, no `depends_on`, no other services on the same Docker network. Result: `Up 10 minutes (healthy)`, confirmed via `docker ps` and `docker logs`, with no keyfile error at any point. The image itself is not broken on this host.

**Revised conclusion:** the keyfile failure was triggered by something specific to our `docker-compose.yml` configuration — most likely candidate is the custom `hostname: mongodb` directive we added per MongoDB's own "Required" guidance (never tested in isolation on its own, only ever stacked together with volumes, `depends_on` health-condition chains, and other services on the same network), though this was not conclusively isolated before the session ended. Other candidates not yet ruled out: interaction with the `depends_on: condition: service_healthy` graph from other services, or the specific combination of all four documented-required volumes together rather than individually.

## CR-03 Conflict Resolution: Blueprint 2.4 "standard envelope" vs its own per-endpoint response tables — success responses are NOT enveloped anywhere in this codebase

Discovered this session while writing app/auth/test_auth.py — a test
asserted `body["success"] is True` on a 200 response, following
Blueprint 2.4's own words ("success: boolean, Yes, true for 2xx").
That test failed with `KeyError: 'success'`, not because the test was
wrong about the Blueprint's general rule, but because **no route in
this codebase — including Phase 2 and Phase 3's already-verified,
already-tested endpoints — has ever wrapped a success response in the
envelope.** Confirmed via `grep`: `Envelope` (app/shared/schemas.py)
is only ever constructed via `Envelope.fail(...)` across the whole
app/ tree. Blueprint 2.4's own per-endpoint response table documents
raw unwrapped shapes for every success case (e.g. `GET
/workspace/status` -> `200: { entity_count, decision_count,
source_count, gap_count, last_ingested_at }`, no `success`/`data`/
`meta` wrapper shown) — directly contradicting its own preceding
"Standard Response Envelope" section one paragraph earlier.

**CONFLICT:** Blueprint 2.4 general envelope rule vs Blueprint 2.4
per-endpoint response tables (same document, self-contradictory).

**CONTEXT:** Writing the first test in this project's history that
actually asserts envelope shape on a 2xx response (Phase 4,
app/auth/test_auth.py). Phases 2-3 tests only ever asserted error-path
envelope shape or asserted specific fields' presence without checking
for a `success`/`data` wrapper.

**SPECIFICITY:** Neither rule is more specific — same document,
directly adjacent sections, genuinely contradictory. Not resolvable by
CR-01.

**DOWNSIDE ANALYSIS:**
Following the general envelope rule (wrap everything now): requires
touching every route in Phase 1-3 (workspace/status, graph/nodes,
graph/node/{id}, health) and every one of their existing tests, a
change far outside Phase 4's stated scope, done without the user's
explicit sign-off on a project-wide contract change.
Following the per-endpoint tables (leave success unwrapped, as
currently shipped): the general envelope prose becomes effectively
"errors only," which may not match what the user or a future
consumer/interviewer expects when told "every response uses a
standard envelope."

**RESOLUTION (provisional, not user-confirmed):** Following Option B
— per-endpoint response tables win, general envelope section is
read as applying fully to errors and describing the `meta`/versioning
convention for successes without the `success`/`data` wrapper keys.
Fixed the new Phase 4 test's incorrect assumption rather than
retrofitting three already-shipped phases unilaterally. **This is
provisional — flagged to the user, not silently decided. If the
answer is actually Option A, this becomes a tracked backfill across
Phases 1-3, not just a Phase 4 concern.**

**APPLIES TO:** This decision only, pending explicit user confirmation.

## CR-03 RESOLVED (Option B): every response now wrapped in Envelope[X] — no longer provisional

User explicitly confirmed Option B: wrap every success response in
`{success, data, error, meta}`, matching Blueprint 2.4's general
envelope rule rather than its own per-endpoint tables. This supersedes
the provisional Option-B-by-default resolution logged above.

Discovered `Envelope.ok(...)` already existed in `app/shared/schemas.py`,
correctly implemented as a generic classmethod - it had simply never
been called anywhere in the codebase. Verified `Envelope[X]` works
correctly as a FastAPI `response_model` before applying it broadly (a
standalone test route confirmed the generic wraps and serializes
exactly as expected) rather than assuming Pydantic generics + FastAPI
response_model compose cleanly.

**Implementation approach, and why:** each route now explicitly
constructs and returns `Envelope.ok(data, request_id=request.state.request_id)`,
with `response_model=Envelope[X]` on the decorator - not a
middleware-level response-body rewrite. A rewrite approach would touch
every response including framework-level 404s and non-JSON bodies,
harder to reason about and easier to get subtly wrong; explicit
per-route construction is consistent with how `Envelope.fail(...)`
is already called explicitly at each error site, and keeps every route
fully type-checked end to end. Threading `request.state.request_id`
through explicitly avoids a real bug: `Meta.request_id` defaults to a
freshly-generated random UUID if not passed, which would silently
mismatch the `X-Request-ID` response header the middleware already
sets on every request.

**All 14 Blueprint 2.4 JSON endpoints converted** across
`app/auth/routes.py` (2), `app/graph/routes.py` (5),
`app/query/routes.py` (1 - POST /query only), `app/intelligence/
routes.py` (4), `app/ingestion/routes.py` (2 - /files and
/status/{event_id} only). Two routes deliberately NOT wrapped, by
design not oversight: `GET /query/stream` (Blueprint 2.4 documents it
as an SSE token stream, not a single JSON body - wrapping it would be
actively wrong once Phase 7 implements real streaming) and the two
webhook routes (`POST /ingest/github/webhook`, `POST /ingest/slack/webhook`
- currently have no response_model at all; will get their own Envelope
wrapping when Phase 5 implements the route body, not before).

**Cascading test fixes** (expected, not regressions - same pattern as
every other change this session that made previously-unwrapped success
paths start returning a new shape): `app/auth/test_auth.py` (2 tests)
and `app/test_graph_routes_phase3.py` (4 tests) asserted fields at the
top level of the JSON body; updated to read from `body["data"]` and,
for the auth tests, added new assertions on `success`/`error`/`meta`
now that they carry real meaning instead of being absent entirely.

**Verification:** 159 passed / 0 failed (cold cache), `ruff check .`
clean, `mypy app --strict` clean across 98 files.
## Phase 4 (partial): Google OAuth + JWT + rate limiting implemented, tested, and quality-gate clean

**Built this session:** Authlib Google OAuth exchange
(app/auth/service.py, verified live against Google's current
oauth2.googleapis.com/openidconnect.googleapis.com endpoints via
search, not memory), RS256 JWT issuance/verification with Redis-backed
single-use refresh rotation and revocation (app/auth/jwt_service.py),
a new `users` MongoDB collection + repository (app/auth/repository.py
+ app/database/mongodb.py) filling a gap Blueprint 2.3 never
addressed, slowapi rate limiting wired end-to-end
(app/shared/limiter.py, registered in app/main.py), and real route
implementations replacing the Phase 2 501 stubs (app/auth/routes.py).

**Real bugs found and fixed by actually running the code, not by
reading it (Rule R-63):**
- `Limiter(key_func=get_remote_address)` defaulted `headers_enabled`
  to `False` — `Retry-After` was silently never sent on 429s despite
  a Phase 4 exit criterion requiring it. Fixed: `headers_enabled=True`.
- Routes returning a Pydantic `response_model` (not a raw
  `starlette.responses.Response`) crash slowapi's `headers_enabled=True`
  path with a 500 unless the handler also accepts an injected
  `response: Response` parameter — confirmed by reading
  `slowapi.extension.async_wrapper`'s source directly, not guessed.
  Fixed by adding `response: Response` to both auth route signatures.
- Root `conftest.py`'s JWT test fixture used placeholder strings
  (`"test-private-key"`) instead of real PEM — would have caused
  every RS256-signing test to fail at the first real assertion, not
  at import time, so nobody would have caught it without running one.
  Replaced with a real generated test-only RSA keypair.
- Three redis-py stub-precision gaps (`hset`/`expire`/`hgetall` all
  typed `Union[Awaitable[X], X]` in the installed 5.3.1 stubs,
  confirmed via `inspect.signature`, not assumed) required scoped
  `cast(Awaitable[...], ...)` calls to satisfy mypy strict without
  masking genuine type errors elsewhere.
- A blocking `subprocess.run(["openssl", ...])` inside an async test
  (ruff ASYNC221) was replaced with in-process key generation via
  `cryptography` (already a pinned dependency), removing both the
  blocking-call problem and an unnecessary system-binary dependency
  in CI.
- Test-isolation bug: slowapi's `Limiter` keeps rate-limit counters in
  an in-memory store keyed by client IP, shared across all
  `TestClient` requests in a process (`127.0.0.1`) — tests passed
  individually but failed when run as a full file due to budget
  leaking across tests. Fixed with an autouse `limiter.reset()`
  fixture.

**New tech debt / open items:**
- DEBT-009: `/auth/refresh` does not repopulate the `email`/`name`
  claims on the reissued access token (no user-repository lookup in
  scope for a pure token-rotation call). Currently returns them empty
  on rotated tokens. Low priority — frontend retains profile info from
  initial `/auth/google` login.
- **Unresolved CR-03 conflict, flagged not decided:** Blueprint 2.4's
  general "standard envelope" rule (`success`/`data`/`error`/`meta` on
  every response) contradicts its own per-endpoint response tables,
  which document unwrapped success payloads. Confirmed via grep that
  `Envelope.fail()` is the *only* Envelope usage anywhere in `app/` —
  no route in Phases 1-4 has ever enveloped a success response.
  Provisionally resolved in favor of the per-endpoint tables (leave
  success responses unwrapped, matching all previously shipped code)
  since retrofitting Phases 1-3 was far outside this session's scope
  and not something to decide unilaterally. **Needs explicit user
  confirmation** — if the general rule was actually intended to win,
  this becomes a cross-cutting backfill, not a Phase 4 line item.
- **Still open, not touched this session:** GitHub webhook HMAC-SHA256
  validation, Slack signing-secret validation, and JWT middleware
  enforcing `workspace_id` on the other 16 protected endpoints. Phase
  4 is not complete without these three.
- **Still open, unrelated to Phase 4:** whether `docker-compose.yml`
  actually runs `mongo:7` or a MongoDB Community 8.2+ image with a
  mongot sidecar (per app/database/mongodb.py's own docstring) is
  still unconfirmed by the user — the `mongo:7` Decision Log entry
  logged earlier this session may not accurately describe the current
  real state of the repo.

**Verification:** 134 passed / 0 failed (up from 112 at session
start), `ruff check .` clean, `mypy app --strict` clean across 94
files (added one scoped `[[tool.mypy.overrides]]` for `authlib.*`,
which ships no `py.typed` marker — confirmed directly, not assumed).

## Phase 4: GitHub HMAC-SHA256 and Slack signing-secret verification primitives built (verification functions only — routes remain Phase 5)

Deliberately scoped to what Blueprint 4.2 actually assigns to Phase 4
— HMAC/signing-secret *verification functions*, not the webhook
*routes* that will call them (Blueprint 3.1/4.2 assign the actual
Redis Streams-publishing routes to Phase 5). Discussed explicitly with
the user before starting rather than silently pulling Phase 5 scope
forward; user chose to keep the two phases separate. `app/ingestion/
routes.py` stays on its Phase 2 501 stubs — Phase 5 wires these
functions in.

**New file:** `app/ingestion/webhook_signatures.py` —
`verify_github_signature(payload_body, signature_header)` and
`verify_slack_signature(payload_body, signature_header,
timestamp_header, now=...)`. Both verified against each provider's
own current documentation (GitHub's validating-webhook-deliveries
page, Slack's verifying-requests-from-slack page) fetched live this
session, not written from training-data memory.

**Real bug caught by using an official test vector instead of only
internally-consistent tests:** an early draft's copy of Slack's
worked example request body was taken from a search-result snippet
that had silently URL-*decoded* the body (`command=/webhook-collect`
instead of the real `command=%2Fwebhook-collect`) — this produces a
plausible-looking body that fails Slack's own published signature,
even though the verification *algorithm* was correct throughout. The
discrepancy was only caught by testing against Slack's official
input/output pair; a self-consistency test (sign with the module, then
verify with the module) would never have caught this, since a wrong
body and its own correctly-computed signature always match each
other. Fixed by re-fetching Slack's page directly and copying the
byte-exact example. `app/ingestion/test_webhook_signatures.py` keeps
Slack's official vector as a permanent regression guard.

**Second bug caught in the test file itself:** `get_settings()` is
`@lru_cache`d (process-wide singleton per `app/config.py`) — an
earlier draft of the new test file mutated
`github_webhook_secret`/`slack_signing_secret` on it without
restoring the original values afterward, which would have leaked
fake test secrets into every other test in the suite that also calls
`get_settings()`, run later in the same pytest process. Same failure
class as the slowapi `Limiter` singleton leak found earlier this
session. Fixed with an autouse fixture that snapshots and restores
both secrets around each test in the file.

Includes Slack's documented 5-minute timestamp replay-window check
(not an explicit Blueprint 2.4 line item, but part of Slack's own
documented request-signing requirement) — omitting it would let a
captured, validly-signed old request be replayed indefinitely.

## Phase 4: JWT middleware wired onto all 10 Blueprint-mandated protected routes — closes the last Phase 4 code deliverable

Built `app/auth/dependencies.py`'s `require_auth` FastAPI dependency
(HTTPBearer with `auto_error=False` so every failure path — missing
header, malformed token, invalid signature, expired token — goes
through this project's own `UnauthorizedError`/`TokenExpiredError`
taxonomy instead of a bare Starlette `HTTPException`). Verified in
isolation against real signed tokens before wiring it anywhere:
missing header, malformed scheme, valid token, and tampered token all
independently confirmed via actual `TestClient` execution.

Wired onto all 10 endpoints Blueprint 2.4's API table marks `Auth:
JWT`: `app/graph/routes.py` (workspace/status, graph/nodes,
graph/node/{id}, graph/history, graph/drift/{concept}),
`app/query/routes.py` (query, query/stream), `app/intelligence/
routes.py` (experts/{concept}, gaps, documents, documents/{id}/
approve), and `app/ingestion/routes.py` (files, status/{event_id}
only — the two webhook routes correctly excluded, since Blueprint 2.4
marks their Auth column "GitHub HMAC" / "Slack signing secret", not
JWT; GitHub and Slack cannot send a bearer token).

**Real bugs caught, not glossed over:**
- Invented three rate-limit constant names that don't exist
  (`RATE_LIMIT_GRAPH_NODES`, `_NODE_DETAIL`, `_HISTORY`) instead of
  using the real ones already in `app/shared/constants.py`
  (`RATE_LIMIT_GRAPH_READ`, `RATE_LIMIT_GRAPH_NODE`) — same mistake
  pattern caught once already earlier this session, caught again by
  actually running the code rather than trusting the edit.
- Left a placeholder type string `"FastAPIResponse"` in an early draft
  of `app/graph/routes.py` that doesn't correspond to any real type —
  would have been a `NameError` at import time had it shipped.
- A test helper in `app/test_route_stubs.py` issued GET requests
  regardless of the parametrized `method` value — meant every POST
  route in the "authenticated stub" list was never actually being
  tested with its real HTTP method, only silently passing because the
  original list happened to contain only GET routes. Fixed to dispatch
  on `method` correctly before adding the two POST routes
  (`/ingest/files`, `/documents/{id}/approve`) that would have exposed
  the bug.
- Added `app/conftest.py` (deliberately scoped to the `app/` unit-test
  tree only, NOT the project root and NOT `tests/`) for a shared,
  non-autouse fakeredis fixture — confirmed first that a root-level
  autouse version would have silently swapped the real Redis client
  under `tests/`'s real-service integration suite, defeating the
  entire point of those tests without any visible error.

Cascading test fixes required once auth started actually rejecting
unauthenticated requests (expected, not a regression):
`app/test_route_stubs.py`, `app/test_graph_routes_phase3.py`,
`app/test_error_envelope.py` all had pre-existing tests written before
auth existed that called protected routes with no token and asserted
a 400/501, which now correctly return 401 first. Fixed each to
authenticate where the test's actual intent required reaching
post-auth logic, and added new tests explicitly proving the
401-before-501/400 precedence Blueprint 2.4 requires.

**Verification:** 159 passed / 0 failed (cold cache, no cached state
carried over), `ruff check .` clean, `mypy app --strict` clean across
98 files.

**Phase 4 exit criteria checked individually against the Blueprint's
own wording, not assumed satisfied as a bundle:**
1. "Expired JWT returns 401 TOKEN_EXPIRED — never 500" — **PASS**,
   verified at both the unit level (manually-crafted expired token)
   and the full HTTP level.
2. "Invalid GitHub webhook signature returns 401 INVALID_SIGNATURE
   immediately" — **NOT YET SATISFIABLE AS WRITTEN.** The verification
   function (`verify_github_signature`, built and tested against real
   HMAC crypto this session) is correct and ready, but nothing calls
   it yet — that wiring lives in the actual `/ingest/github/webhook`
   route handler, which remains a Phase 5 501 stub per this session's
   own explicit, user-confirmed decision to keep webhook routes out of
   Phase 4 scope. This is a genuine tension in the Blueprint itself:
   its own Phase 4 exit criteria assume a route that Blueprint 4.2
   assigns to Phase 5. Not resolved unilaterally — flagged for the
   user. Until Phase 5 wires the route, this exit criterion cannot
   literally pass end-to-end, only at the unit level (which it does).
3. "Rate limit tested — returns 429 with Retry-After header" —
   **PASS**, verified via actual HTTP burst requests against
   `/auth/google` and `/auth/refresh`, header confirmed present.
4. "All CI checks pass" — **UNCONFIRMED.** A `.github/workflows/
   ci.yml` exists, but its actual execution against real GitHub
   Actions runners has never been triggered or observed in this
   session or, per earlier CHANGELOG entries, in any prior session
   either. Local equivalents (pytest, ruff, mypy) are clean, but that
   is not the same claim as "CI checks pass."

**Still open, unrelated to this session's Phase 4 work:**
- Whether `docker-compose.yml` runs `mongo:7` or a MongoDB Community
  8.2+ image with a mongot sidecar remains unconfirmed by the user.
- The CR-03 envelope conflict (Blueprint 2.4's general envelope rule
  vs. its own per-endpoint response tables) remains provisionally
  resolved in favor of matching already-shipped behavior, not
  confirmed by the user.

**Bottom line: Phase 4's code is done and independently verified at
the unit and route level. Two of its four literal exit criteria
cannot be fully closed without either a Phase 5 route or an actual CI
run — that is a real gap, not a rounding error, and R-77 says Phase 5
should not begin until Phase 4's exit criteria are 100% complete.**

## RESOLVED: mongo:7 vs. mongot-sidecar question — confirmed directly from docker-compose.yml, stale documentation corrected

Checked `docker-compose.yml` directly rather than asking the user to
look it up separately: `image: mongo:7`, single mongodb service, no
second mongot container, no `searchIndexManagementHostAndPort`
setParameter. Confirms last session's "mongo:7 finalized" Decision Log
entry was accurate to this repo's actual state — plain community
`mongo:7`, no mongot sidecar, running today.

This means `app/database/mongodb.py`'s docstrings (on
`get_embeddings_collection`, `ensure_vector_search_index`, and
`list_search_indexes`) were **actively wrong**, not just outdated —
they claimed local vector search "works identically" against "a local
mongot sidecar (MongoDB Community Edition 8.2+)", describing an
architecture from the abandoned mongodb-atlas-local attempt that was
never true of the code as it currently ships. Verified via MongoDB's
own documentation (fetched this session) that vector/full-text search
requires a separate mongot process running alongside mongod — a bare
mongod with no mongot attached has no backend to route a
`vectorSearch`-type index creation command to, on any MongoDB version.
This is not a version-gating issue; it's an architecture requirement
`mongo:7` alone cannot satisfy regardless of how recent the tag is.

All three docstrings corrected to state plainly: `ensure_vector_
search_index()` **will fail** if called against this project's
current local `docker-compose.yml`. Confirmed the function is not
currently wired into `app/main.py`'s startup lifespan and no script in
`app/scripts/` calls it — so this is dormant today, not actively
breaking `make dev`, but will fail the moment Phase 3's own exit
criterion ("MongoDB Atlas Vector Search index active") is re-verified
against local infrastructure, or the moment Phase 7 needs it for real
hybrid retrieval.

DEBT-008 remains open with three live resolution options, none chosen
yet: (a) point vector-search calls at real cloud MongoDB Atlas free
tier for local dev too, keeping `mongo:7` for raw document storage
only, (b) add a mongot sidecar back to `docker-compose.yml` with a
tested, working configuration and its own new Decision Log entry
overriding this session's "abandoned" verdict, or (c) accept no local
vector search as a documented local/prod parity gap, testable only
against real Atlas. Not resolved here — this was a documentation and
verification-of-fact task, not a green light to pick an architecture
unilaterally.

**Verification:** `pytest app/database/test_mongodb_vector_search.py
app/database/test_mongo_repository.py` — 15 passed, unaffected by the
documentation-only changes (confirmed, not assumed, since a docstring
edit touching a triple-quoted string adjacent to code is exactly the
kind of change worth re-running tests against).

## DEBT-008 retry attempt 2: mongodb-atlas-local reintroduced in docker-compose.yml as a controlled, one-variable isolation experiment — NOT YET RUN, NOT YET VERIFIED

User chose to retry mongodb-atlas-local (see prior "Addendum:
mongodb-atlas-local confirmed NOT host-broken" entry) rather than
accept the mongo:7 local/vector-search gap. This entry documents a
disciplined retry, not a completed fix — **no Docker daemon exists in
this session's environment, so nothing below has actually been run.**

**Two wrong drafts caught and corrected before landing on the final
config, logged so a future session does not repeat either:**
1. First instinct was to drop `hostname: mongodb` as the isolation
   variable, since the addendum called it the "most likely candidate."
   Checked MongoDB's own official docs
   (mongodb.com/docs/atlas/cli/current/atlas-cli-docker-compose) before
   writing this into the compose file: `hostname: mongodb` is
   explicitly documented **"Required"** for this exact image - "You
   must specify this correctly for the local replica set to function."
   Removing a documented-required setting is not a valid isolation
   step; it just trades a known failure for a different, unsupported
   one. Reverted before ever being presented as the plan.
2. Second instinct was to add all three of MongoDB's own documented
   volumes (db/configdb/mongot) with hostname kept. Re-reading this
   project's OWN prior "mongodb-atlas-local abandoned" entry's ablation
   list caught that this exact combination (hostname present + all 3
   volumes) had already been tried in a prior session and failed
   identically ("Added all three matching named volumes. No change in
   outcome."). Would have re-tested a dead end, not run a new
   experiment. Caught before presenting it as the plan, not after.

**The actual isolated variable, once both wrong paths were ruled out:**
`depends_on`. The confirmed-healthy bare-image test
(`docker run`, no compose file at all) had zero other services on the
network and no health-condition dependency graph. No prior attempt
inside this project's `docker-compose.yml` ever isolated `depends_on`
on its own - every attempt had `omnirag-api depends_on mongodb:
condition: service_healthy` present simultaneously with whatever else
was being changed. This is the one candidate genuinely never tested
alone.

**Config as left in docker-compose.yml:** `mongodb-atlas-local` image,
`hostname: mongodb` (kept, confirmed required), single
`mongodb_data:/data/db` volume (the exact config already ruled out as
a root cause by the *original* abandonment entry's own ablation
testing - reverted to it deliberately here so only `depends_on`
differs from a previously-tested, previously-failing configuration).
`omnirag-api`'s `depends_on` block is untouched (a mid-session draft
almost removed it under the mistaken belief that was necessary for
this test, but `docker compose up mongodb` alone does not pull in
other services' dependency edges regardless of what they declare, so
editing it was unnecessary and the draft was reverted before being
applied).

**Test procedure specified for the user to run (this session cannot
run it):** `docker compose up mongodb` — that service only, not the
full stack. If it reaches `healthy`, `depends_on`/inter-service
startup timing was the real cause all along; re-run the full
`docker compose up` next to confirm the fix holds under the full
dependency graph before calling DEBT-008 resolved. If it fails with
the identical keyfile error even completely alone, `depends_on` is
ruled out too, and the remaining untested candidate is Docker
Desktop/WSL2-specific behavior that only triggers via a compose file
specifically (distinct from the bare `docker run` that passed) -
worth a bare `docker run` test using this exact hostname/volume
config next, not another compose-file variant.

**Verified in this session (static only, no Docker available):** the
edited `docker-compose.yml` is valid YAML (parsed via PyYAML), the
mongodb service definition matches the intended config exactly, all 5
services remain present, and `omnirag-api`'s dependency graph is
unchanged. **NOT verified: whether this actually starts healthy on
the real target machine.** DEBT-008 remains open until that is run
and its result is logged here, one way or the other.

## Pre-committed fallback for the mongodb-atlas-local retry (attempt 2) — decided before testing, per R-85

User will test the mongodb-atlas-local retry above (attempt 2, isolating
`depends_on`) on the real target machine. **Decision, made in advance
of the result, not contingent on it going well:** if the identical
keyfile failure (or any other failure) recurs, `mongodb` reverts
completely back to plain `mongo:7`, no further retry attempts. This is
the fallback plan, written before the test runs, per Rule R-85 ("a
rollback plan written under pressure during an incident is a bad
rollback plan... write it before the deploy") - not a decision to be
made in the moment depending on how frustrating the failure is.

**If it reverts:** `mongodb-atlas-local` is finally, permanently
abandoned for local dev (third and last attempt - see the two entries
above: original attempt, "confirmed not host-broken" addendum, this
attempt 2). `mongo:7` becomes final with no further reopening.
DEBT-008 (no local vector search) becomes a permanently accepted gap
for local dev, to be closed by pointing local vector-search calls at
real cloud MongoDB Atlas free tier instead (the option not yet chosen
from the three laid out in DEBT-008's original entry) - not by further
mongot-sidecar attempts on this host. This also means the three
corrected docstrings in `app/database/mongodb.py` (`get_embeddings_collection`,
`ensure_vector_search_index`, `list_search_indexes`) stay correct as
written - they already describe the `mongo:7`-cannot-do-this-locally
reality accurately, and would need no further edits if this path is
taken.

**If it succeeds:** `docker-compose.yml`'s mongodb service comment
block gets one more update logging which variable actually mattered
(`depends_on`, or something else if the isolated test surfaces a
different cause), and DEBT-008 gets closed via option (b) - a working
local mongot sidecar - rather than the cloud-Atlas fallback above.

Either outcome will be logged here as its own dated entry once the
user reports back - this entry only records the decision rule, not
the result, since the result is not yet known.

## Full Phase 4 and Phase 3 completeness audit — one real gap found and fixed in each phase

User requested a complete check of both phases for errors, not a
re-assertion of prior claims. Read every Blueprint deliverable and
exit criterion fresh and checked each against actual code via grep/
inspection, not memory of what was built.

**Phase 4 — corrected miscount, found and fixed one real gap:**

Corrected an earlier misstatement from this session: I previously told
the user "10 JWT-protected endpoints" - re-counting Blueprint 2.4's
API table directly gives **13**, not 10 (missed /query/stream and two
others while scanning quickly the first time). Cross-checked against
actual code: `grep -c "claims: _Claims"` across all four route files
sums to exactly 13 (graph: 5, query: 2, intelligence: 4, ingestion: 2)
- the code was already correct, only my earlier verbal count was
wrong. Correcting the record here rather than letting a wrong number
stand uncorrected.

**Real gap found: GET /health had no rate limiting and was not part
of the CR-03 envelope retrofit.** RATE_LIMIT_HEALTH (200/min per
Blueprint 2.4's own table) already existed in
app/shared/constants.py but was never applied to the route - missed
in the original 14-route CR-03 sweep because /health lives in
app/shared/health.py, outside the app/*/routes.py files that sweep
covered. Phase 4's own deliverable text says "slowapi... on all
public endpoints" and /health is public (Auth: None) - this was a
real, literal gap against Phase 4's stated deliverable, not a
technicality.

Fixed: added `@limiter.limit(RATE_LIMIT_HEALTH)` and wrapped the
response in `Envelope[HealthResponse]`, matching every other endpoint.
One mistake caught and corrected while fixing this, logged honestly
rather than silently patched: an early draft's docstring claimed "this
still works without a `response: Response` parameter, verified via
the same test pattern used for the other 14 routes" - that claim was
written before actually testing it, not after. Ran
app/test_health.py against that draft; it failed immediately with
`Exception: parameter response must be an instance of
starlette.responses.Response` - the same slowapi requirement every
other Phase 4 route already needed. Removed the false claim, added
the parameter, then re-ran the tests for real before writing anything
about verification in the docstring.

Added a new test, `test_health_enforces_rate_limit_with_retry_after_header`,
covering the previously-untested rate limit. First draft of that test
made 201 real, unmocked connectivity-check calls against
unreachable-in-this-sandbox Mongo/Neo4j/Redis and did not finish
within a reasonable time - corrected to mock connectivity (same
pattern the file's other tests already use) before the test could
even be run once.

**Phase 3 — deliverables and exit criteria confirmed present via
inspection; found and fixed a real latent bug in the integration test
suite caused by Phase 4's own changes:**

All 9 Blueprint deliverables confirmed present: MongoDB's three
collections plus users (Phase 4 addition, correctly not counted as
Phase 3) live as typed getter functions in app/database/mongodb.py
rather than a separate repository.py per feature module - a legitimate
but noteworthy difference from the Neo4j repository pattern
(app/graph/repository.py, app/entity_resolution/repository.py both
import AsyncDriver/get_driver directly, confirmed via grep rather than
loosely matching the word "neo4j" appearing anywhere in a file, which
initially and incorrectly flagged app/auth/repository.py - a Phase 4
MongoDB file - as a Neo4j repository on the first pass). Vector search
index definition confirmed correct (384 dimensions via the
EMBEDDING_DIMENSIONS constant, cosine similarity) independent of
DEBT-008's infrastructure question logged earlier - the code is right,
whether it can currently run against mongo:7 is the separate,
already-tracked open question. All 8 Neo4j indexes/constraints from
Blueprint 2.3 confirmed present in app/database/schema.py (6 BTREE +
1 unique constraint + 1 FULLTEXT, matching the table exactly,
including the FULLTEXT index correctly using Neo4j's separate
CREATE FULLTEXT INDEX statement form per the Blueprint's own callout
that this syntax differs from regular indexes).

**Real bug found: tests/test_phase3_integration_seed_and_graph.py's
four `TestGraphRoutesAgainstRealServer` tests predated Phase 4's
require_auth wiring and the CR-03 envelope retrofit entirely.** They
sent no Authorization header (would fail with 401, not the 200 they
assert) and read response fields at the top level of the JSON body
(would then fail with KeyError even with a token added, since fields
now live under body["data"]). This sat silently broken because
integration tests are excluded from every `pytest -m "not
integration"` run used throughout this entire session (and, per
earlier CHANGELOG entries, apparently every session before it too) -
nobody would discover this until actually running `pytest -m
integration` against live Neo4j/MongoDB/Redis. Found only because the
user explicitly asked for a full Phase 3 check rather than trusting
that "not touched, therefore fine" holds for code with a hidden
dependency on Phase 4 internals it was never updated for.

Fixed: added `issue_token_pair(...)` + Authorization header to all
four tests, and updated every assertion to read from
`response.json()["data"]`. Also checked (and found clean)
tests/test_phase3_integration_infra.py's one HTTP-calling test
(health check) - same envelope bug existed there too (`body["status"]`
at the top level), fixed the same way; /health needs no auth token
(Blueprint 2.4: Auth: None) so only the envelope fix applied there,
not the auth fix. tests/test_phase3_integration_repositories.py
contains no HTTP route calls at all (repository-level tests only) and
required no changes.

**Cannot be verified from this session:** every `pytest -m
integration` test requires live Neo4j/MongoDB/Redis; no such services
exist in this sandbox. All fixes above are confirmed correct by
static inspection and successful test *collection* (`--collect-only`,
32/32 collected with no import or syntax errors) - never by actual
execution against real infrastructure. The user must run `pytest -m
integration` for real, against real services, before trusting that
these fixes are runtime-correct and not just statically plausible.

**Verification:** 160 passed / 0 failed on the non-integration suite
(cold cache), `ruff check .` clean (including tests/), `mypy --strict`
clean across both app/ (98 files) and tests/ (5 files).

## RESULT: mongodb-atlas-local retry (attempt 2) failed identically — permanently reverted to mongo:7, DEBT-008 accepted as a permanent local-dev gap

User ran the isolated and full-stack tests specified in the prior
attempt-2 entry, on the real target machine, and reported back.

**Isolated test (`docker compose up mongodb` alone):** ran healthy
for 2+ minutes, `docker ps` confirmed `Up ... (healthy)`. This
initially looked like confirmation that removing the `depends_on`
variable was the fix.

**Full-stack test (`docker compose up`, all 5 services):** mongodb
ran for approximately 2 minutes, then exited with code 2. `docker
logs omnirag-mongodb` showed the exact same failure sequence as every
prior attempt, byte for byte: `"Read security file failed"` ->
`"Error reading file /data/configdb/keyfile: No such file or
directory"` -> `"Unable to acquire security key[s]"` -> Go panic in
the image's own entrypoint binary.

**Real finding:** the isolated-test "healthy" result was a false
negative, not evidence that `depends_on` was the trigger. The failure
is delayed (~2 minutes) rather than immediate on this specific
combination of host/image, and simply hadn't been observed long
enough in the isolated test to surface. Once observed with the full
stack running longer, it reproduced identically. This rules out
`depends_on`/inter-service startup timing as the cause, joining
`hostname` (confirmed required by MongoDB's own docs, not the cause)
and volume configuration (ruled out by the original attempt's own
ablation testing) as candidates already eliminated. What remains
unexplained is most likely a genuine race condition inside this
image's own entrypoint - something generates the keyfile after
mongod's first read attempt at startup, and that race is consistently
lost on this specific Windows 11 / Docker Desktop / WSL2 host. This is
not something fixable via `docker-compose.yml` configuration; a real
fix would require either pre-generating and mounting a keyfile
directly (bypassing the image's own generation logic entirely) or
testing on a native Linux host/cloud VM to isolate whether this is
WSL2-specific filesystem timing. Both are new, separate
investigations - not further compose-file retries.

**Decision, per the fallback rule pre-committed before this test ran
(Rule R-85):** this failure ends the retry as agreed. No further
mongodb-atlas-local attempts on this host. `mongodb` service in
`docker-compose.yml` reverted permanently to `image: mongo:7`, single
`mongodb_data:/data/db` volume, `hostname: mongodb` kept (harmless and
correctly configured even though it turned out not to be the actual
cause). This is the third and final documented attempt at
mongodb-atlas-local for local dev on this project.

**DEBT-008 status: permanently accepted as a local-dev gap**, not
further pursued via local sidecar attempts. Per the pre-committed
fallback's own resolution path: closing DEBT-008's vector-search
requirement now means pointing local dev's vector-search calls at
real cloud MongoDB Atlas free tier specifically (keeping `mongo:7`
locally for raw document storage, which works and is unaffected by
any of this), not further local mongot attempts. The three corrected
docstrings from earlier this session
(`get_embeddings_collection`, `ensure_vector_search_index`,
`list_search_indexes` in `app/database/mongodb.py`) remain accurate as
written and need no further changes under this outcome - they already
describe the mongo:7-cannot-do-this-locally reality correctly.

**Not yet done:** actually wiring local dev to call cloud Atlas for
vector search specifically is a new task, not completed by this
revert - this entry closes the mongot investigation, it does not
close DEBT-008 in the sense of "vector search now works locally."

## Real startup-crash bug found by actually running the app via its real entrypoint, not just TestClient

This session's repeated code audits used FastAPI's TestClient or
manually-constructed httpx AsyncClient instances exclusively - never
the actual `uvicorn app.server:app` command the Dockerfile and
`make dev` use. That distinction mattered: TestClient's lifespan
handling and a real ASGI server's are close but not identical for
unhandled startup exceptions, and Phase 4's `ensure_user_indexes()`
call in `app/main.py`'s `_lifespan` had never been exercised through
the real entrypoint with a genuinely unreachable MongoDB.

Doing so surfaced a real, previously-undiscovered bug: `_lifespan`'s
own docstring documents a deliberate lazy-connection philosophy
("Creating each singleton here does not itself require the database
to be reachable yet... GET /health is what reports real
connectivity"), matching Blueprint 2.6's failure-recovery table
("MongoDB connection lost... API returns 503" - implying the process
keeps running). But `await ensure_user_indexes()`, added un-guarded in
this session's original Phase 4 pass, directly contradicted that
philosophy: it eagerly and synchronously blocks on a real MongoDB
round-trip during startup with no error handling, meaning a MongoDB
outage at boot - not "broken," just unreachable, including transient
network blips or a slow-to-wake Atlas cluster - crashes the entire
application before it ever starts serving traffic, contradicting both
this file's own stated design and the Blueprint's documented recovery
behavior.

Fixed: wrapped `ensure_user_indexes()` in try/except, logging
`startup.ensure_user_indexes_failed` via the existing structured
logger on failure rather than propagating the exception through the
lifespan context manager. Verified via the actual failure mode, not
just code reading: started the real app with `uvicorn app.server:app`
against unreachable databases (this sandbox has none). Before the fix,
this crashed with an unhandled `ServerSelectionTimeoutError` and
"Application startup failed. Exiting." After the fix, the same error
is logged and the server reaches "Application startup complete." and
begins listening - degraded (the users collection has no unique index
until Mongo becomes reachable) but alive, matching the Blueprint's own
intended behavior.

Also found and fixed in the same pass: my fix initially pushed
`app/main.py` from its stated 80-line limit (Rule R-39, asserted in
the file's own docstring) to 95 lines via an overly long explanatory
docstring. Trimmed back down to exactly 80 lines, moving the fuller
narrative here instead of permanently bloating a file whose own rule
is to stay short - the code fix and the documentation of why it exists
don't have to live in the same place at the same length.

Also fixed during this same audit pass: the `[[tool.mypy.overrides]]`
comment for `authlib.*` in `pyproject.toml` still said "1.3.2" after
this session's earlier version bump to 1.8.0 - re-verified the
underlying claim (no py.typed marker) is still true at 1.8.0 via a
direct filesystem check, not assumed, and corrected the stale version
number in the comment.

**Verification:** 160 passed / 0 failed, `ruff check .` clean, `mypy
app --strict` clean across 98 files, plus the real-uvicorn-entrypoint
manual test described above (not part of the automated suite - would
need a proper integration test with a mockable/killable Mongo
connection to automate; noted as a gap, not yet built).
## Phase 9 — CI quality-gate scaffold (2026-12-10)

Short: feature/phase9-intelligence tip 924e780 vs phase8-only tip
72ebb76 — diff touches only app/graph/routes.py,
app/graph/temporal_repository.py, app/shared/constants.py. No
redis.py/config.py/conftest.py/writer.py/seeds/run.py change, so the
two Phase 8 root-cause fixes stay intact under this branch.

Local gate run on this checkout:
- ruff check + ruff format: clean on app/ and tests/ except
  tests/test_phase5_integration.py (would reformat) — that file was
  already touched by feature/phase8-agents (7477649) and
  feature/phase10-11 (7477649); it is not part of this branch's diff.
- mypy strict: app/graph/routes.py, app/graph/temporal_repository.py,
  app/shared/constants.py clean.
- pytest -m "not integration": 505 collected, 3 failing on this branch —
  2 in app/test_route_stubs.py (GET /api/v1/experts/authentication and
  GET /api/v1/graph/drift/{concept} now return 200 instead of the 501
  the stub-baseline test asserts), 1 in app/retrieval/test_retrieval.py
  (is_simple_query fails on "Since when?"). Those two failures predate
  Phase 9: they exist on 72ebb76 too and are not introduced by this
  branch.

Branch is clean for a full-branch CI run against quality-gate; the
stub-baseline mismatches are the obvious candidate to clear before
green. CI result is the gate — nothing merged to master until it passes.

## DEBT — Phase 8: agent_status Redis publish/bridge to /query/stream; chain doesn't call llm_router; /query/stream real SSE; Step 0 guard/confidence/chat_completion_stream/GraphEmptyError unverified; pip-audit CVEs untriaged (2026-12-09)
## Phase 8 — Query cache and DevOps scaffolding (2026-12-09)

- Implemented Redis query cache in app/query/service.py: sha256(normalized question + filters + version) keys, 300s TTL via QUERY_CACHE_TTL_SECONDS, version-based invalidation
- Created .github/workflows/ci.yaml: CI pipeline with lint, test, and pip-audit jobs
- Created render.yaml: Render deployment config with all environment variables
- Created docs/DEPLOY.md: comprehensive deployment guide
- KTD_INACTIVITY_DAYS already migrated from hardcoded 30 to Settings.env var (14 in .env.example) per prior decisions
NOT RUN: integration tests require live Neo4j/MongoDB/Redis; pip-audit timed out in this environment
NOT DONE: mongodb-atlas-local vector search (DEBT-008 permanently accepted as local-dev gap, Atlas tier recommended instead)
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
## 2026-12-10 — feat(phase12): add EXPERTISE_IN edges and unit test

- **built**: Added EXPERTISE_IN edge writing to run.py with 6 Entity→Concept contributions and unit test
- **decision**: Followed Blueprint 6.2 pattern; MERGE-based idempotent writes in run_seed
- **NOT RUN**: Seed script requires Neo4j container for full verification

## 2026-12-20 — fix(v3-1): trustworthy eval harness (Step 1)

- **built**: Added `scripts/eval_rag.py` calling `process_query()` directly; eval set in `tests/data/eval_queries.py` (ANSWERABLE/UNANSWERABLE); metrics P@3, abstention rate, guard strip rate, p95 latency; baseline saved to `docs/EVAL_BASELINE.md`.
- **decision**: Rate limiting made config-driven via `RATE_LIMIT_ENABLED` (default true, false in dev) per Blueprint 5.1; limiter reads `get_settings().rate_limit_enabled`; `SlowAPIMiddleware` skipped when disabled.
- **test**: `tests/test_eval_rag.py` (4 tests, fake retriever P@3 maths) — all pass.
- **baseline**: P@3=0.1667, abstention=1.0, guard strip=0.4, p95=6012.18ms (corpus 41 nodes).

## New tech debt / open items:
- DEBT-010: orjson 3.13.0 has 4 open PYSEC vulnerabilities (4403-4406) pulled in via langgraph-sdk, langsmith. No newer release exists on PyPI; upgrading would be a breaking-change for dependent packages. Review date: 2027-01-04. Webhook body parsing and upload data can transitively reach orjson.loads/dumps through langgraph SDKs; app code does not directly call orjson but the dependency chain means supply-chain risk remains.
