- The plan lives in docs/; README.md has the index.
- Use the project .venv; edit requirements*.in, then `make lock setup`.
- Ask before creating cloud resources.

## Git

- Never commit to `main`. Branch, open a PR, merge when CI passes (squash only).
- Branches: `<type>/<issue>-<short-desc>`, e.g. `feat/12-household-onboarding`.
- Commits and PR titles: `<type>: <summary>`, lowercase, imperative, max 72 chars, issue last:
  `feat: add household onboarding (#12)`. Types: feat, fix, refactor, docs, test, chore, ci, build.
- Commit body (optional): why, not what.
- PRs use the template: what, why, `Closes #`, testing. One concern per PR.
