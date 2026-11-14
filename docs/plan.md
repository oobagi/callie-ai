# Team plan

The one place to check what's due, what we're building together this week, and how the repo and cloud are
set up. Jaden Watson and Anwaar Khan. Dates checked on Canvas November 10, 2026.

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

## Foundations first, then feature projects

Both of us own design and implementation. We agree on the foundations together, then each can
own a complete feature project from its design spec through implementation and verification.
There is no permanent frontend/backend split and no required rotation or continuous pairing.
Pair when a shared decision or blocker benefits from it.

### 1. Establish the shared systems

- **Application architecture:** project structure, configuration, account and household ownership,
  service boundaries, migrations, and the conventions for views, forms, and background jobs.
- **Design system:** tokens, app shell and navigation, responsive layouts, reusable controls,
  forms, feedback, and empty/loading/error states. Agree on these in `design/callie.pen` and
  the matching design docs, then implement the shared components in #4.
- **Data and domain contracts:** catalog and plan models, units, servings, shared components,
  planning calculations, and the inputs/outputs feature projects consume. Use #56 as the
  shared sample plan so screens and services work against the same example.
- **Development and delivery:** reproducible setup, fixtures, CI, worker smoke job, and the
  production container. Keep cloud rollout on the existing budget and timeline.

**Ready for feature work:** a clean checkout runs, CI passes, the shared shell and controls are
usable, core models migrate, and the sample plan exercises the planning services. A feature can
start sooner when its own dependencies and contracts are ready. Do not wait for unrelated
systems or design every future abstraction before building the first working flow.

### 2. Define a small feature project

Before implementation, give each project one short spec in its existing `docs/` page and link
it from a parent GitHub issue. Include:

- User goal, scope, and the agreed desktop/mobile design.
- Happy path plus empty, loading, validation, permission, and error behavior where relevant.
- Shared components, models, service inputs/outputs, and prerequisites it relies on.
- Acceptance examples, verification steps, and explicit exclusions.

Agree on the spec together, then assign one owner. That owner builds the complete feature,
including screens, forms/views, services, and tests as needed, using their coding agent. Break
it into small PRs when useful. Each person uses their own coding-tool account and credentials.

### 3. Take feature projects as their dependencies become ready

| Project | Existing issues | Ready when |
| --- | --- | --- |
| Household onboarding | #33 | Account/household services and shared forms are ready |
| Recipe browsing | #34 | Catalog models and seed loader are ready |
| Saved plans and plan detail | #59 | Plan contracts and sample plan are ready |
| Shopping | #38 | Per-plan shopping service #18 is ready |
| Prep walkthrough | #39 | Prep task service #54 is ready |
| Calendar | #20, #35, #60 | Saved-plan and placement contracts are ready |
| AI plan generation | #27-#30, #36, #57 | Planning engine, catalog, and job contracts are ready |
| Plan editing and history | #19, #37 | Saved plans and snapshot/undo contracts are ready |
| Callie agent | #31, #64, #66 | Edit services, snapshot/undo, and AI run jobs are ready ([AI](ai.md#the-agent)) |
| MCP server (your own agent) | #63, #65, #67 | Callie's tool set and Settings are ready ([AI](ai.md#mcp-server)) |

These are feature projects rather than assignments to a particular person. Pick owners together
based on interest and availability. Two projects can proceed independently when their shared
contracts are settled; changes to those contracts need coordination first.

### 4. Integrate and review

- One owner per issue and branch. Use separate checkouts for concurrent agents. Keep only one
  migration-changing PR open at a time.
- Review the working flow against its design spec and acceptance examples, along with the diff.
  Ask the other person to review shared model, migration, and contract changes. CI is required;
  GitHub does not require an approval. Merge only after an explicit go-ahead.
- The `.pen` file is versioned in Git. Coordinate edits and use one editor at a time; share a
  screen for joint design sessions. Link its branch or PR from the relevant project issue.

## Week by week

Each item is a GitHub issue; the number is the issue. The columns below group work, not people.
Choose a feature owner per project at each check-in; agree on design and shared contracts together. A week is done when its checkpoint works
on `main`. If a checkpoint slips, cut scope from the next week instead of moving the deadline.

### Week 1: Nov 10-15, foundation

| Build and behavior | Experience, content, and release |
| --- | --- |
| #3 Project skeleton, settings, user model. **Merge first; it unblocks everyone.** | Repo, Codespaces, and GCP access ([Access](#accounts-and-access)) |
| #5 Accounts, households, service-layer rules | #21 Seed YAML format and ingredient vocabulary (no code needed) |
| #6 Catalog models | #4 Base layout, design tokens, shared controls (after #3) |
| #53 Plan models and workflow fixtures | #47 Production Docker image, `/healthz/`, `/server_info/` |

**Checkpoint:** join, log in, and log out work under the Bootstrap navbar; About page exists; all
core models are migrated with fixtures; the Docker image builds and runs locally.

### Week 2: Nov 16-22, engine and catalog

| Build and behavior | Experience, content, and release |
| --- | --- |
| #14 Metric quantities and US display | #22 Seed validators, #23 `load_seed` command |
| #15 Component graph validation | #24 Ingredient, equipment, and storage-rule content |
| #16 Servings, batches, allocations | #34 Recipes pages over the seed data |
| #54 Prep tasks, ordering, time totals | #33 Onboarding wizard |
| #18 Per-plan shopping list | Push the image to Artifact Registry and run it once on Cloud Run as a cheap smoke test |
| #7 procrastinate worker with smoke job | |
| #56 Hand-built shared-component sample plan | |

**Checkpoint:** a hand-built plan (#56) with shared rice and sauce gives correct batches, prep
order, and one combined shopping list. Recipes are browsable, and onboarding saves a household.

### Week 3: Nov 23-29, AI and core screens (Thanksgiving, lighter week)

| Build and behavior | Experience, content, and release |
| --- | --- |
| #27 AI run jobs, limits, usage records | #25 Starter components and snacks, #26 starter dishes |
| #28 Request snapshot and shortlist | #59 Saved plans list and plan page |
| #57 Plan draft generation | #35 Today and Calendar |
| #29 Draft validation and repair retry | #38 Shopping List page |
| #30 Draft preview, save, discard | #39 Prep walkthrough |
| #20 Calendar placement and clashes | |
| #63 MCP spike: OAuth and `/mcp` under Gunicorn | |

**Checkpoint:** generate a plan (PydanticAI test model is fine), save it, place it on the
calendar, then shop and prep from it.

### Week 4: Nov 30-Dec 6, finish features and deploy for real

| Build and behavior | Experience, content, and release |
| --- | --- |
| #36 Generation request, progress, preview pages | #46 Cloud plan; buy the domain |
| #19 Manual edits, snapshots, Undo; #37 plan editor and History | #48 Cloud SQL, Artifact Registry, secrets |
| #60 Calendar placement flow | #49 Load balancer, 2 app servers, HTTPS |
| #31 Callie agent: shared tools, direct edits, turn Undo (was Ask AI edits with preview) | #50 Deploy script and deploy doc |
| #32 Provider evaluation; pick the two default models | #58 Settings and account deletion, plus the Plan section (no checkout) |
| #55 Diet, food-safety, cook-time warnings | #61 Password-reset email |
| #64 Callie chat turns, steps, confirm prompts | #66 Callie chat screens |

**Checkpoint:** acceptance scenarios 1-8 pass locally, and the app runs on our domain over HTTPS
behind the load balancer.

### Week 5: Dec 7-11, polish and submit

| Build and behavior | Experience, content, and release |
| --- | --- |
| Fix bugs from the hosted acceptance run | #40 Accessibility and responsive pass |
| #65 MCP server: OAuth sign-in, shared tools, rate limit | #67 Connected agents in Settings |
| Schedules #41-#44, **only if week 4's checkpoint passed** | #45 Schedules pages, same condition |
| Together: record the feature half of the demo video | #51 Together: hosted acceptance and the GCP half of the video |

- **Thu Dec 10:** code freeze. Everything deployed is on `main`.
- **Fri Dec 11:** submit Deliverables (site URL and repo URL) and the Demo Video link, once each
  for the group. Review the submission together first.

## Working together

- Never commit to `main`. Branch, open a PR, and squash-merge once CI is green and the merge
  has an explicit go-ahead. No GitHub approval is required ([Workflow](workflow.md#git)).
- Tag the other person on any PR that changes models or migrations. Keep only one
  migration-changing PR open at a time. If yours falls behind, rebase and regenerate the
  migration instead of adding a merge migration.
- Assign yourself to an issue before starting it, and tick its checklist as you go. Close it
  when its PR merges (`Closes #N` in the PR body).
- Quick check-in twice a week, for example after Monday and Wednesday class: what merged, what's
  blocked, what's next.
- Instructions for AI coding agents are in `AGENTS.md`.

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
| Cloud Run smoke test | Pennies | Week 2 onward, scale to zero |
| Load balancer forwarding rule | $0.60/day | From week 4 |
| 2 small app servers (e2-micro) | $0.40/day | From week 4 |
| Cloud SQL (smallest PostgreSQL) | $0.30/day | From week 4 |
| Domain | About $10-15, probably not covered by the credit | Bought in week 4 |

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
