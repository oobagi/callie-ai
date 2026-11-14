# Team plan

Agents build Callie AI from the GitHub issues. We (Jaden and Anwaar) run them, make the calls,
and approve every merge. Edit this page freely.

## Deadlines

- **Fri Dec 11:** submit [Deliverables](https://canvas.csuchico.edu/courses/51501/assignments/829554)
  (live site URL and repo URL, 165 pts) and the
  [Demo Video](https://canvas.csuchico.edu/courses/51501/assignments/829557) (Google Drive link,
  20 pts), once for the group. Both close Sun Dec 13; late work loses 5% a day.
- The video is a narrated recording of the features and the GCP deployment settings.
- The site stays up until grades post, about Dec 25.
- Requirements: [handout](../context/final-project-requirements.pdf),
  [requirement map](assignment.md#requirement-map), [acceptance](acceptance.md).

## How we run it

1. Take the next unblocked issue from the [queue](#agent-queue) and assign yourself.
2. An agent builds it on a branch and opens a PR (`Closes #N`).
3. Try it against `design/callie.pen`. CI must pass.
4. Say go, and it's squash-merged.

- One agent per issue, and one migration PR open at a time.
- Agents ask before creating cloud resources, spending money, or using real API keys.
- One person edits `design/callie.pen` at a time. Pull first, commit when done.
- Check in twice a week: what merged, what's stuck, what's next.

## Our checklist

**Now**

- [ ] Anwaar: accept the GitHub invite, install pen.dev, set up a coding agent.
- [ ] Both: confirm we're in the same Canvas group.
- [ ] Anwaar: review PR #62. Jaden: merge it.

**Before the cloud and AI work**

- [ ] Jaden: `gcloud auth login` with the school account (gcloud is on another account now).
- [ ] Pick how we pay for AI (a key per provider, or one gateway key) and set a spending cap.
- [ ] Review the sample recipes from #32 and pick the default models.
- [ ] Sign up for an email provider for password reset (#61).
- [ ] Jaden: buy the domain (about $10-15).

**At the end**

- [ ] Run the acceptance scenarios on the live site together (#51).
- [ ] Record the demo video and share the Drive link.
- [ ] Submit on Canvas by Fri Dec 11.
- [ ] After grades post, delete the cloud resources.

## Agent queue

Top to bottom. Within a row, anything whose blockers are merged can run.

| | Issues |
| --- | --- |
| 1 | #3 Project skeleton, #21 Seed format |
| 2 | #4 Layout and controls, #14 Quantities, #22 Seed validators, #47 Production image, #63 MCP spike |
| 3 | #5 Accounts, #7 Worker, #15 Component graph, #23 `load_seed`, #24 Ingredient content |
| 4 | #6 Catalog models, #16 Servings, #25 Starter components, #27 AI jobs, #28 Request snapshot, #33 Onboarding, #34 Recipes pages |
| 5 | #18 Shopping list, #26 Starter dishes, #53 Plan models, #54 Prep tasks, #57 Plan generation, #58 Settings |
| 6 | #19 Edits and Undo, #29 Draft validation, #38 Shopping page, #39 Prep page, #41 Schedule models, #55 Warnings, #59 Saved plans |
| 7 | #20 Calendar placement, #30 Draft preview, #31 Callie agent, #37 Plan editor, #42 Schedule placement |
| 8 | #32 Provider evaluation, #35 Calendar page, #43 Schedule modes, #44 Skip and pause, #56 Sample plan, #64 Callie chat, #65 MCP server |
| 9 | #45 Schedules pages, #60 Placement flow, #66 Chat screens, #67 Connected agents |
| 10 | #36 Generation pages, #40 Accessibility pass |

**Cloud, from Nov 30:** #46, #48, #49, #50, #61, then #51.

**Dates:** working locally by Nov 29 · cloud starts Nov 30 · live on our domain by Dec 6 ·
code freeze Dec 10 · submit Dec 11.

## Accounts and cloud

| Thing | Where | Who |
| --- | --- | --- |
| Repo | [oobagi/callie-ai](https://github.com/oobagi/callie-ai) (private) | Jaden (admin), Anwaar `aakhan10` (invite pending), instructor `bherringcsuchico` |
| GCP project | `csci565-jwatson2-f26`, Jaden's school account | Jaden (owner), Anwaar (Editor) |
| Billing | Jaden's $50 course credit; Anwaar's $50 can be linked if we run short | Jaden |

- Full deployment costs about **$1.50 a day** (load balancer, 2 small servers, Cloud SQL), about
  $40 from Nov 30 to Dec 25. Budget alerts email Jaden. Delete test resources right away.
- **Secrets:** local values go in `.env` (gitignored; add names to `.env.example`). Shared and
  production values go in GCP Secret Manager. Never put one in Git, a PR, an issue, or chat.
