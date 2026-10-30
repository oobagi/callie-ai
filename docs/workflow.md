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
- One concern per PR. The body follows the template: what changed for the user, then what you verified and what you didn't.
- Cleanup reviews land as a `chore/sweep-<area>` PR with Bugs, Efficiency, and DRY sections.
