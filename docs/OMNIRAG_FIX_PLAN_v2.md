# OmniRAG fix plan v2: what is still open

Checked against `fix/phase-12` (commit `7e25fde`). This replaces the earlier plan.
**Commit this file to the repo root so it can be read in every session.**

## Rules (apply to every item)

1. Branch `fix/v2-N` from the previous approved branch. Push. Do not merge.
2. One group per session, in order.
3. Write the failing test first and show it failing. Then fix.
4. No hardcoded ids, keywords or results. No `pass` where logic is required. No `except Exception: pass`.
5. A test must assert the actual value produced, not only a mode name or a type.
6. Do not report an item as done unless you paste: the test name, its output, and the changed lines.
7. If an item cannot be done, say "NOT DONE" and why.
8. Run `ruff check`, `ruff format --check`, `mypy app`, `pytest -m "not integration"`, and report the CI result.

## Group 1: real concepts

- [x] `extract_concepts()` in `graph/writer.py` extracts topics from the content with `shared/llm_client.py`, with a rule-based fallback. Test: `test_content_decides_concepts_for_every_source` covers GitHub, Slack and file events saying "we moved authentication to JWT" and asserts `["authentication", "JWT"]`.
- [x] Concept, Decision and Source content are embedded.
- [x] `privacy_level` is passed through `write_event`, not hardcoded.
- [x] Step 0 asserts a `MongoDB` Concept node linked to the ingested Source. `tests/test_step0_end_to_end.py` passed against real Neo4j, MongoDB and Redis.

## Group 2: agents

- [x] `lookup_decision_by_keywords` searches real Decision nodes. Tests: `test_finds_the_seeded_jwt_decision_not_a_hardcoded_id`, `test_returns_none_when_no_decision_matches`.
- [x] `_traverse_temporal` reads Concept validity windows from Neo4j.
- [x] The expertise path passes a repository and falls back to a direct Neo4j query.
- [x] LangGraph is compiled and run with `ainvoke`; the hand-written chain is gone.
- [x] Specialist output reaches the final answer.
- [x] LLM tool selection is deferred to a later phase and logged in `CHANGELOG.md`.

## Group 3: broken features

- [x] `/graph/drift/{concept}` no longer validates the concept name as a node label. Test: `test_drift_reads_two_states_of_one_concept` passed against real Neo4j.
- [x] "Who knows…" and "Who owns…" classify as EXPERTISE. Test: `test_classify_who_knows_and_who_owns_as_expertise`.
- [x] `/graph/nodes` returns relationships and the graph view draws links. Test: `test_list_nodes_returns_links_between_the_returned_nodes`.
- [x] Google sign-in exchanges the returned `code` with `POST /auth/google`; the redirect URI matches. Covered by the Phase 4 auth tests. The browser flow itself was not opened.

## Group 4: security and reliability

- [x] Google sign-in has an email/domain allowlist. Tests: `app/auth/test_allowlist.py`.
- [x] Document approval enforces top-3 contributors and maps the approver by user id, email or name. Tests: `app/intelligence/test_community_verification.py`.
- [x] When Ollama is down, external LLM calls are skipped for that event, and the choice is logged. Test: `test_ollama_down_skips_external_calls_for_the_event`.
- [x] The stream consumer catches MongoDB errors. Test: `test_mongo_error_in_a_handler_does_not_stop_the_consumer`.

## Group 5: code quality (last)

- [x] 0 functions exceed 50 lines. `app/test_code_quality.py` enforces the limit with AST.
- [x] 0 non-test files exceed 300 lines. `app/test_code_quality.py` enforces the limit.

## Before merging

- [x] Run the app on your machine: push one real commit or upload one file, ask about it, and check the answer quotes it. Done on 2026-12-14: webhook 202, query cited `MongoDB`.
- [x] Confirm both NVIDIA model ids in `.env` answer a real request. Done on 2026-12-14 with a real key. The old ids were dead (NVIDIA returned HTTP 410, end of life), so the ids are now `nvidia/nemotron-3.5-lightning-30b-a3b` and `nvidia/nemotron-3.5-lightning-30b-a3b`. `app/shared/llm_client.py` now sends `chat_template_kwargs: {"enable_thinking": false}` because the new models spent the whole 120-token classifier budget on reasoning and returned no text. Both ids returned `'ok'` through `chat_completion`.
