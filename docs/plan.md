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

One orchestrator runs on Jaden's Mac around the clock (it needs pen.dev open to read the
design, and the Mac must stay awake).

1. The orchestrator starts every issue whose blockers have merged, up to 5 at once.
2. An agent builds it on a branch and opens a PR (`Closes #N`) with screenshots, a short video,
   and a live link once the site is up.
3. When CI passes, a second agent's review is clean, and the "Done when" checks out, it
   squash-merges on its own.
4. We review what merged and revert anything we don't like.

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
- One person edits `design/callie.pen` at a time, opened from the repo in pen.dev (no other
  copies). Pull first, commit when done.
- `main` only accepts PRs whose lint and test checks pass.
- The orchestrator posts a daily summary: what merged, what's stuck, what's next.

## Our checklist

The full list, with latest times and what each one blocks, is in
[Where the pipeline waits on humans](pipeline.md#where-the-pipeline-waits-on-humans).

**Before the orchestrator starts**

- [ ] Jaden: merge PR #81, then the replan PR.
- [ ] Jaden: spot-check the replan's issue edits (first-night issues first).
- [ ] Jaden: stop unrelated Docker stacks, then `bash ~/.jflow/scripts/docker.sh up`.
- [ ] Jaden: Mac on power with `caffeinate -dimsu`, pen.dev open on the repo's
      `design/callie.pen`, pencil MCP answering.
- [ ] Jaden: check Claude and Codex quota; confirm T3 offers Fable 5.2.
- [ ] Jaden: answer the [open questions](pipeline.md#open-questions) or accept the defaults.
- [ ] Jaden: `gcloud` `csci565` configuration, logged in with the school account.
- [ ] Anwaar: clone, `make setup`, confirm the Thu and Fri review blocks.

**Thu Dec 3**

- [ ] Jaden: #46 picks (region, Cloud SQL tier, domain and registrar, email provider, worker
      host); link billing and set budget alerts.
- [ ] Anwaar: review #24 (10:00 to 12:30) and commit `reviewed: true`; design check of #4 and #5.
- [ ] Jaden: yes batch 1 for #48 (14:00); #63 client step (15:00); buy the domain (20:00).
- [ ] Jaden: AI payment route, spending cap (about $20), keys in the Keychain.

**Fri Dec 4**

- [ ] Jaden: sign off the #16 golden numbers (09:00); point the A record (09:30); yes batch 2
      for #49 (13:00).
- [ ] Anwaar: seed review, 48 recipes (09:00 to 13:00, re-check 15:00). Jaden takes the 24
      dishes at 11:00 if it hasn't started.
- [ ] Both: confirm we're in the same Canvas group; check the Deliverables and Demo Video
      required fields and video length.
- [ ] Anwaar: onboarding half of scenario 2 in the browser.

**Sat Dec 5 to Tue Dec 8**

- [ ] Jaden: email provider set up (domain, DKIM, SPF, MX, sending key) by Sat 12:00; team test
      inbox Sun.
- [ ] Both: Stage 5 walkthrough against the frames (10:00 the day Stage 5 merges).
- [ ] Anwaar: review #32's sample recipes; design check of #34, #58, #59, #38, #39.
- [ ] Jaden: pick the default models; yes to keys in Secret Manager.
- [ ] Product gate (Tue Dec 8 morning): Anwaar runs scenarios 9 and 10; Jaden runs 5 (real
      model) and 11; Anwaar design-checks #45, #66, #67, #68, #70.

**Tue Dec 8 to Fri Dec 11**

- [ ] Jaden: yes to the production default model (Tue 10:00); a real MCP client on the live
      `/mcp` (Wed 21:00, again Thu).
- [ ] Bug bash A, Wed Dec 9: Anwaar 14:00 to 16:00 (phone), Jaden 20:00 to 21:00 (desktop).
- [ ] Both: hosted acceptance run of scenarios 1 to 12 and demo dry run, Thu Dec 10 09:00 to
      12:00 (#51).
- [ ] Jaden: record the demo video, Thu Dec 10 20:00 to 23:00, and share the Drive link.
- [ ] Jaden: submit both assignments on Canvas by Fri Dec 11 12:00, required fields only.

**After**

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
| 6 Callie, schedules, MCP | **Tue Dec 8** morning (latest Tue 18:00) | #31, #32, #43, #45, #64, #65, #66, #67, #68, #70, #71 | Scenarios 5, 9, 10, 11 pass locally; default models set |
| 7 Harden and hand off | **Thu Dec 10** | #40 (Tue Dec 8), #51 | Acceptance passes on the live site; code freeze |

- Bug bash A on the live site Wed Dec 9, bug bash B Thu Dec 10 morning. Submit Fri Dec 11.
- A few [open questions](pipeline.md#open-questions) have defaults the orchestrator uses if we
  don't answer.

## Accounts and cloud

| Thing | Where | Who |
| --- | --- | --- |
| Repo | [oobagi/callie-ai](https://github.com/oobagi/callie-ai) (private) | Jaden (admin), Anwaar `aakhan10` (collaborator), instructor `bherringcsuchico` (has access) |
| GCP project | `csci565-jwatson2-f26`, Jaden's school account | Jaden (owner), Anwaar (Editor) |
| Billing | Jaden's $50 course credit; Anwaar's $50 can be linked if we run short | Jaden |

- Full deployment costs about **$1.50 a day** (load balancer, 2 small servers, Cloud SQL), about
  $35 from Dec 3 to Dec 25. Budget alerts email Jaden. Delete test resources right away.
- **Secrets:** local values go in `.env` (gitignored; add names to `.env.example`). Shared and
  production values go in GCP Secret Manager. Never put one in Git, a PR, an issue, or chat.
