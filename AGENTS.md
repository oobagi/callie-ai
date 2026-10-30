# Callie AI: agent guide

Django web app for household meal planning, batch cooking, guided prep, and shopping lists.
CSCI 565 final project. README.md is for humans; this file is for agents.

## Start here

- [docs/index.md](docs/index.md): map of the spec. Read the pages for the area you're touching.
- [docs/decisions.md](docs/decisions.md): rules every feature follows.
- [docs/build-plan.md](docs/build-plan.md): build order. Foundation first; features plug into the
  shared systems instead of adding their own plumbing.
- [docs/architecture.md](docs/architecture.md): stack and app layout.

## Commands

```sh
cp .env.example .env   # first time only
make setup             # .venv, pinned packages, pre-commit hooks
make db                # local PostgreSQL 18 in Docker
make check             # environment check
make lock setup        # after editing requirements*.in
```

Use the project `.venv`; never install packages globally. Ask before creating cloud resources.

## Git

- Never commit to `main`. Branch, open a PR, merge when CI passes (squash only).
- Branches: `<type>/<issue>-<short-desc>`, e.g. `feat/12-household-onboarding`.
- Commits and PR titles: `<type>: <summary>`, lowercase, imperative, max 72 chars, issue last:
  `feat: add household onboarding (#12)`. Types: feat, fix, refactor, docs, test, chore, ci, build.
- Commit body (optional): why, not what.
- PRs use the template: what, why, `Closes #`, testing. One concern per PR.
