# Team plan

Agents build Callie AI from the GitHub issues. We (Jaden and Anwaar) make the product calls and
test what they ship. Edit this page freely.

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

One orchestrator runs on Jaden's Mac around the clock (agents read the design from
Penpot, and the Mac must stay awake).

1. The orchestrator dispatches ready work to its owning lane, up to 5 builders at once. Follow the [stage rows](pipeline.md#stages) for split or bundled issues. The Catalog lane takes #25 and #26 together after #23 and #24.
2. An agent builds it on a branch and opens a PR (`Closes #N`) with screenshots, a short video,
   and a live link once the site is up.
3. When CI passes, a second agent's review is clean, and the "Done when" checks out, it
   squash-merges on its own.
4. We test what merged on the live site and ask for a revert or fix when we don't like it.

- **Models.** Claude Fable 5.2 builds the UI pages. Claude Opus 5.5 builds everything else
  (models, services, AI, cloud) and runs the orchestrator. Opus reviews the PRs that Fable or
  Codex built; Codex GPT-6.1 Sol reviews the PRs that Opus built and takes plumbing work when
  Claude quota is tight. Claude Haiku 5.5 does only trivial edits. No Sonnet.
- **Capacity.** At most 5 builders and 3 reviewers or verifiers at once, plus the orchestrator.
- **One dev server.** Builders test without a dev server. Screenshots and videos for evidence
  are taken one at a time, from a single dev server.
- **Checkpoints, not gates.** Work starts as soon as its blockers merge. Each stage's checks
  run when its issues are in, and anything that fails becomes a bug issue with a severity
  ([Bug policy](pipeline.md#bug-policy)).
- One agent per issue (small issues in the same lane can share one PR), and one migration PR
  open at a time.
- Agents ask before creating cloud resources, spending money, or using real API keys.
- An issue that fails twice is labeled `needs-human` and skipped, so nothing loops.
- Agents read the current official docs before building, follow the approach those projects
  recommend, and list their sources in the PR. A second agent reviews every PR before it merges.
- Design changes happen in the [Penpot file](../design/README.md); Penpot saves and syncs on
  its own.
- `main` only accepts PRs whose lint and test checks pass.
- The orchestrator posts a daily summary: what merged, what's stuck, what's next.

## Our checklist

We decide and test; agents run every command. Each item starts when the orchestrator pings us
on GitHub, and has a "by" time. Full list:
[Where the pipeline waits on humans](pipeline.md#where-the-pipeline-waits-on-humans).

**Before the orchestrator starts (Jaden)**

- [ ] Merge the replan PRs.
- [ ] Mac on power, Penpot MCP signed in.
- [ ] Check Claude and Codex quota.
- [ ] Answer the [open questions](pipeline.md#open-questions) or accept the defaults.

**Decisions and accounts, when pinged (Jaden)**

- [ ] Sign in to Google Cloud when the agent opens the browser (by Thu Dec 3 18:00).
- [ ] #46 picks: region, Cloud SQL tier, domain and registrar, email provider, worker host;
      link billing and budget alerts (by Thu Dec 3 18:00).
- [ ] Yes batch 1 for #48 (by Fri 10:00); #63 client step and buy the domain (by Fri 12:00).
- [ ] Yes batch 2 for #49 (by Sat 12:00); AI payment route, cap (about $20), keys (by Sat 09:00).
- [ ] Point the domain at the static IP (by Sun 12:00); email domain records and test inbox
      (by Sun 18:00).
- [ ] Pick the default AI models; yes to production keys (by Wed Dec 9 09:00).

**Testing, when pinged (both)**

- [ ] From Sun Dec 6 (site live): open a merged PR's "Try it" link, follow the steps, within a day.
- [ ] Bug bash A, Wed Dec 9: Anwaar on a phone, Jaden on desktop, about 2 hours each.
- [ ] Bug bash B and final run-through, Thu Dec 10 morning: click scenarios 1 to 12 on the live
      site, split phone and desktop, by 12:00.
- [ ] Report bugs: comment on the PR, or open an issue labeled `bug` with what you did, what
      happened, and a screenshot.

**Wrap-up**

- [ ] Both: check the Canvas group and required fields (by Thu Dec 10).
- [ ] Jaden narrates the demo while Playwright drives it, Thu Dec 10 evening; Anwaar can
      narrate scenarios 7 to 9.
- [ ] Jaden: submit both assignments on Canvas by Fri Dec 11 12:00, required fields only.
- [ ] About Dec 26, after grades post: yes to delete the cloud resources.

## Agent queue

One orchestrator agent runs nine lanes (Domain, Engine, Catalog, AI, Infra-App, Infra-Cloud,
UI-1, UI-2, UI-3) through the issues. The full plan is in [Build pipeline](pipeline.md): the
rules, merge order, checkpoints, bug policy, and where it waits on us. Dates are committed
dates; most should land earlier.

| Stage | By | Issues | Done when |
| --- | --- | --- | --- |
| 0 Ready | Orchestrator start (Thu Dec 3 morning) | none | Fresh clone passes `make setup db check` |
| 1 Foundation | Thu Dec 3 | #3, #4, #5, #7, #14, #21, #22, #47 | App boots, accounts work, worker and image run |
| 2 Models and catalog | Fri Dec 4 12:00 | #4b, #6, #15, #23, #24, #27, #33, #46, #53, #63, #69 | Fixtures and seed load; onboarding works |
| 3 Calculation engine | Sat Dec 5 | #16, #18, #25, #26, #28, #34, #41, #54, #55, #58 | Batches, prep, shopping, and warnings are right |
| 4 Edit, place, generate | Sun Dec 6 06:00 | #19, #20, #29, #30, #38, #39, #42, #57, #59 | A draft generates and saves; plans place and undo |
| 5 Core flow in the browser | **Mon Dec 7** | #35, #36, #37, #44, #56, #60 | Generate, save, place, shop, and prep work locally |
| 6 Cloud | **Sun Dec 6** (latest Mon Dec 7) | #48, #49, #50, #61 | Live on our domain over HTTPS |
| 6 Callie, rotation, MCP | **Tue Dec 8** morning (latest Tue 18:00) | #31, #32, #43, #45, #64, #65, #66, #67, #68, #70, #71 | Scenarios 5, 9, 10, 11 pass locally; default models set |
| 7 Harden and hand off | **Thu Dec 10** | #40 (Tue Dec 8), #51 | Acceptance passes on the live site; code freeze |

- Bug bash A on the live site Wed Dec 9, bug bash B Thu Dec 10 morning. Submit Fri Dec 11.
- A few [open questions](pipeline.md#open-questions) have defaults the orchestrator uses if we
  don't answer.

## Accounts and cloud

| Thing | Where | Who |
| --- | --- | --- |
| Repo | [oobagi/callie-ai](https://github.com/oobagi/callie-ai) (public since Dec 3) | Jaden (admin), Anwaar `aakhan10` (collaborator), instructor `bherringcsuchico` (has access) |
| GCP project | `csci565-jwatson2-f26`, Jaden's school account | Jaden (owner), Anwaar (Editor) |
| Billing | Jaden's $50 course credit; Anwaar's $50 can be linked if we run short | Jaden |

- The Standard deployment (Cloud Run, Cloud SQL, one free-tier worker VM) costs about
  **$1.17 a day**, about $19 from Dec 10 to Dec 25 ([Deploy](deploy.md#cost)). Budget alerts
  email Jaden. Delete test resources right away.
- **Secrets:** local values go in `.env` (gitignored; add names to `.env.example`). Shared and
  production values go in GCP Secret Manager. Never put one in Git, a PR, an issue, or chat.
