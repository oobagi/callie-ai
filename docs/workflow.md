# Workflow

## Setup

```sh
cp .env.example .env   # first time only
make setup             # .venv, pinned packages, pre-commit hooks
make db                # local PostgreSQL in Docker
make check             # confirm the environment works
```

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
