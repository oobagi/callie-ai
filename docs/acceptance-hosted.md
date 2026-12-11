# Hosted acceptance

Results of the [acceptance scenarios](acceptance.md#scenarios) on the live site. Local runs are
in CI and PRs, not here.

- **Site:** <https://callie-web-704484046063.us-central1.run.app>
- **Date:** Dec 11, 2026
- **Build:** app code at b48690b (main). First pass on 682e8ba; the failed tests ran again on
  b48690b. Later commits on main change only tests and docs.
- **Runner:** the orchestrator agent, from the Mac, with the browser scripts in
  `tests/acceptance/` (`ACCEPTANCE_COSTLY=1 --base-url=<site>`), plus the manual steps in
  [Hosted run](acceptance.md#hosted-run).
- **AI:** real model (Anthropic), trial accounts. To keep spend low, Jaden picked one costly test
  per scenario, plus every free test. The rest of each scenario passes locally on every PR.

| # | Scenario | Result | Evidence |
| --- | --- | --- | --- |
| 1 | Accounts | ✅ Pass | About, join, log out, log in, and the generic reset answer scripted. Real reset email checked live on Dec 10 ([#61](https://github.com/oobagi/callie-ai/issues/61)). |
| 2 | Onboarding | ✅ Pass | Both tests: three people, resume midway, account at the last step; review lists every answer. |
| 3 | Generate | ✅ Pass | Generate, progress, preview, save. |
| 4 | Math | ✅ Pass | One rice line; the rice prep step feeds 2+ meals; servings follow eaters. |
| 5 | Edit | ✅ Pass | Callie makes Tuesday vegetarian, then undoes it. |
| 6 | Calendar | ✅ Pass | Same plan in two weeks; each has its own Sunday shopping and its own prep progress. |
| 7 | Shopping | ✅ Pass | Check and edit one Sunday's rice; the other Sunday keeps its own; edit the plan; checks and edits survive a new login. |
| 8 | Prep | ✅ Pass | Checked steps survive log out and log in. |
| 9 | Rotation | ✅ Pass | Rotation page: A, A, B, skip, switch. Daily task run twice on live: each run placed 0 new weeks (the scheduled run had already placed them), so a rerun adds nothing. |
| 10 | Ownership and limits | ✅ Pass | Another household's Callie turn and IDs reveal and change nothing; a second run while one runs is refused; the trial's 2nd plan is refused. The 6th demo plan runs locally only. |
| 11 | Own agent | ✅ Pass | OAuth connect and tool list; an agent changes a meal, History names it, Undo restores it; Revoke in Settings refuses the next call. |
| 12 | Deployment | ✅ Pass | HTTPS; `/server_info/` non-secret; two instances seen. Data survives redeploys: after four deploys since Dec 10, the first account (Dec 10) and the first dated plans are still there (95 accounts, 57 dated plans on Dec 11). |

## First pass and fixes

The first pass on 682e8ba failed five tests. Four were test assumptions: hosted tests 06, 07, 10
and 11 expected the local sample plan's names and meals, not a generated plan. One was a real
bug: a `502 Bad Gateway` on `POST /rotation/add/`. nginx reused a pooled connection Gunicorn had
just closed; the live logs showed 11 of these since Dec 1. [#229](https://github.com/oobagi/callie-ai/pull/229)
fixed both, and the failed tests ran again on b48690b: 7, 9, 10 and 11 passed. Scenario 6 then counted rice
lines across the whole week, and shopping weeks run Monday to Sunday, so week 2 also listed week
1's midweek cook dates. [#230](https://github.com/oobagi/callie-ai/pull/230) counts only each
Sunday's section, and scenario 6 then passed on b48690b. All 12 scenarios pass on the live site.
Run record: [#51](https://github.com/oobagi/callie-ai/issues/51#issuecomment-7621561314).

## Known gaps

- **Deployment shape:** Standard (Cloud Run, 2 instances, Cloud SQL, worker VM), not the
  handout's Full Deployment (load balancer, managed instance group, own domain). Jaden chose it
  on Dec 9 ([Decisions](decisions.md#cloud)) and tells the instructor.
- **Lean run:** only one costly test per scenario ran live. The rest pass locally.
- **Local only:** the emailed reset with saved work kept (checked by hand live in #61), the
  daily task placing a week exactly once, the 6th demo plan, and a revoked agent token at the
  server. Each passes locally.
