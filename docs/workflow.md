# Workflow

## Setup

```sh
cp .env.example .env   # first time only
make setup             # .venv, pinned packages, pre-commit hooks
make db                # local PostgreSQL in Docker; creates this checkout's database
make check             # confirm the environment works
.venv/bin/python manage.py migrate && .venv/bin/python manage.py createcachetable
make test              # pytest
make run               # runserver on PORT from .env
```

Settings come only from `.env` (or real environment variables in CI and deployment).

### Parallel worktrees

All checkouts share one PostgreSQL container on port 5432. Each checkout keeps its own database
and port in its `.env`, so two worktrees can run pytest or a server at once:

```sh
DATABASE_URL=postgres://callie:callie@localhost:5432/callie_<branch>
PORT=8001
```

- `make db` starts the container if needed and runs `createdb` when this checkout's database is
  missing. pytest uses `test_<name>`, so test runs never collide either.
- `make db-reset` deletes the shared volume: every worktree's database is gone. Use it only when
  you mean that. To reset one database, `docker compose exec db dropdb -U callie <name>`, then
  `make db`.

- Use the project `.venv`; never install packages globally.
- To add a package, edit `requirements*.in`, then run `make lock setup`.
- Ask before creating cloud resources.

## Git

- Never commit to `main`. Branch, open a PR, and squash-merge once CI passes.
- Branches: `<type>/<issue>-<short-desc>`, e.g. `feat/12-household-onboarding`.
- Commits and PR titles: `<type>(<scope>): <summary> (#<issue>)`, lowercase, imperative, max 72 chars. Scope is optional, e.g. `feat(onboarding): add household setup (#12)`. Types: feat, fix, refactor, docs, test, chore, ci, build.
- Commit body (optional): why, not what.
- One concern per PR (or one bundle, see [pipeline rule 5](pipeline.md#rules-the-orchestrator-enforces)). The body follows [the PR template](../.github/pull_request_template.md) exactly: a Status line at the top, then what changed for the user, how to try it, each "Done when" item, the checks table, screenshots for UI, and what was not verified.
- Cleanup reviews land as a `chore/sweep-<area>` PR with Bugs, Efficiency, and DRY sections.
