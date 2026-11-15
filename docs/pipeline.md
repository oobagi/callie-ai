# Build pipeline

The operating plan for the orchestrator agent that builds Callie AI from the GitHub issues.
Jaden and Anwaar make product decisions and review merged work; the orchestrator merges on its
own when a PR is green and its evidence is attached. Humans-only tasks are in
[Our checklist](plan.md#our-checklist). Every open issue is required; none is stretch.

The orchestrator runs on Jaden's Mac, with pen.dev open so agents can read `design/callie.pen`.
Screenshots come from the `/screenshot` skill there; videos from Playwright's `recordVideo`.

## Dates

| Date | Milestone | Stage gate |
| --- | --- | --- |
| Fri Nov 13 | Today. PR #62 open, no app code. | Stage 0 |
| Sun Nov 29 | Core flow (generate, save, place, shop, prep) works locally on the test model. | Stage 5 |
| Mon Nov 30 | First cloud resource may be created. Not before. | Stage 6 starts |
| Sun Dec 6 | Live on the domain over HTTPS. | Stage 6, cloud track |
| Thu Dec 10 | Code freeze. | Stage 7 |
| Fri Dec 11 | Submit (humans). | After stage 7 |

## Rules the orchestrator enforces

1. **Merge on green with evidence.** Squash-merge once CI passes, the diff stays inside the
   lane's paths and locks, every "Done when" item is checked, and the PR body has the evidence
   (see [Loop](#loop)). No human go-ahead. Humans review merged work and a revert is a normal PR.
2. **One migration PR open at a time.** Only the [migration train](#migration-train) changes
   models or migrations. Any other issue that finds it needs a field stops and asks; the field
   ships as its own small train PR by the lane that owns the model.
3. **Ask a human first** before creating a cloud resource, spending money, exposing a local
   server on a public URL, or using a real AI API key. Everything before #32 runs with
   `AI_MODEL=test`.
4. **Locks.** Each PR body has a line `Locks: <names>` (or `Locks: none`). Never dispatch an
   issue that needs a lock an open PR holds.

   | Lock | Files | Owner lane |
   | --- | --- | --- |
   | `migrations` | every `models.py` and `migrations/` | whoever holds the train slot |
   | `settings` | project settings, root `urls.py`, `.env.example` | Infra (Domain until #3 merges) |
   | `deps` | `requirements*.in`, `requirements*.txt`, `Makefile`, `.github/`, `compose.yaml` | Infra |
   | `ui-shared` | `templates/base*.html`, `templates/cotton/`, `static/css/`, token build | UI-1 |
   | `image` | `Dockerfile`, nginx config, `scripts/deploy.sh` | Infra |
   | `design` | `design/callie.pen` | humans only |

5. **One agent per issue**, in its own worktree, on `<type>/<issue>-<short-desc>`. PR title and
   body follow [Workflow](workflow.md#git); body says `Closes #N`.
6. **Stacking.** A lane may build its next issue on a branch stacked on its own open PR, as a
   draft PR. Drafts merge in order. A stacked migration issue stays a local branch (no PR) until
   the migration PR ahead of it merges, then it rebases and regenerates its migration.
7. **Rebase** every open branch on `main` after each merge. CI runs
   `makemigrations --check --dry-run`, so a stale branch fails loudly.
8. **Views call services.** UI agents never edit `services/` or models. A missing service
   function is a request to the owning lane, not a workaround in a view.
9. **Pull forward.** An issue from a later stage may start early when its blockers below are
   merged, its lane is idle, and its locks are free. Critical-path PRs get merge priority.
10. **Stage gates.** Do not start a stage's issues until the previous gate passes, except
    pull-forwards. The orchestrator runs the gate and posts the evidence in the stage's
    tracking comment.
11. **Stop instead of looping.** An issue gets two attempts (an attempt ends when its PR is
    green or its agent gives up). After the second failure, label it `needs-human`, comment
    what failed, and move on to other unblocked work. Stop the run when nothing is unblocked
    or everything left waits on a human (rule 3 or `needs-human`), and post what is waiting.
12. **Research before building.** Before writing code, the agent reads the current official docs
    for every library the issue touches, at the versions pinned in `requirements.txt` (Django,
    django-allauth, htmx, django-cotton, procrastinate, PydanticAI, the MCP SDK, and so on), and
    looks for the approach those projects and experienced users recommend. Look docs up with the
    Context7 MCP first (connected for Claude and Codex), then the official sites and changelogs,
    then well-regarded guides; training memory is not a source. Prefer a
    maintained, widely used library or the framework's built-in way over custom code. The PR body
    has a **Sources** section: the links read and one line on why the chosen approach.
13. **Independent review before merge.** A fresh reviewer agent that did not write the code
    reads the diff, the issue, the linked specs, and the Sources, and checks for correctness,
    security (household scoping, auth, secrets), and design quality: clear boundaries, services
    over logic in views, no duplication, names that match the docs, and patterns the library
    docs recommend. Blocking findings go back to the builder and count toward rule 11's two
    attempts; the review summary goes in the PR.
14. **Two providers through T3.** Claude and Codex are both connected in T3 Code. The
    orchestrator dispatches builders and reviewers with T3's `delegate_task`, each in its own
    worktree, and may use either provider. The reviewer (rule 13) runs on the other provider
    from the builder, so no model grades its own work.

    | Role | Default | Also fine |
    | --- | --- | --- |
    | Orchestrator | Claude Opus 5.5 | |
    | Builder | Claude Opus 5.5 (medium) | Codex GPT-6.1 Sol |
    | Reviewer | the other provider, high effort | |
    | Routine edits (content, renames) | Claude Haiku 5.5 | Codex GPT-6 Luna |

    If one provider is down or out of quota, keep going on the other and note it in the PR.

### Loop

1. `git fetch`; list open PRs and their `Locks:` lines; list merged issues.
2. For each lane, pick its next issue in stage order whose blockers (this page) are merged and
   whose locks are free. Assign it on GitHub and dispatch one agent with the issue, the spec
   pages it links, its frames from [Design screens](#design-screens), and this lane's row from
   [Lanes](#lanes).
3. When a PR is green: run the review (rule 13), check the diff stays inside the lane's paths and declared locks, run the
   issue's "Done when" list, and attach evidence to the PR body: test output; for UI,
   screenshots in light and dark at narrow and desktop widths next to the matching
   `design/callie.pen` screen, plus a short screen recording of the flow (both captured with
   Playwright against the local app); once the site is live, a link to the deployed page.
4. Squash-merge and post a one-line summary for the humans: PR link, what changed, what to
   try.
5. After merge: rebase open branches, release locks, re-run step 2.
6. Twice a week, post: merged, stuck, next, and days of slack on the critical path.

## Lanes

Six lanes, fixed for the whole project. Apps are the five from
[Architecture](architecture.md#application-layout): `accounts`, `catalog`, `planning`,
`schedules`, `ai`. `config/` below means the Django project package #3 creates.

| Lane | Owns | Issues, in order |
| --- | --- | --- |
| **Domain** | `config/` until #3 merges; `accounts/`; all `models.py`, `migrations/`, `fixtures/` in `catalog/`, `planning/`, `schedules/`; `schedules/services/` | #3, #5, #6, #53, #41, #42, #44, #43, #70, #65 |
| **Engine** | `planning/services/` (quantities, graph, batches, prep, shopping, warnings, edits, placement) and their tests | #14, #15, #69, #16, #54, #18, #55, #19, #20, #56 |
| **Catalog** | `seed/`, `catalog/seed/` (validators), `catalog/management/commands/load_seed.py` | #21, #22, #23, #24, #25, #26 |
| **UI** (two agents) | `templates/`, `static/`, and each app's `views.py`, `urls.py`, `forms.py`. UI-1 holds `ui-shared`. | UI-1: #4, #34, #59, #37, #36, #66, #40. UI-2: #33, #58, #38, #39, #35, #60, #45, #67 |
| **AI** | `ai/` (models, run jobs, agent, tools, generation, eval) | #27, #28, #57, #29, #30, #31, #64, #71, #32 |
| **Infra** | `settings`, `deps`, `image` locks; worker; cloud | #47, #7, #63, #46, #48, #49, #50, #61, #51 |

- #69, #70, and #71 are splits of #56, #58, and #31. An issue that still ships in two PRs says
  `Refs #N` on the first and `Closes #N` on the last.
- A lane with nothing ready takes gate verification and `chore/sweep-<area>` PRs. Engine and
  Catalog are free from stage 6 and become the verification lanes.
- #65 changes nginx only through an Infra PR that merges first.

### Handoff contracts

A downstream lane starts only when the interface is on `main`. Signatures come from each
issue's Result line; a change to one after merge needs a note to every consumer lane.

| Provider | Interface on `main` | Consumers |
| --- | --- | --- |
| #3 | Five empty apps; `.env` settings; custom `User`; root `urls.py` that includes one `urls.py` per app; green CI | everyone |
| #4 | `base.html`, cotton controls, token CSS, light/dark switch; a named placeholder route for every nav target, so later pages replace view bodies and never touch root URLs or the base template | all UI issues |
| #5 | `Household`, `HouseholdMember`; household-from-session helper; cross-household 404; revision-check helper; `display_units` and theme in template context | #6, #27, #28, #33, #63, every service |
| #6 | Catalog models: `Ingredient`, `Equipment`, `StorageRule`, `Recipe`, `RecipeVersion`, `RecipeIngredient`, `RecipeComponent`, `PrepStep`, `FavoriteRecipe` | #15, #23, #53 |
| #14 | `Quantity`, `format_quantity(amount, dimension, units)`, display template tag | #15, #34, all pages with amounts |
| #15 | `validate_graph(version)`, `flatten(version)`, topological-order helper | #16, #28, #29, #55 |
| #23 | `manage.py load_seed` (and `--check`) | #26, #28, #34 |
| #53 | Plan models; `loaddata workflow` fixture | #16, #27, #41, #69 |
| #69 | `loaddata sample_plan` (inputs only) and a test helper that builds a dated plan from it | every Engine test, UI page work |
| #16 | `rebuild_batches(plan)`, also in memory for saved plans and drafts | #54, #18 |
| #54 | `rebuild_prep(plan)` | #55, #19, #39 |
| #18 | `rebuild_shopping(plan)`, `grocery_estimate(template)`, check, edit-amount, add-item services | #19, #38, #57, #59 |
| #55 | `plan_warnings(plan)` | #35, #37, #39, #57, #59 |
| #19 | `apply_edit(plan, op, revision, actor)`, `undo(plan)` | #20, #31, #37 |
| #20 | `preview_placement(...)`, `apply_placement(preview, choices)`, remove, save to library | #31, #35, #37, #42, #60 |
| #7 | Worker, periodic-task registration, htmx polling pattern | #27, #42 |
| #27 | `GenerationRun`; `start_run(household, kind, request)`; agent factory that returns the test model when `AI_MODEL=test`; run states | #57, #31, #64, #70 |
| #28 | `build_snapshot(household, request)`, `shortlist(snapshot)` | #57 |
| #30 | `draft_preview(run)`, `save_draft(run)`, `discard_draft(run)` | #36, #43, #31 |
| #31 | Shared tool set (read, plan edits, library and calendar, shopping, household, build a plan, heavy work); turn Undo | #64, #65, #32 |
| #64 | `Conversation`; `start_turn(conversation, text)`; confirm and cancel | #66 |
| #41, #42, #44, #43 | `rotation_item`, `next_occurrence`; `place_schedule_weeks(today)`; `skip_week`, `pause`, `resume`; `approve_scheduled_draft(run)` | #45, #71 |
| #47 | Production image, `/healthz/`, `/server_info/` | #63, #48 |
| #63 | Written decision: MCP and OAuth libraries; Gunicorn or a second ASGI process | #65, #48 (image shape) |

### Migration train

The only PRs that change models, strictly in this order. One open at a time.

| Slot | Issue | Adds | Lane |
| --- | --- | --- | --- |
| M1 | #3 | `User` | Domain |
| M2 | #5 | `Household`, `HouseholdMember` (and allauth) | Domain |
| M3 | #6 | Catalog models | Domain |
| M4 | #53 | Plan models | Domain |
| M5 | #27 | `GenerationRun`, with its draft link to `PlanTemplate` | AI |
| M6 | #41 | `Schedule`, `ScheduleEntry`, `ScheduledRun` | Domain |
| M7 | #64 | `Conversation`; turn fields on `GenerationRun` | AI |
| M8 | #65 | `ConnectedAgent` (and the OAuth provider app) | Domain |

Third-party apps that bring their own tables (#7 procrastinate, #5 allauth, #65 OAuth) hold the
`settings` and `deps` locks while open.

## Design screens

Every UI issue builds from named frames in `design/callie.pen`. Agents read them with the pencil
MCP on the copy open in pen.dev (`get_app_state` lists frames; read or export a frame by its node
ID) and never edit the file (the `design` lock). Each frame's dark copy sits beside it on the
canvas. Shared controls are on the Callie · Components board. The PR evidence in loop step 3
puts the app screenshot next to an export of the same frame.

| Issue | Desktop frames | Mobile frames | Key components |
| --- | --- | --- | --- |
| #4 Base layout | Landing `CVmAC`, Not found `b6XwT2` | Landing `DpjwC`, Menu `XHcwT`, Not found `Q52Xny` | Navbar `wjcyi`, Account Menu `Xoh36`, Mobile Top Bar `E2v97I` and `/Detail` `zOXRG` (its Callie button `nYqFP` shows on pages without the Ask Callie bar), Site Footer `G6h9v`, Button/Primary `a3yBr0`, Secondary `dkxuO`, Ghost `v5MmJ`, Icon `k4xdty`, Input `W370QN`, Chip `J7WEPR`, Selection Row `KKHj2`, Checkbox `eDZDR`, Select `offov`, Alert `ueRW2`, Toast `zW1w7` |
| #5 Accounts | Log in `i8FiQu`, Reset password `WjrBJ` | Log in `r1hhV7`, Reset password `wRxmS` | Password Field `P4lfF`, Form Error Summary `k8gcIW` |
| #33 Onboarding | Onboarding · Intro `A6KiCR`, Account `qU8mg`, Household `DebWc`, People `NAzeb`, Goals `pU8Qu`, Meals `HEJIg`, Diet `DMbii`, Allergens `Lf7gE`, Dislikes `NiB4U`, Cuisines `bUUl7`, Cooking `t491Yq`, Repetition `XTRz4`, Review `tp4tC`, Done `gBlQf` | Onboarding · Intro `B4JHD`, Account `Asl0W`, Household `oVxH6`, People `EV6B5`, Goals `hhUuW`, Meals `Z6dQ1`, Diet `IMU7M`, Allergens `QK5Bq`, Dislikes `bggzN`, Cuisines `BUGvE`, Cooking `oy2aM`, Repetition `q3JRps`, Review `Dc7rd`, Done `qZIh3` | Onboarding Header `y3cUfM`, Onboarding Footer `qSxqn`, Mobile Onboarding Footer `Kz9nV`, Progress Bar `tbHBS`, Eater Row `SByHj`, Chip Input `unWbT`, Callie Prompt `uramP` |
| #34 Recipes | Recipes `j8qlZ`, Recipe `p9cguf`, Recipe · Edit `BIV5d` | Recipes `jMRqH`, Recipe `SMxx7`, Recipe · Edit `dEJrv` | Recipe Card `uN4xU`, Ingredient Row `tg2W3`, Recipe Step `XoqFZ`, Storage Card `sc36v`, Equipment Item `plQzr`, Search Field `hIOrD` |
| #35 Planner | Planner `yjZm7`, Planner · Empty `ozp5h` | Planner `M0Fuzq`, Planner · Cook day `tptMY`, Planner · Empty `Fd4k6` | Meal Card `ew0uk`, Calendar Day `L43d9h`, Meal Chip `Ylt9P`, Cook Day Chip `ZZ6sB`, Date Navigator `SiiLX`, Mobile Week Strip `vtC8D`, Mobile Meal Row `gqj0p`, Empty State `HME7l` |
| #36 Generation | New plan `E1j3SM`, Generating `BVdQl`, Plan preview `rHyHz`, Generation failed `V5K9N` | New plan `Su2DB`, Generating `l5yPar`, Plan preview `dbKXj`, Generation failed `cWsgf` | Generation Progress `QVz6h` |
| #37 Plan editor | Plan `IwYgc` | Plan `K0LOfQ` | Edit Bar `D6HZ2`, Meal Slot Row `CvX6R`, History Item `M1LKvi`, Segmented Tabs `Cenlc`, Plan Actions Menu `l09Nt` (More button) |
| #38 Shopping List | Shopping `qiWZm` | Shopping List `u9RUn` | Shopping Category `d796EX`, Shopping Item `JYde9` |
| #39 Prep | Prep `HmOXr` | Prep `Tii8Z` | Prep Summary `NOtEn`, Prep Step `b4cGf`, Equipment Tile `MdJSh`, Ingredient Tip `OW0gE` |
| #45 Schedules | Schedules `LZUGa`, Add to schedule `J30hS7` | Schedules `f8rAfF`, Add to schedule `bpY15` | Schedule Card `d1j6k`, Rotation Item `sntzm` |
| #58 Settings, #67 Connected agents, #70 Deletion and usage | Settings `yZEE2`, Delete account `Cxu4N` | Settings `DXOT3`, Settings · Plan and agents `nita8` (scrolled), Delete account `hzdtt` | Toggle Row `NB6xM`, Number Stepper `pnw4f`, Password Field `P4lfF` |
| #59 Saved plans | Saved plans `aQ5L6`, Plan `IwYgc`, Add to schedule `J30hS7` | Saved plans `xuUfK`, Plan `K0LOfQ`, Add to schedule `bpY15` | Saved Plan Card `zwR4P`, Search Field `hIOrD` |
| #60 Placement | Recipe · Clash `kKsYV` | Recipe · Clash `xjquG` | Clash Dialog `BCaI6`, Date Picker `bKMcT`, Meal Slot Picker `iSpvM` |
| #65 MCP sign-in | Connect agent `K7iSw` (next to Log in) | Connect agent `FQTfT` | Selection Row `KKHj2` and `/Selected` `OTdI0` |
| #66 Chat | Callie `wHKOq`, Callie · Confirm `QdQeO` (floating panel over the Planner), Callie · Minimized `hri5u`, Callie · Left `b4eFV` (panel on the left over a Recipe) | Callie `yvvjX`, Callie · Confirm `kCzL2` | Callie · Chat Components board `VYnPs`: Chat/User Message `LYd1e`, Chat/Callie Message `sjMTN`, Chat/Step `ita9q`, Chat/Change Summary `kazjl`, Chat/Change Row `L9Kmyp`, Chat/Confirm Card `rbEvZ`, Chat/Header `w9qNf` (centered avatar; Move and Minimize on desktop; no usage in the chat), Chat/Context Chip `l3zK7`, Ask Callie Dock/Status `UkPS0` (minimized), ⌘K hint on desktop docks; limit and failed-turn states on the same board; Ask Callie Dock `MwmRn`; Live Update Banner `b6EBL` on the Callie · Plan menu and live updates board `UjAsY` |
| #68 Nutrition | Nutrition `n3Vx1I` | Nutrition `zKaFf` | Macro Bar `I8y8Uv`, Macro Mini `l30TA` |
| #40 Accessibility | Every frame above, light and dark | same | |

## Stages

Target dates are when the gate should pass. Each issue is listed once, in the stage it must
merge by. "After" lists the merged issues it needs.

### Stage 0: Ready (Sat Nov 14)

- **Waits on humans:** merge PR #62 (issue links point at `main`); Anwaar's setup; answer the
  [open questions](#open-questions).
- **Gate:** #62 merged; `make setup db check` passes on a fresh clone.

### Stage 1: Foundation (Mon Nov 16)

| Order | Issue | Lane | After | Locks |
| --- | --- | --- | --- | --- |
| 1 | #3 Project skeleton | Domain | none | migrations (M1), settings |
| 1 | #21 Seed format | Catalog | none | deps |
| 2 | #4 Layout and controls | UI-1 | #3 | ui-shared |
| 2 | #14 Quantities | Engine | #3 | none |
| 2 | #22 Seed validators | Catalog | #3, #21 | none |
| 2 | #47 Production image | Infra | #3 | image, settings |
| 3 | #5 Accounts | Domain | #4 | migrations (M2), settings, deps |
| 3 | #7 Worker | Infra | #4, then #5 merged | settings, deps |

- **Parallel and safe:** #3 and #21 share no files (#3 must not edit `requirements*`; #21 only
  adds PyYAML and `seed/`). Order 2 issues live in four different path sets. #5 and #7 both need
  `settings`, so #7 opens after #5 merges.
- **Merge order:** #3, #21, then #4, #14, #22, #47 in any order, then #5, then #7.
- **Gate:** `runserver` boots on `make db`; `/` and `/about/` render in light and dark; join,
  login, logout, and console-email reset work; another household's ID returns 404 in tests; the
  worker runs the smoke job; the built image answers `/healthz/` with 200; CI green on `main`.

### Stage 2: Models and catalog (Thu Nov 19)

| Order | Issue | Lane | After | Locks |
| --- | --- | --- | --- | --- |
| 1 | #6 Catalog models | Domain | #5 | migrations (M3) |
| 1 | #24 Ingredient content | Catalog | #22 | none |
| 1 | #33 Onboarding | UI-2 | #4, #5 | none |
| 1 | #63 MCP spike | Infra | #47, #5 | none (branch is thrown away; only the note in `ai.md` merges) |
| 1 | #46 Cloud plan | Infra | none | none (docs only, nothing created) |
| 2 | #53 Plan models | Domain | #6 | migrations (M4) |
| 2 | #15 Component graph | Engine | #14, #6 | none |
| 2 | #23 `load_seed` | Catalog | #22, #6 | none |
| 3 | #27 AI jobs | AI | #7, #5, #53 | migrations (M5), settings |
| 3 | #69 Sample-plan fixture | Engine | #53 | none |

- **Parallel and safe:** the train (#6, #53, #27) is serial; Domain pre-builds #53 on a local
  branch while #6 is in review, and AI pre-builds #27 the same way. Everything else touches
  services, seed files, or templates only.
- **Merge order:** #6, then #53, then #27. Others whenever green.
- **Waits on humans:** review the #24 PR (ingredient, equipment, and storage tables) and set
  `reviewed: true`; for #63, approve a
  temporary public tunnel and connect a ChatGPT or Claude client; for #46, pick region, Cloud SQL
  size, domain name, email provider, and worker host.
- **Gate:** `loaddata workflow` and `loaddata sample_plan` load; `load_seed` loads the reviewed
  ingredients, equipment, and storage rules and a second run creates nothing; graph tests pass;
  onboarding ends with an account and household; a test-model run goes queued, running, ready;
  the #63 decision is written in `ai.md`.

### Stage 3: Calculation engine (Sun Nov 22)

| Order | Issue | Lane | After | Locks |
| --- | --- | --- | --- | --- |
| 1 | #16 Servings and batches | Engine | #15, #53 | none |
| 1 | #25 Starter components and #26 Starter dishes, one PR | Catalog | #23, #24 | none |
| 1 | #28 Request snapshot | AI | #5, #23, #15 | none |
| 1 | #34 Recipes pages | UI-1 | #4, #23, #14 | none |
| 1 | #58 Settings (part a: fields, units, theme, timezone, password) | UI-2 | #33 | none |
| 1 | #41 Schedule models | Domain | #53, and #27 merged | migrations (M6) |
| 2 | #54 Prep tasks | Engine | #16 | none |
| 2 | #18 Shopping list | Engine | #16 | none |
| 3 | #55 Warnings | Engine | #54 | none |

- **Parallel and safe:** Engine is one serial chain in `planning/services/` (stack #54 and #18
  on #16). The others are in `seed/`, `ai/`, page templates, and `schedules/`.
- **Merge order:** #16, then #54 and #18, then #55. #41 takes the train slot after #27.
- **Waits on humans:** review the one seed-recipes PR (all 48 recipes, closing #25 and #26)
  and set `reviewed: true`.
- **Gate:** on the sample plan, one 1,000 g rice batch feeds two meals, raw rice is one shopping
  line, prep order puts rice before the bowls, a meal past fridge life is frozen with a thaw
  task, and the unfreezable meal warns; `/recipes/` lists seeded recipes; Settings switches units
  and theme without changing stored values.

### Stage 4: Edit, place, generate (Wed Nov 25)

| Order | Issue | Lane | After | Locks |
| --- | --- | --- | --- | --- |
| 1 | #19 Edits and Undo | Engine | #54, #18 | none |
| 1 | #57 Plan generation | AI | #27, #28, #18, #55 | none |
| 1 | #59 Saved plans and plan page | UI-1 | #4, #18, #55 | none |
| 1 | #38 Shopping page | UI-2 | #4, #18 | none |
| 2 | #20 Calendar placement | Engine | #19 | none |
| 2 | #29 Draft validation | AI | #57 | none |
| 2 | #39 Prep page | UI-2 | #4, #54, #55 | none |
| 3 | #30 Draft preview and save | AI | #29 | none |
| 3 | #42 Schedule placement | Domain | #41, #20, #7 | none |

- **Parallel and safe:** Engine, AI, and Domain each run a serial chain in their own app. UI-1
  and UI-2 work on different pages; a shared control either needs goes through a small UI-1 PR
  first.
- **Merge order:** #19 then #20; #57, #29, #30; pages whenever green.
- **Gate:** a test-model 7-day request ends `ready`, previews, and saves to the library (service
  level); placing a saved plan twice gives two dated plans with separate lists; Replace is undone
  from the other plan's history; shopping checks and prep checks survive a restart; fresh
  database `load_seed` loads 48 recipes with zero errors.

### Stage 5: Core flow in the browser (Sun Nov 29)

| Order | Issue | Lane | After | Locks |
| --- | --- | --- | --- | --- |
| 1 | #37 Plan editor | UI-1 | #59, #20, #55 | none |
| 1 | #35 Today and Calendar | UI-2 | #4, #20, #55 | none |
| 1 | #56 Sample plan test | Engine | #55, #20, #69 | none |
| 1 | #44 Skip and pause | Domain | #42 | none |
| 2 | #60 Placement flow | UI-2 | #34, #59, #35 | none |
| 3 | #36 Generation pages | UI-1 | #37, #60, #30 | none |

- **Merge order:** #35, #60, #36 on one side; #37 before #36.
- **Pull forward here:** #31 (after #20, #27, #30) and #43 (after #42, #30) should be in review
  by Nov 29.
- **Gate (the Nov 29 date):** on a fresh database with `load_seed`, in the browser, with
  `AI_MODEL=test`: [acceptance](acceptance.md) scenarios 1, 2, 3, 4, 6, 7, and 8 pass locally,
  plus the manual-edit and Undo part of 5. Both humans walk it once against
  `design/callie.pen`. `pytest` green, including the #56 test.

### Stage 6: Cloud, Callie, schedules, MCP (Sun Dec 6)

Two tracks in parallel. They share only the `image` and `settings` locks.

**Cloud track (Infra).** Nothing is created before Mon Nov 30, and each resource needs a yes.

| Order | Issue | After | Waits on humans |
| --- | --- | --- | --- |
| 1 | #48 Registry, Cloud SQL, secrets | #46, #47, #63 decision | `gcloud auth login` on the school account; yes per resource |
| 2 | #49 Load balancer, servers, HTTPS | #48 | domain bought and DNS pointed by Dec 1 (the managed certificate can take a day); yes per resource |
| 3 | #50 Deploy script and doc | #49 | none |
| 3 | #61 Reset email | #46, #49 | email provider account; sender DNS records |

**Product track.**

| Order | Issue | Lane | After | Locks |
| --- | --- | --- | --- | --- |
| 1 | #31 Callie agent core | AI | #20, #27, #30 | none |
| 1 | #43 Library and fresh modes | Domain | #42, #30 | none |
| 2 | #64 Chat turns | AI | #27, #31 | migrations (M7) |
| 2 | #70 Account deletion and Plan usage | Domain | #58, #27, #41 | none |
| 2 | #45 Schedules pages | UI-2 | #43, #44, #36 | ui-shared (nav), after UI-1 releases it |
| 3 | #65 MCP server | Domain | #31, #63, and #64 merged | migrations (M8), settings, deps |
| 3 | #66 Chat screens | UI-1 | #64, #70 | ui-shared (Ask Callie bar) |
| 3 | #71 Schedule and account tools | AI | #31, #44, #70 | none |
| 3 | #32 Provider evaluation | AI | #30, #31 | settings (default model) |
| 4 | #67 Connected agents | UI-2 | #58, #65 | none |
| 1 | #68 Nutrition (Engine PR `Refs`: calculation service) | Engine | #16, #24 | none |
| 2 | #68 Nutrition (UI PR `Closes`: page, Macro Bar, Macro Mini, `read_nutrition` tool) | UI-2 | #34, #35, #31, and the Engine PR | none |

- **Merge order:** #31, #64, #65 (train M7 then M8); #66 after #64; #67 after #65.
- **Waits on humans:** before #32, pick how to pay for AI, set the spending cap, and put keys in
  `.env`; to close #32, review the sample recipes and pick the default models; after #32, a yes
  to put the keys in Secret Manager.
- **Gate, cloud (the Dec 6 date):** `https://<domain>/healthz/` is healthy on both servers; HTTP
  redirects to HTTPS; a login survives across both servers; the worker runs the smoke job on
  Cloud SQL; `/server_info/` shows only allowlisted values; `scripts/deploy.sh` redeploys
  without losing data; the seed is loaded.
- **Gate, product (Mon Dec 7):** scenarios 5, 9, 10, and 11 pass locally; #32's results table is
  in `ai.md` and the default models are set.

### Stage 7: Harden and hand off (Thu Dec 10)

| Order | Issue | Lane | After |
| --- | --- | --- | --- |
| 1 | #40 Accessibility pass | UI-1 (UI-2 fixes its own pages) | every UI issue, including #45, #66, #67 |
| 2 | #51 Hosted acceptance | Infra, with both humans | #50, #61, #32, #40, #56, #71 |

- After Dec 7 only #40, #51, and fixes merge. Each is redeployed with `scripts/deploy.sh`.
- **Waits on humans:** run scenarios 1 to 12 on the live site together; give `bherringcsuchico`
  write access; confirm the `/server_info/` redaction and the presentation slot with the
  instructor.
- **Gate (code freeze, Dec 10):** scenarios 1 to 12 recorded as passing on the live site,
  separate from local runs; no open PRs.
- **After the gate (humans):** record the demo video, submit on Canvas Fri Dec 11, delete cloud
  resources after grades post.

## Critical path

Sixteen serial merges:

#3, #4, #5, #6, #53 (or #15), #16, #54, #55, #57, #29, #30, #31, #64, #66, #40, #51

- **To Nov 29:** twelve serial merges end at #36 by two routes of equal length: the AI route
  (through #55, #57, #29, #30) and the placement route (through #54, #19, #20, #35, #60). That
  is sixteen days for twelve links: at one merge a day, four days of slack in total. A PR on either route
  that waits more than a day for review eats it.
- **Nov 30 to Dec 10:** #31, #64, #66, #40, #51 are five links in eleven days. The cloud chain
  (#48, #49, #50) is short, but waits on the domain, the school gcloud login, and certificate
  issue time.
- **Scarce resources, in order:** the migration slot (M3 to M5 sit on the path), seed review
  (two PRs by hand), and the UI lane (16 issues).
- **If the path slips:** keep the order and move freed Engine and Catalog agents onto verification so gates take hours, not days.

## Where the pipeline waits on humans

| When | What | Blocks |
| --- | --- | --- |
| Now | Merge PR #62; Anwaar's invite, pen.dev, agent; Canvas group | Stage 0 |
| Now | Answer the open questions (defaults apply otherwise) | Stage 0 |
| Stages 2 and 3 | Review the two seed PRs and set `reviewed: true` | #24; #25 and #26 |
| Stage 2 | Tunnel approval and a client connection for the spike | #63 |
| Stage 2 | Cloud choices and email provider | #46 |
| By Nov 30 | `gcloud auth login` with the school account | #48 |
| By Dec 1 | Buy the domain | #49, #61 |
| By Dec 1 | Sign up for the email provider | #61 |
| Before #32 | Pick how to pay for AI; spending cap; keys | #32 |
| To close #32 | Review sample recipes; pick default models | #32, #51 |
| Each cloud resource | A yes before it is created | #48, #49 |
| Stage 7 | Run acceptance on the live site together; instructor confirmations | #51 |
| Dec 11 | Demo video; Canvas submission | submission |

## Issue fixes

Applied Nov 13: about 20 blocker corrections, text that contradicted the docs, and three splits:
#69 sample-plan fixture (from #56), #70 account deletion and Plan usage (from #58), and #71
Callie schedule and account tools (from #31). The issues' `Blocked by` lines match this page.

## Open questions

Each has a default the orchestrator uses if nobody answers.

1. **Spike tunnel (#63).** Connecting ChatGPT or Claude before Nov 30 needs a public HTTPS URL.
   Is a temporary free tunnel to a local container acceptable? Default: yes, with a human
   starting and stopping it.
2. **Production deploys.** After Dec 6, does each redeploy need a yes? Default: no; deploy after
   each merge to `main`, and a human can roll back.

Settled Nov 13: Nutrition is in (#68), and Callie reads its computed numbers through a read-only
tool; the splits are new issues (#69, #70, #71); the seed recipes ship as one PR; merges need no human
go-ahead; the design token gaps are resolved in `design-tokens.json`.
