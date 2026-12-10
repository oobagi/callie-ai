# Architecture

## Stack

| Layer | Choice |
| --- | --- |
| Language | Python 3.14, project `.venv`; pinned `requirements.txt` (prod) and `requirements-dev.txt` |
| Framework | Django 6.1: ORM, templates, sessions; django-allauth for accounts |
| UI | Django templates, django-bootstrap5 (Bootstrap 5), django-cotton components, htmx (django-htmx), Bootstrap Icons, SortableJS |
| Database | PostgreSQL 18 via psycopg; Docker Compose locally (`make db`), Cloud SQL in deployment |
| Jobs | procrastinate (PostgreSQL-backed queue, locks, and periodic tasks) |
| AI | pydantic-ai-slim (OpenAI, Anthropic extras); its test model in tests |
| Agents | MCP server at `/mcp` with OAuth sign-in, sharing Callie's tools ([AI](ai.md#mcp-server)) |
| Serving | Gunicorn behind nginx, WhiteNoise for static files, in a Docker image |
| Hosting | GCP, the assignment's Full Deployment option |
| Config | django-environ |
| Dates | python-dateutil for date math |
| Seed data | YAML files loaded by `load_seed` ([Recipes](recipes.md#seed-pipeline)) |

Unit conversion is a small in-house table (no pint): stored g, mL, and counts, with Decimal
factors for US display and no densities ([units](data.md#quantities-and-units)). The health check
is one plain `/healthz/` view that pings the database.

## Application layout

One Django project with apps for accounts/households, recipe catalog and seeds, planning (plans,
batches, prep, shopping), the rotation, and AI jobs. Domain rules and calculations live in a service
layer outside views and provider adapters. Saved plans stay separate from dated plans
([Data](data.md)).

## Jobs and worker

- procrastinate keeps the job queue in PostgreSQL and handles locking and stalled jobs. The UI
  polls for progress with htmx. No Redis.
- Callie's turns and generation runs are AI tasks. They take a per-household lock, so a
  household runs one AI job at a time ([AI limits](ai.md#limits)).
- MCP calls make no model calls, so they run in the web request like any other form post, with
  a per-token rate limit.
- Long AI calls never hold a user HTTP request or a database transaction open.
- Recheck ownership and plan revision before the final save.
- A daily periodic task places rotation weeks ([Rotation](schedules.md#execution-rules)).
- **Worker:** `make worker` locally; in production a second container from the app image runs
  `python manage.py procrastinate worker` (about 80 MB RSS idle). SIGTERM lets running jobs finish;
  `retry_stalled_jobs` (every 10 minutes) requeues jobs from a killed worker.
- **Tasks:** each app's `tasks.py` is found automatically. Register periodic jobs with
  `@app.periodic(cron=..., periodic_id=...)` over `@app.task` (`config/tasks.py` has examples).
  The per-household AI lock goes on the defer: `queueing_lock` refuses a second queued job, `lock`
  keeps one running (#27).
- **Polling:** the view renders a partial wrapped in `<c-poll :url="status_url" :done="done">`.
  The status view returns the same partial; once `done` is true it has no `hx-trigger`, so polling
  stops. Pattern: `config/job_views.py` and `templates/jobs/_smoke_status.html`.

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

- Per-environment settings: database, hosts/HTTPS, trusted origins, email provider, AI
  provider/model, AI limits.
- Secrets live in `.env` locally and in the secret store when deployed. They stay out of Git,
  generated PDFs, and client code; no endpoint returns passwords, tokens, or raw settings.
- One deploy script builds and pushes the image, runs migrations once, and rolls out the
  instance group. A short deploy doc explains it.
- Cloud SQL automatic backups are on.
- One `/healthz/` endpoint for the load balancer.
- Password-reset email goes through a real email provider, chosen in the deployment step
  ([open items](decisions.md#open-items)).
- Logs: job IDs, state, latency, tool names, bounded error details. Never passwords, tokens, credentials,
  full profile dumps, or unneeded AI content.

References: [handout](../context/final-project-requirements.pdf),
[Cloud SQL](https://docs.cloud.google.com/sql/docs/postgres/introduction).
