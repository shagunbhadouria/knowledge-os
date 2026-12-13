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

- [ ] `extract_concepts()` in `graph/writer.py` still returns only repo or channel. File uploads return nothing (`file_name` vs `filename`). Extract topics from the content with `shared/llm_client.py`, with a rule-based fallback for when the model is unavailable.
  - Test: GitHub, Slack and file events saying "we moved authentication to JWT" each create the concepts `authentication` and `JWT`.
- [ ] Only Concept nodes are embedded. Embed Decision statements and Source content too.
- [ ] `privacy_level` is still hardcoded to `internal_knowledge` in `write_event`. Pass the classified level through.
- [ ] Step 0 passes without real concepts. Add an assertion that a `MongoDB` Concept node exists, linked to the ingested Source.

## Group 2: agents (reported done, mostly not)

- [ ] `lookup_decision_by_keywords` has hardcoded decision ids and keywords (`postgresql`, `mongodb`) and imports `app.database.neo4j_repo`, which does not exist. The error is swallowed. Search real Decision nodes in Neo4j.
  - Test: seed a decision about an unrelated topic (for example JWT) and get that one back.
- [ ] `_traverse_temporal` still returns `concept_temp_1` and `concept_temp_2`. Query Neo4j.
- [ ] The expertise path calls `find_expert` with no repository, so it always returns nothing.
- [ ] LangGraph never runs. No `.compile()` or `.ainvoke()` exists. Use the compiled graph and delete the hand-written chain.
- [ ] Specialist output must reach the final answer.
- [ ] The LLM does not choose tools. Implement it, or log it in CHANGELOG as deferred. Do not call it done.

## Group 3: broken features

- [ ] `/graph/drift/{concept}` still fails: `temporal_repository.drift_at_timestamp` validates the concept name as a node label.
  - Test against real Neo4j with two states of one concept.
- [ ] "Who knows…" and "Who owns…" are still classified FACTUAL. `retrieval/classifier.py` uses `\b` in non-raw strings.
- [ ] Graph view draws no connections (`links: []`). Return relationships from the API and draw them.
- [ ] Google sign-in redirects to Google but nothing handles the returned `code`. Exchange it with `POST /auth/google` and check the redirect URI matches.

## Group 4: security and reliability

- [ ] Any Google account can sign in and read everything. Add an email or domain allowlist.
- [ ] Document approval: the top-3 contributor check is `pass`. Enforce it, mapping the user to an Entity, and decide what happens when there is no match.
- [ ] With Ollama down, sensitive text that keywords miss is sent to the NVIDIA API. Choose: exclude, or skip external calls for that event. Log the choice.
- [ ] The stream consumer does not catch MongoDB errors, so one can end ingestion until restart.

## Group 5: code quality (last)

- [ ] 24 functions exceed 50 lines, not zero. Worst: `approve_document` (121), `run_seed` (106), `_check_choice` (95), `process_raw_event` (81).
- [ ] 12 non-test files exceed 300 lines. Worst: `write_repository.py` (554), `writer.py` (469), `graph/repository.py` (435).

## Before merging

- [ ] Run the app on your machine: push one real commit or upload one file, ask about it, and check the answer quotes it.
- [ ] Confirm both NVIDIA model ids in `.env` answer a real request.
