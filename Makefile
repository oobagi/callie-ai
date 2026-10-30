.PHONY: setup lock check db db-stop db-reset

setup:
	uv venv --seed --clear .venv
	uv pip sync --python .venv/bin/python requirements-dev.txt
	.venv/bin/pre-commit install

lock:
	uv pip compile requirements.in -o requirements.txt
	uv pip compile requirements-dev.in -o requirements-dev.txt

check:
	.venv/bin/python --version
	.venv/bin/python -m django --version
	.venv/bin/python -c 'import django_bootstrap5, procrastinate, psycopg, allauth, pydantic_ai'
	uv pip check --python .venv/bin/python

db:
	docker compose up -d --wait db

db-stop:
	docker compose stop db

db-reset:
	docker compose down -v
