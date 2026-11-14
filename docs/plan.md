# Team plan

Agents build Callie AI from the GitHub issues. We (Jaden and Anwaar) run them, make the product
calls, and review what they ship. Edit this page freely.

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

One orchestrator runs on Jaden's Mac (it needs pen.dev open to read the design).

1. The orchestrator takes the next unblocked issue from the [queue](#agent-queue).
2. An agent builds it on a branch and opens a PR (`Closes #N`) with screenshots, a short video,
   and a live link once the site is up.
3. When CI passes and the "Done when" checks out, it squash-merges on its own.
4. We review what merged and revert anything we don't like.

- One agent per issue, and one migration PR open at a time.
- Agents ask before creating cloud resources, spending money, or using real API keys.
- An issue that fails twice is labeled `needs-human` and skipped, so nothing loops.
- Agents read the current official docs before building, follow the approach those projects
  recommend, and list their sources in the PR. A second agent reviews every PR before it merges.
- One person edits `design/callie.pen` at a time, opened from the repo in pen.dev (no other
  copies). Pull first, commit when done.
- `main` only accepts PRs whose lint and test checks pass.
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

One orchestrator agent runs six lanes (Domain, Engine, Catalog, UI, AI, Infra) through the
issues in stages. The full plan is in [Build pipeline](pipeline.md): what runs in parallel, the
merge order, the gate for each stage, and where it waits on us.

| Stage | By | Issues | Done when |
| --- | --- | --- | --- |
| 0 Ready | Nov 14 | PR #62 | Merged |
| 1 Foundation | Nov 16 | #3, #4, #5, #7, #14, #21, #22, #47 | App boots, accounts work, worker and image run |
| 2 Models and catalog | Nov 19 | #6, #15, #23, #24, #27, #33, #46, #53, #63, #69 | Fixtures and seed load; onboarding works |
| 3 Calculation engine | Nov 22 | #16, #18, #25, #26, #28, #34, #41, #54, #55, #58 | Batches, prep, shopping, and warnings are right |
| 4 Edit, place, generate | Nov 25 | #19, #20, #29, #30, #38, #39, #42, #57, #59 | A draft generates and saves; plans place and undo |
| 5 Core flow in the browser | **Nov 29** | #35, #36, #37, #44, #56, #60 | Generate, save, place, shop, and prep work locally |
| 6 Cloud, Callie, schedules, MCP | **Dec 6** | #31, #32, #43, #45, #48, #49, #50, #61, #64, #65, #66, #67, #68, #70, #71 | Live on our domain over HTTPS |
| 7 Harden and hand off | **Dec 10** | #40, #51 | Acceptance passes on the live site; code freeze |

- No cloud resources before Nov 30. Submit Dec 11.
- A few [open questions](pipeline.md#open-questions) have defaults the orchestrator uses if we
  don't answer.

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
