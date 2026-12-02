# Convenience wrappers (optional: every command is also documented in README.md)
.PHONY: up down reset logs ps test test-local chaos openapi

up:        ## start the whole stack
	@test -f minio.license || (echo "ERROR: minio.license missing - see README step 2" && exit 1)
	docker compose up --build -d

down:
	docker compose down

reset:     ## stop and delete ALL data (volumes)
	docker compose down -v

logs:
	docker compose logs -f app nginx

ps:
	docker compose ps

test:      ## unit + integration + concurrency tests inside Docker (no local Python needed)
	docker compose --profile test run --rm --build tests

test-local: ## same tests with a local venv + Postgres on localhost:5432
	pytest --cov=app --cov-report=term-missing --cov-fail-under=85

chaos:     ## fault injection against the running stack (needs `make up` and a local venv)
	E2E=1 pytest tests/e2e -v

openapi:   ## regenerate docs/openapi.json
	python -c "import json; from app.main import app; json.dump(app.openapi(), open('docs/openapi.json','w'), indent=2)"
