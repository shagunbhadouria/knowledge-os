.PHONY: dev test test-integration eval lint seed migrate build pull-models demo-reset

# Isolated compose projects: no host ports, fixed container names reset, and
# project-scoped volumes in docker-compose.eval.yml.
COMPOSE_EVAL := docker compose -p omnirag-eval -f docker-compose.yml -f docker-compose.eval.yml

dev:
	docker compose up --build

test:
	docker compose run --rm omnirag-api pytest -m "not integration"

test-integration:
	@set -e; \
	trap '$(COMPOSE_EVAL) down -v --remove-orphans >/dev/null 2>&1 || true' EXIT; \
	$(COMPOSE_EVAL) up -d --wait mongodb neo4j redis; \
	$(COMPOSE_EVAL) run --rm --no-deps omnirag-api python -m scripts.provision_test_stack; \
	$(COMPOSE_EVAL) run --rm --no-deps -e OMNIRAG_ALLOW_DESTRUCTIVE_TESTS=1 omnirag-api pytest -m integration

eval:
	@set -e; \
	trap '$(COMPOSE_EVAL) down -v --remove-orphans >/dev/null 2>&1 || true' EXIT; \
	$(COMPOSE_EVAL) up -d --wait mongodb neo4j redis; \
	$(COMPOSE_EVAL) run --rm --no-deps omnirag-api python -m scripts.load_eval_corpus; \
	$(COMPOSE_EVAL) run --rm --no-deps omnirag-api python scripts/eval_rag.py

lint:
	docker compose run --rm omnirag-api ruff check .
	docker compose run --rm omnirag-api ruff format --check .
	docker compose run --rm omnirag-api mypy --strict --explicit-package-bases .

seed:
	docker compose run --rm omnirag-api python -m app.database.seeds

migrate:
	docker compose run --rm omnirag-api python -c \
		"import asyncio; from app.database.schema import apply_schema; from app.database.mongodb import ensure_vector_search_index; from app.database.redis import ensure_streams; \
asyncio.run(apply_schema()); asyncio.run(ensure_vector_search_index()); asyncio.run(ensure_streams())"

build:
	docker build --target production -t omnirag-api:latest .

pull-models:
	docker compose exec ollama ollama pull llama3

# Deletes OmniRAG demo data and reseeds. Refuses unless you pass --yes.
# Use: make demo-reset ARGS=--yes
demo-reset:
	@if [ "$(filter --yes,$(ARGS))" != "--yes" ]; then \
		echo "Refusing: pass the flag, for example 'make demo-reset ARGS=--yes'."; \
		exit 1; \
	fi
	docker compose run --rm -e NODE_ENV=development omnirag-api \
		python scripts/demo_reset.py --yes
