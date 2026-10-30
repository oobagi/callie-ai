# Architecture

## Stack

| Layer | Choice |
| --- | --- |
| Language | Python 3.14, project `.venv`; pinned `requirements.txt` (prod) and `requirements-dev.txt` |
| Framework | Django 6.1: ORM, templates, sessions; django-allauth for accounts |
| UI | Django templates, django-bootstrap5 (Bootstrap 5), django-cotton components, htmx (django-htmx), Bootstrap Icons, SortableJS |
| Database | PostgreSQL 18 via psycopg; Docker Compose locally (`make db`), Cloud SQL in deployment |
| Jobs | procrastinate (PostgreSQL-backed queue and periodic tasks) |
| AI | pydantic-ai-slim (OpenAI, Anthropic extras) |
| Serving | Gunicorn behind nginx, WhiteNoise for static files, in a Docker image |
| Hosting | GCP, the assignment's Full Deployment option |
| Config | django-environ |
| Dates | python-dateutil for repeat rules |

Unit conversion is a small in-house table (no pint): canonical g, mL, and counts, with Decimal
factors and per-ingredient densities. Health checks are a plain `/healthz/` view that pings the database.

## Application layout

One Django project with apps for accounts/households, recipe catalog, planning and prep,
pantry/shopping, and AI jobs. Domain rules and calculations live in a service layer outside
views and provider adapters. Reusable template versions stay separate from dated assignments,
batches, and progress ([Data](data.md)).

## Jobs and worker

- procrastinate keeps the job queue in PostgreSQL; its worker claims jobs with database locks and
  runs periodic tasks. The UI polls for progress with htmx. No Redis.
- Long AI calls never hold a user HTTP request or a database transaction open.
- Recheck ownership and plan version before the final save.
- On restart, abandoned jobs are recovered or marked failed; never duplicate accepted plans.
- The same worker claims due schedule occurrences and runs the same job services with occurrence
  idempotency, timezone handling, rule-version checks, and shared budgets ([Schedules](schedules.md)).
- Run multiple worker processes only when leasing and idempotency prevent duplicate accepted results.
- Generation lead time and polling interval are operational config, separate from user repeat controls.

## Deployment

The handout's Full Deployment requires all of:

- Docker image with nginx and Gunicorn, pushed to Google's container registry.
- Load balancer and managed instance group with at least two app servers.
- GCP PostgreSQL (Cloud SQL).
- Registered domain with HTTPS on the load balancer.
- A `/server_info/` route showing server and Django configuration.

A Cloud Run + PostgreSQL hybrid doesn't count as Full Deployment.

- nginx serves collected static files and forwards app requests to Gunicorn.
- All app servers and the worker share one PostgreSQL database, including a database-backed
  session store. Prep and checklist progress are saved durably, so replacing a container loses nothing.
- Secure cookies and HTTPS.
- `/server_info/` shows an allowlist of non-secret values. The handout's example dumps the
  settings object; ours never exposes passwords, keys, environment secrets, or session data.

## Configuration and operations

- Per-environment settings: database, hosts/HTTPS, trusted origins, email delivery, provider
  selection, deadlines/budgets, worker polling.
- Secrets stay out of Git and out of generated PDFs. Provider credentials are server-only; no
  client-facing endpoint returns passwords, tokens, or raw settings.
- Migrations run once per release as a single operation, not raced by each server at startup.
- Back up before destructive changes; keep a documented, tested restore procedure.
- Liveness and readiness checks.
- Logs: job IDs, state, attempts, latency, bounded error details. Never passwords, tokens,
  credentials, full pantry/profile dumps, or unneeded AI content.
- Define retention for abandoned drafts/jobs before release.
- Verify password-reset email delivery before exposing that flow in deployment.

References: [handout](../context/final-project-requirements.pdf),
[Cloud SQL](https://docs.cloud.google.com/sql/docs/postgres/introduction).
