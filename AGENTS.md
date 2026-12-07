DO NOT EDIT UNLESS EXPLICITLY ASKED

# Callie AI

Django meal-prep planner, built by AI agents from GitHub issues. Humans (Jaden, Anwaar) review.

## Where to look

- **Your issue first.** It links the exact spec sections and design frames you need. Read its
  `Blocked by`, `Locks`, `Lane`, `Done when`, and `Ships as` (split issues list the later PRs'
  blockers there).
- [docs/index.md](docs/index.md): table of contents for the spec. Open only the pages you need.
- [docs/pipeline.md](docs/pipeline.md): how the build runs (lanes, locks, migration train,
  review, bug policy). The orchestrator reads all of it; builders read their lane's row.

## Orchestrator

- Run the [loop](docs/pipeline.md#loop) and the [rules](docs/pipeline.md#rules-the-orchestrator-enforces):
  dispatch by dependency, at most 5 builders and 3 reviewers or verifiers at once.
- Keep PR count low. Bundle small issues into one PR when they share a lane and locks, all
  their blockers have merged, neither changes models or migrations, and the combined diff
  stays reviewable (about 800 lines). The PR says `Closes #A` and `Closes #B` and checks
  each issue's `Done when` separately.
- Builders never merge their own PR. A fresh reviewer that did not write the code reviews first ([models](docs/pipeline.md#rules-the-orchestrator-enforces), rule 14).
- Post a short daily summary: merged, stuck, next, open P0 and P1 bugs.
- Anything that needs a human goes on the pinned "Waiting on you" issue, with a GitHub
  mention and a push notification. Humans answer on the PR or issue and remove `needs-human`;
  pick that up next loop. Holds never stop other work
  ([Talking to humans](docs/pipeline.md#talking-to-humans)).

## Builders

- Do only your issue (or bundle). Stay inside your lane's paths and locks. No drive-by
  refactors, no new dependencies unless the issue says so.
- Blocked or unsure? Stop and report in the PR or issue. Don't guess at product decisions.
- At most 2 fix rounds on review or CI failures, then label `needs-human` and stop.
- Don't start subagents.
- Tests come with the code. UI PRs include light and dark screenshots at 390 and 1440 wide
  next to the matching design frame.

## Rules for everyone

- **PR body:** fill [the PR template](.github/pull_request_template.md) exactly. The Status line
  at the top tells a human at a glance whether the PR is good.
- **Git:** one branch per PR, never commit to `main`, merges are squash only, never
  force-push `main`, never use `--no-verify` or `--admin`.
- **The repo is public:** no keys, passwords, tokens, real emails, or personal data in code,
  commits, PRs, issues, or screenshots. GitHub blocks pushes with secrets.
- **Design:** read the [Penpot file](design/README.md) only through the Penpot MCP. Never edit it.
- **Local:** `make setup`, `make db`, `make check`. Don't start a dev server; evidence
  screenshots come from the one shared server (the `capture` lock).
- **Ask a human first** before creating cloud resources, spending money, exposing a server
  publicly, or using real AI keys. Until #32, use `AI_MODEL=test`.
- **Writing** (PRs, issues, comments, docs, UI copy): short and plain, like a teammate's
  note. Lead with the point. Short sentences, everyday words, American spelling, no em dashes.
  Say each thing once. No filler ("This PR...", "comprehensive", "robust", "seamless",
  "leverage", "ensure"), no restating the issue, no summary at the end. If a section has
  nothing to say, write "None."
