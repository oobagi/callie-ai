# Team plan

How we run Callie AI: coding agents build it from the GitHub issues, and we (Jaden Watson and
Anwaar Khan) run the agents, make the calls, and approve every merge. This page has our checklist,
the order agents build in, and how the repo and cloud are set up. Edit it freely; it's ours. Dates
checked on Canvas November 10, 2026.

## Deadlines

| What | Due | Points | Submit |
| --- | --- | --- | --- |
| [Final Project Deliverables](https://canvas.csuchico.edu/courses/51501/assignments/829554) | Fri Dec 11, 11:59 p.m. | 165 | Text entry: live site URL and GitHub repo URL. All deployed code on `main`. |
| [Final Project: Demo Video](https://canvas.csuchico.edu/courses/51501/assignments/829557) | Fri Dec 11, 11:59 p.m. | 20 | Google Drive link, "anyone with the link can view". |

- Both close **Sun Dec 13, 11:59 p.m.** Late work loses 5% per day, and nothing is accepted after
  the cutoff. Plan for Dec 11.
- One submission counts for the whole Canvas group. **Anwaar reported on Nov 11 that Brian added him to the group.**
  Confirm both names appear in the same Canvas group before submitting.
- The demo video is a narrated screen recording of the features, the GCP console deployment
  settings, and optionally the code.
- The site must stay up until final grades post, about a week after finals week (around Dec 25).
- The syllabus mentions up to 20 presentation slots in the last two weeks. No schedule has been
  posted yet, and the demo video may replace it. Check announcements weekly.
- Requirements: [handout](../context/final-project-requirements.pdf) and the
  [requirement map](assignment.md#requirement-map). The final check is [Acceptance](acceptance.md).

## How we run it

Agents write the code. We decide what gets built, check it, and handle anything that needs an
account, money, or judgment.

1. **Pick the next issue** from the [agent queue](#agent-queue): the first one whose blockers
   are merged. Assign it to yourself so the other person's agent doesn't take it too.
2. **An agent builds it** on its own branch and opens a PR that says `Closes #N`. Agents follow
   [AGENTS.md](../AGENTS.md) and the issue's "Done when".
3. **We check it:** try the feature, compare it with `design/callie.pen`, and read the PR
   summary. CI must pass.
4. **We say go** and the PR is squash-merged. Nothing merges without an explicit go-ahead.

Rules:

- One agent per issue. Two agents at once need separate checkouts.
- Only one PR that changes models or migrations open at a time; tag the other person on it. If
  it falls behind, rebase and regenerate the migration.
- Agents ask before creating cloud resources, spending money, or using real API keys.
- `design/callie.pen` has one editor at a time. Pull before you open it and commit when you're
  done.
- Quick check-in twice a week, for example after Monday and Wednesday class: what merged, what's
  stuck, what's next.

## Our checklist

Things only we can do. Tick them here as they're done.

### Now

- [ ] Anwaar: accept the GitHub invite, install pen.dev, and set up a coding agent.
- [ ] Both: confirm we're in the same Canvas group.
- [ ] Anwaar: review PR #62 (this plan, the design file, and the docs); Jaden: merge it.
- [ ] Both: agree who runs which agent sessions this week.

### While it's built

- [ ] Approve each merge after trying the feature against the design.
- [ ] Answer product and design questions the agents raise.
- [ ] Jaden: run `gcloud auth login` with the school account on the machine the agent uses (the
  active gcloud account is a different one), then approve each cloud resource before it's
  created and watch the $50 budget alerts.
- [ ] Pick how we pay for AI: an API key per provider, or one key through a gateway that reaches
  both. Set a spending cap. Needed for the [provider evaluation](ai.md#provider-evaluation)
  (#32); everything before it runs on the test model.
- [ ] Review the sample recipes from #32 and pick the default models.
- [ ] Sign up for an email provider for password reset (#61) and verify the sending domain.
- [ ] Jaden: buy the domain (about $10-15) before the cloud work (#46).

### At the end

- [ ] Run the acceptance scenarios on the live site together (#51), and ask the instructor what
  `/server_info/` may show.
- [ ] Record the narrated demo video, upload it to Google Drive, and share it with "anyone with
  the link can view".
- [ ] Submit once on Canvas by Fri Dec 11: the site URL, the repo URL, and the video link.
- [ ] Keep the site up until final grades post (about Dec 25), then delete the cloud resources.

## Agent queue

Agents take issues top to bottom. Each issue lists its blockers on its first line, so within a
group anything whose blockers are merged can run, two at a time if we each run an agent.

| Order | Issues |
| --- | --- |
| 1 | #3 Project skeleton (unblocks everything), #21 Seed YAML format |
| 2 | #4 Base layout and shared controls, #14 Metric quantities, #22 Seed validators, #47 Production image, #63 MCP spike |
| 3 | #5 Accounts and households, #7 Worker, #15 Component graph, #23 `load_seed`, #24 Ingredient content |
| 4 | #6 Catalog models, #16 Servings and batches, #25 Starter components, #27 AI run jobs, #28 Request snapshot, #33 Onboarding, #34 Recipes pages |
| 5 | #18 Shopping list, #26 Starter dishes, #53 Plan models, #54 Prep tasks, #57 Plan draft generation, #58 Settings |
| 6 | #19 Edits and Undo, #29 Draft validation, #38 Shopping page, #39 Prep walkthrough, #55 Warnings, #59 Saved plans |
| 7 | #20 Calendar placement, #30 Draft preview and save, #31 Callie agent, #37 Plan editor and History |
| 8 | #32 Provider evaluation, #35 Today and Calendar, #56 Sample plan, #64 Callie chat turns, #65 MCP server |
| 9 | #60 Calendar placement flow, #66 Callie chat screens, #67 Connected agents |
| 10 | #36 Generation pages, then #40 Accessibility and responsive pass |

**Cloud**, from Nov 30 to keep within the credit: #46 Cloud plan, #48 Registry, Cloud SQL, and
secrets, #49 Load balancer and HTTPS, #50 Deploy script, #61 Password-reset email, then #51
Hosted acceptance.

**Stretch**, only once everything above works locally: Schedules #41-#45.

### Dates that matter

- **By Nov 29:** generate, save, place, shop, and prep work locally.
- **Nov 30:** cloud resources start (they cost about $1.50 a day).
- **By Dec 6:** acceptance scenarios 1-8 pass locally, and the app runs on our domain over HTTPS.
- **Thu Dec 10:** code freeze. Everything deployed is on `main`.
- **Fri Dec 11:** submit Deliverables and the Demo Video link, once each for the group.

## How the build stacks

Each layer only uses the ones above it, so it can be built and tested on its own first.

```mermaid
flowchart TB
    F["Foundation<br/>skeleton, accounts, models, layout"] --> E["Planning engine<br/>servings, batches, prep, shopping"]
    F --> C["Recipe catalog<br/>seed format, loader, recipes"]
    F --> D["Docker image<br/>nginx, Gunicorn, /healthz/, /server_info/"]
    E --> AI["AI generation<br/>drafts, validation, preview"]
    C --> AI
    E --> UI["Product screens<br/>plan page, calendar, shopping, prep"]
    C --> UI
    AI --> UI
    E --> AG["Callie agent<br/>tools, chat, MCP server"]
    AI --> AG
    AG --> UI
    D --> CL["Full deployment<br/>Cloud SQL, load balancer, HTTPS"]
    UI --> S["Schedules (stretch)"]
```

## Accounts and access

| Thing | Where | Who |
| --- | --- | --- |
| GitHub repo | [oobagi/callie-ai](https://github.com/oobagi/callie-ai) (private) | Jaden (admin), Anwaar `aakhan10` (write invitation sent Nov 12, acceptance pending), instructor `bherringcsuchico` (write) |
| Dev environment | GitHub Codespaces from `.devcontainer`, or local per [Workflow](workflow.md#setup) | Each of us |
| GCP project | `csci565-jwatson2-f26` (name CSCI565), on Jaden's school account | Jaden (owner); Anwaar (Editor, granted and verified in IAM Nov 12) |
| GCP billing | Jaden's CSCI 565 education credit, $50 | Jaden |
| Canvas group | Must be one group before Dec 11 | Both |

## Cloud cost

The $50 credit is all we have, so the expensive parts only run near the end.

| Piece | About | When it runs |
| --- | --- | --- |
| Cloud Run smoke test | Pennies | Once #47 builds the image, scale to zero |
| Load balancer forwarding rule | $0.60/day | From Nov 30 |
| 2 small app servers (e2-micro) | $0.40/day | From Nov 30 |
| Cloud SQL (smallest PostgreSQL) | $0.30/day | From Nov 30 |
| Domain | About $10-15, probably not covered by the credit | Bought before #46 |

- Full deployment runs about **$1.50 a day**. From Nov 30 to about Dec 25 that's roughly $40, so
  there's little room for mistakes.
- A budget alert on the project emails Jaden at 25%, 50%, 75%, 90%, and 100% of $50 actual
  spend (credits excluded), plus 90% forecast. If it fires early, check for leftover resources.
- Delete test resources right after using them. Don't create extra VMs or databases.
- If we run short, Anwaar's own $50 course credit can be linked to the project as the billing
  account.

## Secrets

- **Local:** each of us copies `.env.example` to `.env`. It's gitignored. Add new variable
  names (never values) to `.env.example`.
- **Shared and production:** GCP Secret Manager in `csci565-jwatson2-f26`. The Django secret key,
  database password, AI provider key, and email provider key live there. Read one with:

  ```sh
  gcloud secrets versions access latest --secret=NAME --project=csci565-jwatson2-f26
  ```

- The app servers' service account gets read access to those secrets, and the deploy script
  loads them into the container's environment.
- Never put a secret in Git, a PR, an issue, Discord, text messages, or Canvas. If one leaks, add
  a new version in Secret Manager and revoke the old key at the provider.
