.PHONY: up down migrate test lint openapi gen-client check

up:            ## Start the local stack (needs Docker and a .env copied from .env.example)
	docker compose up --build -d
down:
	docker compose down
migrate:
	cd apps/api && uv run alembic upgrade head
test:          ## Backend tests need CP_TEST_ADMIN_DSN (Postgres superuser DSN)
	cd apps/api && uv run pytest
	pnpm --filter @careerpilot/web test
lint:
	cd apps/api && uv run ruff check src tests migrations && uv run mypy && uv run lint-imports
	pnpm --filter @careerpilot/web lint && pnpm --filter @careerpilot/web typecheck
openapi:       ## Regenerate the API contract and the typed web client
	cd apps/api && uv run python -m careerpilot.scripts.export_openapi > ../../packages/api-contract/openapi.json
	pnpm --filter @careerpilot/web gen:api
check: lint test
