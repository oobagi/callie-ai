.PHONY: setup lock check db db-stop db-reset run worker test

# Read this checkout's .env so each worktree uses its own database and port.
-include .env
DB_NAME = $(lastword $(subst /, ,$(firstword $(subst ?, ,$(DATABASE_URL)))))
PORT ?= 8000

setup:
	uv venv --seed --clear .venv
	uv pip sync --python .venv/bin/python requirements-dev.txt
	.venv/bin/playwright install chromium
	.venv/bin/pre-commit install

lock:
	uv pip compile requirements.in -o requirements.txt
	uv pip compile requirements-dev.in -o requirements-dev.txt

check:
	.venv/bin/python --version
	.venv/bin/python -m django --version
	.venv/bin/python -c 'import django_bootstrap5, procrastinate, psycopg, allauth, pydantic_ai'
	uv pip check --python .venv/bin/python

# Start the shared PostgreSQL container, then create this checkout's database if missing.
db:
	docker compose up -d --wait db
	@test -n "$(DB_NAME)" || { echo "DATABASE_URL is not set in .env"; exit 1; }
	@docker compose exec -T db psql -U callie -d postgres -tAc \
		"SELECT 1 FROM pg_database WHERE datname = '$(DB_NAME)'" | grep -q 1 \
		|| docker compose exec -T db createdb -U callie "$(DB_NAME)"
	@echo "Database $(DB_NAME) is ready."

db-stop:
	docker compose stop db

# Destructive: deletes the shared volume, so every worktree's database is gone.
db-reset:
	docker compose down -v

run:
	.venv/bin/python manage.py runserver $(PORT)

# Runs queued and periodic jobs. Stop with Ctrl-C; queued jobs wait in PostgreSQL.
worker:
	.venv/bin/python manage.py procrastinate worker

test:
	.venv/bin/pytest
