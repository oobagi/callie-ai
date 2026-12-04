# Build pipeline

The operating plan for the orchestrator agent that builds Callie AI from the GitHub issues.
Jaden and Anwaar make product decisions and test merged work; the orchestrator merges on its
own when a PR is green and its evidence is attached. Humans-only tasks are in
[Where the pipeline waits on humans](#where-the-pipeline-waits-on-humans). Every open issue is
required; none is stretch, and nothing is cut or deferred.

The orchestrator runs around the clock on Jaden's Mac, with pen.dev open so agents can read
`design/callie.pen`. Screenshots and recordings come from Playwright in the `capture` slot
(rule 16). Times are Pacific. Humans are around about 09:00 to 21:00; anything that waits on a
human waits overnight.

## Dates

Replanned Nov 30. The start slipped from Mon Nov 30 to Thu Dec 3, so the tail was compressed and
the end dates did not move. T0 is the orchestrator start, Thu Dec 3 morning. These are the
committed dates. Dispatch follows dependencies, so most milestones should land earlier; that gap
is the buffer for failures, not room for new scope.

| Date | Milestone | Checkpoint |
| --- | --- | --- |
| Thu Dec 3 morning (T0) | Orchestrator starts; a fresh clone passes `make setup db check` | Stage 0 |
| Thu Dec 3, end of day | Foundation | Stage 1 |
| Fri Dec 4 12:00 | Models and catalog | Stage 2 |
| Sat Dec 5, end of day | Calculation engine | Stage 3 |
| Sun Dec 6 06:00 | Edit, place, generate | Stage 4 |
| Sun Dec 6 18:00 | Live on the domain over HTTPS (certificate worst case Mon Dec 7 12:00) | Stage 6, cloud |
| Mon Dec 7 | Core flow works in the browser (verifier) | Stage 5 |
| Mon Dec 7 16:00 | Product build complete, #32 closed | |
| Tue Dec 8 morning (latest Tue Dec 8 18:00) | Product gate | Stage 6, product |
| Tue Dec 8 (latest Wed Dec 9 12:00) | #40 accessibility closed | |
| Wed Dec 9 / Thu Dec 10 morning | Bug bash A / bug bash B on the live site | |
| Thu Dec 10 | Last merge 18:00; #51 hosted acceptance 19:30; code freeze 23:59 | Stage 7 |
| Thu Dec 10 20:00 to 23:00 | Demo recorded (humans) | |
| Fri Dec 11 12:00 | Both Canvas submissions (humans). Canvas closes Sun Dec 13. | |

## Rules the orchestrator enforces

1. **Merge on green with evidence.** Squash-merge once CI passes, the diff stays inside the
   lane's paths and locks, every "Done when" item is checked, and the PR body has the evidence
   (see [Loop](#loop)). No human go-ahead. Humans test merged work, and a revert is a normal PR.
2. **One migration PR open at a time.** Only the [migration train](#migration-train) changes
   models or migrations. Any other issue that finds it needs a field stops and asks; the field
   rides the owning lane's next train slot.
3. **Ask a human first** before creating a cloud resource, spending money, exposing a local
   server on a public URL, or using a real AI API key. Everything before #32 runs with
   `AI_MODEL=test`.
4. **Locks.** Each PR body has a line `Locks: <names>` (or `Locks: none`). Never dispatch an
   issue that needs a lock an open PR holds.

   | Lock | Files | Owner lane |
   | --- | --- | --- |
   | `migrations` | every `models.py` and `migrations/` | whoever holds the train slot |
   | `settings` | project settings, root `urls.py`, `.env.example` | Infra-App (Domain until #3 merges) |
   | `deps-reqs` | `requirements*.in`, `requirements*.txt` | Infra-App |
   | `deps-tooling` | `Makefile`, `.github/`, `compose.yaml` | Infra-App |
   | `ui-shared` | `templates/base*.html`, top-level `templates/cotton/*.html`, `static/css/tokens.css`, `static/css/base.css`, token build | UI-1 |
   | `image` | `Dockerfile`, nginx config, `scripts/deploy.sh` | Infra-App |
   | `cloud` | any gcloud call that changes something, deploys included | Infra-Cloud |
   | `capture` | the one dev server plus Playwright (rule 16) | whoever is capturing |
   | `design` | `design/callie.pen` | humans only |

   - Page components in `templates/cotton/<area>/`, page styles in `static/css/pages/<area>.css`,
     and page scripts in `static/js/<area>.js` belong to the issue that makes them and need no
     lock. `base.html` loads them through `{% block extra_css %}` and `{% block extra_js %}`.
   - `cloud` has one holder at a time. Every cloud script sets
     `CLOUDSDK_ACTIVE_CONFIG_NAME=csci565`.

5. **One agent per issue or bundle**, in its own worktree, on `<type>/<issue>-<short-desc>`. PR
   title and body follow [Workflow](workflow.md#git); body says `Closes #N`. To keep PR count
   low, bundle small issues into one PR when they share a lane and locks, all their blockers
   have merged, neither changes models or migrations, and the combined diff stays reviewable
   (about 800 lines). The body closes each issue and checks each `Done when` separately.
6. **Stacking.** A lane may build its next issue on a branch stacked on its own open PR, as a
   draft PR. Drafts merge in order. A stacked migration issue stays a local branch (no PR) until
   the migration PR ahead of it merges, then it rebases and regenerates its migration.
7. **Rebase** every open branch on `main` after each merge. CI runs
   `makemigrations --check --dry-run`, so a stale branch fails loudly.
8. **Views call services.** UI agents never edit `services/` or models. A missing service
   function is a request to the owning lane, not a workaround in a view. A fix PR may touch the
   owning lane's paths when that lane is busy, with the same locks.
9. **Dispatch by dependency.** An issue starts when everything in its `Blocked by` line is
   merged, its locks are free, and, for models, its train slot is open. Stage order holds
   nothing back. In an `After` cell, a split issue's number (#31, #66, #70) means its closing
   PR has merged.
10. **Checkpoints, not gates.** Each stage's gate is a checkpoint. Once its issues merge, a
    verifier runs the checks in a reviewer slot and the orchestrator posts the evidence in the
    stage's tracking comment. A failed check becomes a bug issue ([Bug policy](#bug-policy)); it
    does not stop dispatch, except that a P0 holds the dependents of the broken issue.
11. **Stop instead of looping.** An issue gets two attempts (an attempt ends when its PR is
    green or its agent gives up). Attempt 2 of a plumbing PR switches to Codex GPT-6.1 Sol;
    attempt 2 of a UI PR stays on Fable at high effort with the reviewer's findings pinned.
    After the second failure, label it `needs-human`, comment what failed, add it to the
    [Waiting on you](#talking-to-humans) issue, and move on to other unblocked work. Stop the run when nothing is unblocked or everything left waits on a human
    (rule 3 or `needs-human`), and post what is waiting.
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
    docs recommend. Blocking findings go back to the builder (at most two fix rounds, see
    [Bug policy](#bug-policy)) and count toward rule 11's two attempts; the review summary goes
    in the PR.
14. **Models and review.** Claude and Codex are both connected in T3 Code. The orchestrator
    dispatches builders, reviewers, and verifiers with T3's `delegate_task`, each in its own
    worktree. A reviewer never runs on the model that built the PR, so no model grades its own
    work.

    | Role | Model and effort | At once | Work |
    | --- | --- | --- | --- |
    | Orchestrator | Claude Opus 5.5 | 1 | Loop, triage, merges, deploys under `cloud`, daily summary |
    | UI builders (UI-1, UI-2, UI-3) | Claude Fable 5.2 (`claude-fable-5-2`); high for #4, #33, #36, #66a, #66b, #40, medium for the rest | 2, then 3 from Fri Dec 4 | Templates, CSS, page JS, design evidence |
    | Plumbing builders (Domain, Engine, Catalog, AI, Infra-App, Infra-Cloud) | Claude Opus 5.5 medium; high for #5, #16, #19, #20, #27, #31a, #48, #49, #57, #64, #65a, #65b, #70d | the rest of the 5 | Models, services, AI, infra |
    | Overflow builder | Codex GPT-6.1 Sol | inside the 5 | Plumbing when Claude quota is tight; attempt 2 of a plumbing PR |
    | PR reviewer | Opus 5.5 high reviews Fable- and Codex-built PRs; Codex GPT-6.1 Sol high reviews Opus-built PRs and the cloud pre-exec commands | up to 3, shared with verifiers | Critical-path reviews first; UI reviews batched |
    | Verifier | Sol high for S1 to S4 and the freeze smoke; Opus high for S5 and S6 design; both at bug bash A and B | inside the 3 | Checkpoint runs; never writes app code |
    | Trivial edits | Claude Haiku 5.5 | inside the 5, short | Flag flips, frame export, one-line copy or CSS fixes |

    - No Sonnet. Expect about 265 dispatches and 410 agent-hours (range 340 to 520), about 75%
      on Claude.
    - If a Claude window passes 80%, the next plumbing builder runs on Sol and its reviewer on
      Opus. If Fable is unavailable, a UI PR builds on Opus 5.5, says so in the PR, and gets a
      Sol reviewer. If one provider is down, keep going on the other and note it in the PR.

15. **Capacity.** At most 5 builders and 3 reviewer or verifier slots run at once, plus the
    orchestrator (9 sessions at peak).
    - A builder holds a slot only while it builds or fixes. Waiting for review, CI, a human yes,
      or cloud provisioning releases the slot ("parking"); the orchestrator resumes the same
      thread with SendMessage later.
    - When more than 5 builders are ready: (1) critical path, (2) items with a human wait in the
      next human block (cloud yes batches, #63's client step, account setup), (3) the rest, oldest
      unblocked first. A running agent is never preempted. A P0 bug jumps to tier 1.
16. **Evidence.** At T0 one agent exports every frame in [Design screens](#design-screens),
    light and dark, through the pencil MCP to `~/.cache/callie/frames/`, so evidence never waits
    on pen.dev.
    - Builders test in their own worktree with pytest and the Django test client, without a dev
      server.
    - Screenshots and recordings happen only while holding `capture` (about 15 to 20 minutes):
      start `runserver`, run `scripts/capture.py` (390 and 1440 wide, light and dark, a short
      recording), close Playwright, release.
    - `gh` cannot attach images, so evidence images go to an orphan `evidence` branch (never
      merged) and the PR body links them with `?raw=true`.

### Loop

1. `git fetch`; list open PRs and their `Locks:` lines; list merged issues. The orchestrator
   rebuilds its state from GitHub this way, so a restart loses nothing. Pick up human replies
   (see [Talking to humans](#talking-to-humans)) before dispatching anything new.
2. List every issue whose blockers are merged and whose locks are free. Fill free builder slots
   in priority order (rule 15). Assign each on GitHub and dispatch one agent with the issue, the
   spec pages it links, its frames from [Design screens](#design-screens), and its lane's row
   from [Lanes](#lanes).
3. When a PR is green: run the review (rule 13), check the diff stays inside the lane's paths
   and declared locks, run the issue's "Done when" list, and attach evidence to the PR body:
   test output; for UI, screenshots in light and dark at 390 and 1440 wide next to the matching
   frame export, plus a short screen recording of the flow (rule 16); once the site is live, a
   link to the deployed page.
   Then set the PR's Status line ([template](../.github/pull_request_template.md)) to Ready,
   Needs a human, or Blocked.
4. Squash-merge and post a one-line summary for the humans: PR link, what changed, what to
   try.
5. After merge: rebase open branches, release locks, run any checkpoint whose issues are now
   all merged, triage new bugs, re-run step 2.
6. Once a day, post: merged, stuck, next, open P0 and P1 bugs, and days of slack on the
   critical path.

### Talking to humans

- **One inbox.** The orchestrator keeps one pinned issue, "Waiting on you". Each open hold
  is one line: who (Jaden or Anwaar), what to decide or do, a link to the PR or issue, what
  it blocks, and the latest time before the schedule slips. It removes a line once the hold
  is answered.
- **Pings.** When a hold is added, the orchestrator comments on the held PR or issue
  mentioning the person it needs (`@oobagi` for Jaden, `@aakhan10` for Anwaar), which sends a
  GitHub notification, and sends a push notification from its session. It does not ping for
  merges or for work that keeps moving.
- **Summaries.** The one-line merge notes and the daily summary go in the orchestrator's T3
  thread, and the daily summary is also a comment on the "Waiting on you" issue.
- **Answering.** A human answers by commenting on the held PR or issue, then removing the
  `needs-human` label (or replying in the orchestrator's thread). The next loop reads the
  comment and re-dispatches with it as the first instruction. A comment like "revert" or
  "redo: ..." on a merged PR becomes a new fix issue.
- **Holds never stop the run.** Only the held issue and the issues blocked by it wait; every
  other unblocked issue keeps going. The run stops only when everything left is waiting on a
  human.

## Lanes

Nine lanes. Only 5 builders run at once (rule 15), so lanes take turns. Apps are the five from
[Architecture](architecture.md#application-layout): `accounts`, `catalog`, `planning`,
`rotation`, `ai`. `config/` below means the Django project package #3 creates.

| Lane | Owns | Issues, in order |
| --- | --- | --- |
| **Domain** | `config/` until #3 merges; `accounts/`; all `models.py`, `migrations/`, `fixtures/` in `catalog/`, `planning/`, `rotation/`; `rotation/services/` | #3, #5, #6, #53, #69, #41, #42, #44, #43, #70d, #65a, #65b |
| **Engine** | `planning/services/` (quantities, graph, batches, prep, shopping, warnings, edits, placement, library, nutrition) and their tests | #14, #15, #16, #54, #18, #55, Refs 59, #19, #20, #68e, #56; then verification and fixes |
| **Catalog** | `seed/`, `catalog/seed/` (validators), `catalog/services/`, `catalog/management/commands/load_seed.py`, `tests/acceptance/` | #21, #22, #24, #23, Refs 34, #25 and #26, acceptance specs; then verification and fixes |
| **AI** | `ai/` (models, run jobs, agent, tools, generation, eval) | #27, #28, #57, #29, #30, #31a, #31b, #64, #71, #32a, #32b |
| **Infra-App** | `settings`, `deps-reqs`, `deps-tooling`, `image` locks; worker; capture tooling | #46, capture tooling, #47, #7, #63, CI e2e job, `/mcp` route (`Refs #65`) |
| **Infra-Cloud** | `cloud` lock; cloud scripts and `docs/deploy.md` | #48, #49, #50, #61, #51 |
| **UI-1** | `templates/`, `static/`, and each app's `views.py`, `urls.py`, `forms.py`, for its issues; holds `ui-shared` | #4, #4b, #34, #59, #37, #36, #66a, #66b, #40 |
| **UI-2** | same paths, for its issues | #33, #58, #35, #60, #45, #67 |
| **UI-3** | same paths; opens Fri Dec 4; leaf pages only | #38, #39, #68u, #70u; then UI fixes |

- Splits change PR shape only. #69, #70, and #71 were split from #56, #58, and #31. These ship
  in two PRs: #31a/#31b, #32a/#32b, #65a/#65b, #66a/#66b, #68e/#68u, #70d/#70u, and the service
  PRs Refs 34 (Catalog) and Refs 59 (Engine) ahead of the #34 and #59 pages. The first PR says
  `Refs #N`, the last says `Closes #N`. #31b says `Refs #68` (it ships `read_nutrition`); #68u closes #68.
- #4b (`Refs #4`) takes `ui-shared` once so later pages don't. Capture tooling is an Infra-App
  PR with no issue.
- #65 lives in `accounts/models.py` (ConnectedAgent), `accounts/views.py` and
  `templates/oauth2_provider/` (Connect agent), `ai/mcp/`, and root `urls.py` under `settings`.
  It changes nginx only through the Infra-App `/mcp` route PR, which merges first.
- A lane with nothing ready takes verification, fix, and `chore/sweep-<area>` work. Engine and
  Catalog become the verification and fix lanes once their issues merge.

### Handoff contracts

A downstream lane starts only when the interface is on `main`. Signatures come from each
issue's Result line; a change to one after merge needs a note to every consumer lane.

| Provider | Interface on `main` | Consumers |
| --- | --- | --- |
| #3 | Five empty apps; `.env` settings; custom `User`; root `urls.py` that includes one `urls.py` per app; green CI | everyone |
| #4 | `base.html`, cotton controls, token CSS, light/dark switch; a named placeholder route for every nav target, so later pages replace view bodies and never touch root URLs or the base template | all UI issues |
| #4b | Search Field, Segmented Tabs, Empty State, Date Picker, Number Stepper, Toggle Row; nav entries for every section; Callie hooks: `{% block callie_bar %}`, `callie_context` set by `CallieContextMixin`, the `callie:changed` event, `data-callie-refresh` regions | every page from #34 on, #66a |
| #5 | `Household`, `HouseholdMember`; `OnboardingAnswers`, `create_account(answers, email, password)`; household-from-session helper; cross-household 404; revision-check helper; `display_units` and theme in template context | #6, #27, #28, #33, #63, every service |
| #6 | Catalog models: `Ingredient`, `Equipment`, `StorageRule`, `Recipe`, `RecipeVersion`, `RecipeIngredient`, `RecipeComponent`, `PrepStep`, `FavoriteRecipe` | #15, #23, #53, Refs 34 |
| #14 | `Quantity`, `format_quantity(amount, dimension, units)`, display template tag | #15, #34, all pages with amounts |
| #15 | `validate_graph(version)`, `flatten(version)`, topological-order helper | #16, #28, #29, #55 |
| #23 | `manage.py load_seed` (and `--check`) | #26, #28, #34 |
| #53 | Plan models; `loaddata workflow` fixture | #16, #27, #41, #69 |
| #69 | `loaddata sample_plan` (inputs only) and a test helper that builds a dated plan from it | every Engine test, UI page work |
| #16 | `PlanView` (saved plans, drafts, dated plans); `compute_batches(view)`; `rebuild_batches(plan)` | #54, #18, #55, #68e |
| #54 | `rebuild_prep(plan)`, `compute_prep(view)`, `set_prep_check(task, checked, actor)` | #55, #19, #39, #56, #31b |
| #18 | `rebuild_shopping(plan)`, `household_shopping(household, start, end)`, `grocery_estimate(template)`, `set_item_checked`, `set_user_amount`, `add_custom_item` | #19, #38, #57, #59, #31b |
| #55 | `plan_warnings(plan_or_view)` | #20, #29, #35, #37, #39, #42, #59 |
| Refs 34 | `catalog/services/recipes.py`: `create_private_version`, rename and retag a household ingredient, `toggle_favorite`, `recipe_list` | #34 |
| Refs 59 | `planning/services/library.py`: duplicate, favorite, archive, list with next use | #59 |
| #19 | `Actor`; `apply_edit(plan, op, revision, actor)` (add meal included); `undo(plan, revision, actor)`; `recalculate(plan)` | #20, #31, #37, #64 |
| #20 | `preview_placement(...)` with warnings, `apply_placement(preview, choices)`, `remove_plan`, `save_to_library` | #31, #35, #37, #42, #43, #60 |
| #7 | Worker, periodic-task registration, htmx polling pattern | #27, #42 |
| #27 | `GenerationRun`; `PlanRequest`; `start_run(household, kind, request)` and `start_run(..., wait=True)`; `record_usage(run, usage)`; agent factory that returns the test model when `AI_MODEL=test` and accepts a per-agent FunctionModel; `AI_TEST_DELAY_MS`; run states | #28, #57, #30, #31, #43, #64, #70 |
| #28 | `build_snapshot(household, request)`, `shortlist(snapshot)`; consumes `PlanRequest` | #57 |
| #30 | `draft_preview(run)`, `save_draft(run)`, `discard_draft(run)` | #36, #43, #31 |
| #31a, #31b | Shared tool set (read, plan edits, library and calendar, shopping, household, build a plan, heavy work, `read_nutrition`); turn Undo | #64, #65, #32 |
| #64 | `Conversation`; `start_turn(conversation, text, context)`; confirm and cancel; `callie_budget_left(household)` | #66, #70u |
| #70d | `delete_account` | #66b, #70u, #71 |
| #65a | `revoke_connected_agent(user, agent_id)`; account deletion revokes every token | #65b, #67 |
| #41, #42, #44, #43 | `entry_for_week`, `row_weeks`; `place_rotation_weeks(today)`; `skip_week`, `unskip_week`, `turn_on`, `turn_off`, `add_to_rotation`, `remove_entry`, `move_entry`; `approve_rotation_draft(run)` | #45, #71 |
| #47 | Production image, `/healthz/`, `/server_info/` | #63, #48 |
| #63 | Written decision: MCP and OAuth libraries; Gunicorn or a second ASGI process | #65, #49 (process shape) |

### Migration train

The only PRs that change models, strictly in this order. One open at a time.

| Slot | Issue | Adds | Lane |
| --- | --- | --- | --- |
| M1 | #3 | `User` | Domain |
| M2 | #5 | `Household`, `HouseholdMember` (and allauth) | Domain |
| M3 | #6 | Catalog models, plus the household owned-equipment link | Domain |
| M4 | #53 | Plan models | Domain |
| M5 | #27 | `GenerationRun`, with its draft link to `PlanTemplate`, and `PlanChange.run` | AI |
| M6 | #41 | `Rotation`, `RotationEntry`, `RotationRun`, and any missing planning field | Domain |
| M7 | #64 | `Conversation`; turn fields on `GenerationRun` | AI |
| M8 | #65a | `ConnectedAgent` (and the OAuth provider app) | Domain |

- A missing field rides the owning lane's next train slot, never a new slot. Missing planning
  fields ride M6.
- From Sun Dec 6, when the site is live, every migration is additive only. M7 and M8 already
  are.
- Third-party apps that bring their own tables (#7 procrastinate, #5 allauth, #65a OAuth) hold
  the `settings` and `deps-reqs` locks while open.

**Train reviewer checklist.** The reviewer of each train PR checks every line for its slot:

- **M1 #3:** `User` email unique case-insensitively (a `Lower("email")` UniqueConstraint).
- **M2 #5:** Household and HouseholdMember store every answer in
  [onboarding steps](onboarding.md#steps): planning goals, meal occasions and snack count,
  dietary patterns (firm or preference), allergens and exclusions per person and household with
  "unanswered" distinct from "none known", dislikes, cuisines and description, cook days,
  Effort (low/medium/high), repeat tolerance, intentional leftovers. A typed
  `OnboardingAnswers` and `create_account(answers, email, password)`. Owned equipment is #6's
  link, not a Household field.
- **M3 #6:** stable slugs on Ingredient, Equipment, StorageRule, and Recipe, unique where owner
  is null; Recipe provenance; `RecipeVersion.content_hash`; Ingredient aliases, exclusion tags,
  category, unit dimension, FDC ID and FDC data type; Recipe kind, yield amount and output
  dimension, required equipment, storage rule FK, cuisine and dietary tags; PrepStep order,
  dependencies, active and hands-off minutes; household owned-equipment link declared in
  `catalog/`.
- **M4 #53:** MealAllocation with nullable `meal` and `batch` and an exactly-one check; Meal
  `frozen`; PrepTask kind (step or thaw) with the thaw meal FK; ShoppingItem name, user amount,
  checked; `revision` on MealPlan and PlanTemplate; unique (plan, recipe version, cook date) on
  CookingBatch; unique (batch, step) and, for thaw tasks, (batch, meal) on PrepTask; partial
  unique (plan, ingredient, unit dimension) on ShoppingItem; nullable `MealPlan.placement_key`
  unique per household. **No** `PlanChange.run` and **no** rotation FK.
- **M5 #27:** nullable `PlanChange.run`; `draft_meta` JSON; tool-call log (tool, arguments,
  result, caller); pending-confirmation field; `record_usage`; exported `PlanRequest`; agent
  factory that accepts a per-agent FunctionModel under `AI_MODEL=test`; `start_run(...,
  wait=True)` queues behind the household lock.
- **M6 #41:** one Rotation per household with on/off and `started_on`; RotationEntry with
  `position` and exactly one of a PlanTemplate or a Callie request (prompt, days, meals);
  RotationRun `skipped` and the four results; `RotationRun.meal_plan` (one-to-one, nullable)
  and `RotationRun.generation_run` (nullable), with no FK on MealPlan
  ([Data model](data.md#entities)).
- **M7 #64 and M8 #65a:** as issued; `callie_budget_left(household)`;
  `revoke_connected_agent`; account deletion revokes tokens.

## Design screens

Every UI issue builds from named frames in `design/callie.pen`. Agents read them with the pencil
MCP on the copy open in pen.dev (`get_app_state` lists frames; read or export a frame by its node
ID) and never edit the file (the `design` lock). The file has pages: Foundations, Components, Mobile app,
Desktop app (each with landing, sign up and log in further down), States (every empty and error
state), Popups (every dialog, sheet, and menu), Settings (every settings and account screen), App
map, Research. On the Mobile app and Desktop app pages each frame's
dark copy sits right below it; the Popups page keeps its dark copies in a block below the light
ones, the Settings page to the right, and the States page below the board. Shared controls are on the Components page. The PR evidence in loop step 3
puts the app screenshot next to an export of the same frame.

| Issue | Desktop frames | Mobile frames | Key components |
| --- | --- | --- | --- |
| #4 Base layout | Landing `CVmAC`, Not found `b6XwT2`, Something went wrong (States `dkJSK`) | Landing `DpjwC`, Menu `XHcwT` (opened by the menu button), Not found `Q52Xny`, Something went wrong (States `dkJSK`) | Sidebar `MonSm` (signed-in desktop nav), Navbar `wjcyi` (signed-out pages only), Account Menu `Xoh36`, Mobile Top Bar `E2v97I` and `/Detail` `zOXRG` (menu button on top-level pages; its Callie button `nYqFP` stays hidden because Ask Callie is always docked), Site Footer `G6h9v`, Button/Primary `a3yBr0`, Secondary `dkxuO`, Ghost `v5MmJ`, Icon `k4xdty`, Input `W370QN`, Chip `J7WEPR`, Selection Row `KKHj2`, Checkbox `eDZDR`, Select `offov`, Alert `ueRW2`, Toast `zW1w7`; Dialog `R5c2x`, Sheet `tb9El`, Menu `MlAIm`, Menu Item `J6GQs` (Components board Callie · Popups `W0rQed`); every empty and error state on the States page (board `LwUBU`) Also (desktop): Something went wrong `j4bCEh` (States). |
| #5 Accounts | Log in `i8FiQu`, Reset password `WjrBJ`, Set new password `E6YNA`, Reset link expired `xNupn`, Log in · Password changed `wllPH`, Email verified `cekHj`, Email link expired `kD3wP`, Logged out (States `R4o2hE`) | Log in `r1hhV7`, Reset password `wRxmS`, Set new password `SkLPv`, Reset link expired `tNt8W`, Log in · Password changed `H8Pbbo`, Email verified `r2kNf`, Email link expired `h4ZiP6`, Logged out (States `R4o2hE`) | Password Field `P4lfF`, Form Error Summary `k8gcIW` Also (desktop): Logged out `J0PZC` (States). |
| #33 Onboarding | Onboarding · Intro `A6KiCR`, Account `qU8mg`, Household `DebWc`, People `NAzeb`, Goals `pU8Qu`, Meals `HEJIg`, Diet `DMbii`, Allergens `Lf7gE`, Dislikes `NiB4U`, Cuisines `bUUl7`, Cooking `t491Yq`, Repetition `XTRz4`, Review `tp4tC`, Done `gBlQf` | Onboarding · Intro `B4JHD`, Account `Asl0W`, Household `oVxH6`, People `EV6B5`, Goals `hhUuW`, Meals `Z6dQ1`, Diet `IMU7M`, Allergens `QK5Bq`, Dislikes `bggzN`, Cuisines `BUGvE`, Cooking `oy2aM`, Repetition `q3JRps`, Review `Dc7rd`, Done `qZIh3` | Onboarding Header `y3cUfM`, Onboarding Footer `qSxqn`, Mobile Onboarding Footer `Kz9nV`, Progress Bar `tbHBS`, Eater Row `SByHj`, Chip Input `unWbT`, Callie Prompt `uramP` |
| #34 Recipes | Recipes `j8qlZ`, Recipe `p9cguf`, Recipe · Edit `BIV5d`, Recipe · New `vikrt`, Ingredient · Edit `y7t1M5`, No matches (States `b3Dhd`) | Recipes `jMRqH`, Recipe `SMxx7`, Recipe · Edit `dEJrv`, Recipe · New `aGO1o`, Recipe · Steps tab `AC9GW`, Ingredient · Edit `B3CTg`, No matches (States `b3Dhd`) | Recipe Card `uN4xU`, Ingredient Row `tg2W3`, Recipe Step `XoqFZ`, Storage Card `sc36v`, Equipment Item `plQzr`, Search Field `hIOrD` Also: Recipes · Search · Keyboard `JzlCa` (phone). Also (desktop): Recipes · No matches `NxAy1` (States). |
| #35 Planner | Planner `yjZm7`, Planner · Empty `ozp5h`, Planner · Cook day `BKT0K`, Nothing on this day (States `sjTbF`) | Planner `M0Fuzq`, Planner · Cook day `tptMY`, Planner · Empty `Fd4k6`, Nothing on this day (States `sjTbF`) | Meal Card `ew0uk`, Calendar Day `L43d9h`, Meal Chip `Ylt9P`, Cook Day Chip `ZZ6sB`, Date Navigator `SiiLX`, Mobile Week Strip `vtC8D`, Mobile Meal Row `gqj0p`, Empty State `HME7l`; Meal ⋯ menu and meal popups are under #37 Also: Planner · Account menu `LzoZ1` (desktop); Planner · Callie working `t1ssoh`, Callie reply waiting `ALQMI`, Callie changed `ONqq5` (phone). Also (desktop): Planner · Nothing on this day `mSpGX` (States), Planner · Callie working `TElpz`, Callie reply waiting `TY8WF`, Callie changed `vMDiX`. Also: plan bar cases (part of a week, two plans, overlapping with "+1" and This week's plans popup, across weeks, no plan): States Section · Plan bar `FVtxf`. |
| #36 Generation | New plan `E1j3SM`, Generating `BVdQl`, Plan preview `rHyHz`, Generation failed `V5K9N`, Plan preview · Menu `O5Wsas`, Plan preview · Discard `DAj9A`, New plan · Dates `xo4pr`, Meals `K7Ep7`, Cook days `OQP0a`, Callie unavailable (States `a6yvT`), Plan limit reached (States `id9hZ`), Already making a plan (States `Wm5x1`) | New plan `Su2DB`, Generating `l5yPar`, Plan preview `dbKXj`, Generation failed `cWsgf`, Plan preview · Menu `lupUZ`, Plan preview · Discard `M33sS`, New plan · Dates `KkiER`, Meals `iXkAM`, Cook days `xJShx`, same three States frames | Generation Progress `QVz6h` Also: Plan preview · Checks expanded `BHENM` (desktop), `e8Duk7` (phone); Confirmations row on Popups: Save `BJobE`/`iUICy`, Save and add to rotation `y5dfij`/`RBxH7`. Also (desktop): Plan limit reached `CdOyG`, Already making a plan `pSoU1` (States). |
| #37 Plan editor | Plan `IwYgc`, Plan · Dated `btkKj`, Plan · Remove `hM3KM`, Plan · History `d5MCR0`, Plan · Add a cook day `XddbY`, Plan · Move meal (saved) `fjcb8`, Calendar · Meal menu `PrUUb`, Meal deleted `HXWOs`, Servings `NXLon`, Eaters `tcsRU`, Move meal `e3fzZ`, Add a meal `niCQQ`, Recipe picker `keeXM` | Plan `K0LOfQ`, Plan · Dated `EKmFD`, Plan · Dated · Menu `L3De2`/`X2FnpT`, Plan · Remove `Bs79Z`, Plan · History `t0YAT`, Plan · Add a cook day `UeKkT`, Plan · Move meal (saved) `cu7xV`, Calendar · Meal menu `ASlkz`, Meal deleted `QKNj5`, Servings `ikSCN`, Eaters `oiGDS`, Move meal `s7JQQ8`, Add a meal `UNUpv`, Recipe picker `VKVkA` | Edit Bar `D6HZ2`, Meal Slot Row `CvX6R`, History Item `M1LKvi`, Segmented Tabs `Cenlc`, Plan Actions Menu `l09Nt` (More button); Popups page |
| #38 Shopping List | Shopping `qiWZm`, Shopping · Several cook days `H55oEd`, No cook day ahead `fkUtp`, Edit amount `HBK2b`, Add item `G9q4k`, Nothing to buy (States `rLpYV`) | Shopping List `u9RUn`, Shopping · Several cook days `G4gCAn`, No cook day ahead `hqJ6h`, Edit amount `nNQ2b`, Add item `dvcSv`, Nothing to buy (States `rLpYV`) | Shopping Category `d796EX`, Shopping Item `JYde9` Also: Shopping · Add item · Keyboard `t1l4K` (phone); Confirmations: add item `oHc3b`/`n3dVPC`. Also (desktop): Shopping · Nothing to buy `S0Fh3` (States). |
| #39 Prep | Prep `HmOXr` | Prep `Tii8Z` | Prep Summary `NOtEn`, Prep Step `b4cGf`, Equipment Tile `MdJSh`, Ingredient Tip `OW0gE` Also: Prep · Done `pWm2Q` (desktop), `eut3c` (phone); Prep · Ingredient amount `jb5KR` (phone). No time warnings. Also (desktop): Prep · Ingredient amount `JK5DO`. |
| #45 Rotation | Rotation `LZUGa` (dark `X6TsNr`), Rotation · Off `z9bv9F`, Rotation · Draft waiting `JdcPK`, Rotation · Empty `nvKZd`, Rotation · Row menu `PJ6Ab`, Row menu · Skipped week `Uqf70`, Add a plan picker `tapni` (dark `SQYyb`), New plan from Callie `wxARk` (dark `e1vqbo`), Skip a week on the planner `Z1VRri`, Past weeks `eUwJ1`, Rotation empty (States `HlYU0`) | Rotation `f8rAfF` (dark `o01m0c`), Rotation · Off `H4qK0W`, Rotation · Draft waiting `RE7nM`, Rotation · Row menu `J8BxW`, Row menu · Skipped week `QyEez`, Add a plan picker `dkKjO` (dark `r6G7UK`), New plan from Callie `Z61kna` (dark `yTFgH`), Skip a week on the planner `sEAIm`, Past weeks `yp9vT`, Rotation empty (States `d2ebxp`) | Rotation rows, switch, and Add a plan row (page frames), Rotation Item `sntzm`. Also: Add to rotation toast; Save and add to rotation confirm `y5dfij`/`RBxH7` (Popups). Also: Rotation · Week failed desktop `V8bmq` / phone `yTNIY`; Planner · Rotation draft waiting desktop `DDia8` / phone `T2WJDq`; Planner · Rotation week failed desktop `T7Xtv3` / phone `jj8vu`. |
| #58 Settings, #67 Connected agents, #70 Deletion and usage | Settings `yZEE2`, Delete account `Cxu4N`, Settings page: Household `n9oNzH`, People `Lgaye`, eater edit `K44lQU`, Add person `BjsXm`, Remove eater `uAfe5`, Diet `J8hax`, Remove firm rule `HoFAC`, Allergens `P7jUM`, Dislikes `jt04t`, Cuisines `MvNVM`, Equipment `R4qP0`, Cook days `kL8ZK`, Planning goals `K3Sa5`, Meals and snacks `fBJ1r`, Repetition `NAkhX`, Effort `BlSts`, Email `EGcZ2`, Check inbox `KPhaM`, Password `z6eOq`, Save failed `B5fZj0`, Discard changes `GjfP7`, Callie plan `xu8M3`, Use your own agent `y506SW`, Revoke agent `NJO1n` (each edit screen also has a "· Saved" frame) | Settings `DXOT3`, Settings · Plan and agents `nita8` (scrolled), Delete account `hzdtt`, Settings page: Household `fdZO6`, People `e3xr1`, eater edit `jlvqH`, Add person `ci4T1`, Remove eater `OnFyQ`, Diet `rlS5F`, Remove firm rule `EKMyT`, Allergens `IYeJK`, Dislikes `HDjKj`, Cuisines `fVqdG`, Equipment `fqFfS`, Cook days `FT9Cp`, Planning goals `etHNz`, Meals and snacks `Uaajm`, Repetition `dezsG`, Recipe complexity `t5AoTW`, Email `u4YlQJ`, Check inbox `POend`, Password `TvKTs`, Save failed `zQNGb`, Discard changes `yf6rH`, Callie plan `LJOv1`, Use your own agent `N8E9HO`, Revoke agent `VWpVH` | Toggle Row `NB6xM`, Number Stepper `pnw4f`, Password Field `P4lfF` |
| #59 Saved plans | Saved plans `aQ5L6`, Plan `IwYgc`, Plan · Menu (saved) `nyLbY`, Plan · Archive in rotation `dWdwR`, None yet (States `XhNCG`) | Saved plans `xuUfK`, Plan `K0LOfQ`, Plan · Menu (saved) `jMKRD`, Plan · Archive blocked `x41Z1H`, None yet (States `XhNCG`) | Saved Plan Card `zwR4P`, Search Field `hIOrD` Also: States page section Saved plans · Search and filters `Y9eyW` (no results, no favorites, no drafts, no archived); Confirmations: Duplicate `H6madF`/`E060Z6`, Archive `F2dhv`/`hh1wF`, Favorite `OhnQK`/`Xy7y3`. Also (desktop): Saved plans · None yet `AWOyH` (States). |
| #60 Placement | Recipe · Clash `kKsYV`, Calendar · Place recipe `M6T1o`, Place recipe (taken slot) `N2mdx`, Place plan `g2uVA0`, Clash popover `LwEIJ`, Fridge life warning `l9xjo`, Diet warning `o7DoF` | Recipe · Clash `xjquG`, Calendar · Place recipe `XGbol`, Place recipe (taken slot) `pUEzF`, Place plan `md96K`, Clash popover `savKo`, Fridge life warning `Y7wQYU`, Diet warning `klow0` | Clash Dialog `BCaI6`, Date Picker `bKMcT`, Meal Slot Picker `iSpvM`; placement uses a week grid showing existing meals Also: Confirmations: Place `BU6is`/`OyUXq`. |
| #65 MCP sign-in | Connect agent `K7iSw` (next to Log in) | Connect agent `FQTfT` | Selection Row `KKHj2` and `/Selected` `OTdI0` |
| #66 Chat | Callie `wHKOq`, Callie · Confirm `QdQeO` (floating panel over the Planner), Callie · Minimized `hri5u`, Callie · Left `b4eFV` (panel on the left over a Recipe), Callie · Narrow window `zzbv7` (below 1200 px) | Callie `yvvjX`, Callie · Confirm `kCzL2` | Callie · Chat Components board `VYnPs`: Chat/User Message `LYd1e`, Chat/Callie Message `sjMTN`, Chat/Step `ita9q`, Chat/Change Summary `kazjl`, Chat/Change Row `L9Kmyp`, Chat/Confirm Card `rbEvZ`, Chat/Header `w9qNf` (centered avatar; Move and Minimize on desktop; no usage in the chat), Chat/Context Chip `l3zK7`, Ask Callie Dock/Status `UkPS0` (minimized), ⌘K hint on desktop docks; limit and failed-turn states on the same board; Ask Callie Dock `MwmRn`; Live Update Banner `b6EBL` on the Callie · Plan menu and live updates board `UjAsY` Also: Desktop Callie · Minimized · Reply waiting `NXZdX`, First open `SxEFq`, Menu `BsVX4`; Mobile Callie · First open `YRnqe`, Menu `liOwd`, Typing (keyboard) `joynG`. The What changed card has one Undo. Also (desktop): Callie is unavailable `htOhu` (States); Planner · Callie working `TElpz`, reply waiting `TY8WF`, changed `vMDiX`. |
| #68 Nutrition | Nutrition `n3Vx1I` (You), Nutrition · Everyone `FhUSD`, Nothing planned (States `tRQeI`), No data (States `pygZf`), Not on any meals (States `M7qjs`) | Nutrition `zKaFf`, Nutrition · Everyone `E74cS`, same three States frames | Macro Bar `I8y8Uv`, Macro Mini `l30TA` Also (desktop): Nutrition · Nothing planned `ie9x4`, No data `eVHPa`, Not on any meals `xAhbb` (States). |
| #40 Accessibility | Every frame above, light and dark | same | |

## Stages

Each issue is listed once, in the stage it must merge by. Dates are the committed checkpoint
dates. "After" lists the merged issues it needs and matches the issues' `Blocked by` lines.

### Stage 0: Ready (orchestrator start, Thu Dec 3 morning)

- **Waits on humans:** the "Before the orchestrator starts" rows in
  [Where the pipeline waits on humans](#where-the-pipeline-waits-on-humans).
- **At T0 (no human):** the Stage 0 check, bug labels, the `evidence` branch, the frame
  pre-export, and the capture tooling PR.
- **Gate:** `make setup db check` passes on a fresh clone.

### Stage 1: Foundation (Thu Dec 3)

| Order | Issue | Lane | After | Locks |
| --- | --- | --- | --- | --- |
| 1 | #3 Project skeleton | Domain | none | migrations (M1), settings, deps-tooling |
| 1 | #21 Seed format | Catalog | none | deps-reqs |
| 2 | #4 Layout and controls | UI-1 | #3 | ui-shared |
| 2 | #14 Quantities | Engine | #3 | none |
| 2 | #22 Seed validators | Catalog | #3, #21 | none |
| 2 | #47 Production image | Infra-App | #3 | image, settings, deps-tooling |
| 2 | Capture tooling (no issue) | Infra-App | #21 | deps-reqs |
| 3 | #5 Accounts | Domain | #3; PR opens after #4 and #47 merge | migrations (M2), settings, ui-shared |
| 3 | #7 Worker | Infra-App | #4, #5 | settings (plus deps-tooling if it adds `make worker`) |

- **Parallel and safe:** #3 holds `deps-tooling` and #21 holds `deps-reqs`, so they run
  together. Domain pre-builds #5 on a local branch while #4 and #47 are open.
- **Merge order:** #3, #21, then #4, #14, #22, #47, capture tooling in any order, then #5,
  then #7.
- **Gate (S1):** `runserver` boots on `make db`; `/` and `/about/` render in light and dark;
  join, login, logout, and console-email reset work; another household's ID returns 404 in
  tests; the worker runs the smoke job; the built image answers `/healthz/` with 200; CI green
  on `main`.

### Stage 2: Models and catalog (Fri Dec 4 12:00)

| Order | Issue | Lane | After | Locks |
| --- | --- | --- | --- | --- |
| 1 | #6 Catalog models | Domain | #5 | migrations (M3) |
| 1 | #24 Ingredient content | Catalog | #22 | none |
| 1 | #33 Onboarding | UI-2 | #4, #5, #6 | none |
| 1 | #4b Page controls and Callie hooks (`Refs #4`) | UI-1 | #4 | ui-shared |
| 1 | #63 MCP spike | Infra-App | #47, #5 | none (branch is thrown away; only the note in `ai.md` merges) |
| 1 | #46 Cloud plan | Infra-App | none | none (docs only, nothing created) |
| 2 | #53 Plan models | Domain | #6 | migrations (M4) |
| 2 | #15 Component graph | Engine | #14, #6 | none |
| 2 | #23 `load_seed` | Catalog | #22, #6 | none |
| 3 | #27 AI jobs | AI | #7, #5, #53 | migrations (M5), settings |
| 3 | #69 Sample-plan fixture | Domain | #53 | none |

- **Parallel and safe:** the train (#6, #53, #27) is serial; Domain pre-builds #53 on a local
  branch while #6 is in review, and AI pre-builds #27 the same way. Everything else touches
  services, seed files, or templates only.
- **Merge order:** #6, then #53, then #27. Others whenever green.
- **Waits on humans:** Jaden's #63 client step and #46 picks. The #24 data is reviewed by an
  agent ([Seed pipeline](recipes.md#seed-pipeline)), not a human.
- **Gate (S2):** `loaddata workflow` and `loaddata sample_plan` load; `load_seed` loads the
  reviewed ingredients, equipment, and storage rules and a second run creates nothing; graph
  tests pass; onboarding ends with an account and household; a test-model run goes queued,
  running, ready; the #63 decision is written in `ai.md`.

### Stage 3: Calculation engine (Sat Dec 5)

| Order | Issue | Lane | After | Locks |
| --- | --- | --- | --- | --- |
| 1 | #16 Servings and batches | Engine | #15, #53, #69 | none |
| 1 | #25 Starter components and #26 Starter dishes, one PR | Catalog | #23, #24 | none |
| 1 | #28 Request snapshot | AI | #5, #23, #15 | none |
| 1 | Refs 34 Recipe services | Catalog | #6 | none |
| 1 | #34 Recipes pages | UI-1 | #4, #23, #14, Refs 34 | none |
| 1 | #58 Settings (part a: fields, units, theme, timezone, password) | UI-2 | #33 | none |
| 1 | #41 Rotation models | Domain | #53; PR opens after #27 merges | migrations (M6) |
| 2 | #54 Prep tasks | Engine | #16 | none |
| 2 | #18 Shopping list | Engine | #16 | none |
| 3 | #55 Warnings | Engine | #54 | none |

- **Parallel and safe:** Engine is one serial chain in `planning/services/` (stack #54 and #18
  on #16). The others are in `seed/`, `catalog/services/`, `ai/`, page templates, and
  `rotation/`.
- **Merge order:** #16, then #54 and #18, then #55. #41 takes the train slot after #27.
- **Waits on humans:** none. A reviewer agent on a different model checks the one
  seed-recipes PR (all 48 recipes, closing #25 and #26) and sets `reviewed: true`; a verifier
  checks the #16 golden numbers against the spec examples.
- **Gate (S3):** on the sample plan, one 1,000 g rice batch feeds two meals, raw rice is one
  shopping line, prep order puts rice before the bowls, a meal past fridge life is frozen with a
  thaw task, and the unfreezable meal warns; `/recipes/` lists seeded recipes; Settings switches
  units and theme without changing stored values.

### Stage 4: Edit, place, generate (Sun Dec 6 06:00)

| Order | Issue | Lane | After | Locks |
| --- | --- | --- | --- | --- |
| 1 | #19 Edits and Undo | Engine | #54, #18 | none |
| 1 | #57 Plan generation | AI | #27, #28, #16, #18 | none |
| 1 | Refs 59 Library services | Engine | #53 (stacked on #55) | none |
| 1 | #59 Saved plans and plan page | UI-1 | #4, #18, #55, Refs 59; #41 on `main` before the PR opens | none |
| 1 | #38 Shopping page | UI-3 | #4, #18 | none |
| 2 | #20 Calendar placement | Engine | #19, #55 | none |
| 2 | #29 Draft validation | AI | #57, #55 | none |
| 2 | #39 Prep page | UI-3 | #4, #54, #55 | none |
| 3 | #30 Draft preview and save | AI | #29 | none |
| 3 | #42 Rotation placement | Domain | #41, #20, #7, #55 | none |

- **Parallel and safe:** Engine, AI, and Domain each run a serial chain in their own app. UI-1
  and UI-3 work on different pages; a shared control either needs goes through a small UI-1 PR
  first.
- **Merge order:** #19 then #20; #57, #29, #30; pages whenever green.
- **Gate (S4):** a test-model 7-day request ends `ready`, previews, and saves to the library
  (service level); placing a saved plan twice gives two dated plans with separate lists; Replace
  is undone from the other plan's history; shopping checks and prep checks remain after
  `make db-stop db`; fresh database `load_seed` loads 48 recipes with zero errors.

### Stage 5: Core flow in the browser (Mon Dec 7)

| Order | Issue | Lane | After | Locks |
| --- | --- | --- | --- | --- |
| 1 | #37 Plan editor | UI-1 | #59, #19, #55; Remove and Save to library are the last commit, after #20 | none |
| 1 | #35 Today and Calendar | UI-2 | #4, #14, #55, #69 | none |
| 1 | #56 Sample plan test | Engine | #55, #20, #69 | none |
| 1 | #44 Skip, on/off, and rotation edits | Domain | #42 | none |
| 2 | #60 Placement flow | UI-2 | #20, #34, #59, #35 | none |
| 3 | #36 Generation pages | UI-1 | #30, #59 | none |

- **Merge order:** #35, then #60 on UI-2; #37 and #36 on UI-1 in either order.
- **Runs beside it:** #31a and #43 start as soon as their blockers merge.
- **Gate (S5):** on a fresh database with `load_seed`, in the browser, with `AI_MODEL=test`:
  [acceptance](acceptance.md) scenarios 1, 2, 3, 4, 6, 7, and 8 pass locally, plus the
  manual-edit and Undo part of 5, checked by a verifier against `design/callie.pen`.
  `pytest` green, including the #56 test.

### Stage 6: Cloud, Callie, rotation, MCP

Two tracks in parallel. They share only the `image` and `settings` locks.

**Cloud track (Infra-Cloud), target Sun Dec 6, latest Mon Dec 7.** Each resource needs a yes.
The agent posts the exact commands, with the cost of each line, before each yes batch. It holds
`cloud` for every changing call.

| Order | Issue | After | Waits on humans |
| --- | --- | --- | --- |
| 1 | #48 Registry, Cloud SQL, secrets | #46, #47 | `csci565` gcloud configuration and school login; billing and budget alerts; yes batch 1 |
| 2 | #49 Load balancer, servers, HTTPS | #48 | domain bought and the apex A record pointed (target Fri Dec 4 09:30; the certificate can take a day); yes batch 2 |
| 3 | #50 Deploy script and doc | #49 (stacked from Sat Dec 5) | none |
| 3 | #61 Reset email | #46, #49, #5 | email provider, sender DNS records, team test inbox |

**Product track, target Tue Dec 8 morning, latest Tue Dec 8 18:00.**

| Order | Issue | Lane | After | Locks |
| --- | --- | --- | --- | --- |
| 1 | #31a Callie core (`Refs #31`) | AI | #20, #27, #30 | none |
| 1 | #43 Callie rows in the rotation | Domain | #42, #30 | none |
| 1 | #68e Nutrition service (`Refs #68`) | Engine | #16, #24 | none |
| 1 | `/mcp` nginx route (`Refs #65`) | Infra-App | #47, #63 | image |
| 1 | CI e2e job | Infra-App | capture tooling | deps-tooling |
| 2 | #31b Callie tools (`Closes #31`, `Refs #68`) | AI | #31a, #68e | none |
| 2 | #64 Chat turns | AI | #27, #31a | migrations (M7) |
| 2 | #70d Deletion service (`Refs #70`) | Domain | #27, #41 | none |
| 2 | #45 Rotation page | UI-2 | #43, #44, #36 | none |
| 2 | #68u Nutrition page (`Closes #68`) | UI-3 | #34, #35, #68e | none |
| 3 | #65a OAuth and ConnectedAgent (`Refs #65`) | Domain | #63, #64 | migrations (M8), settings, deps-reqs |
| 3 | #66a Chat panel (`Refs #66`) | UI-1 | #64 | ui-shared |
| 3 | #71 Rotation and account tools | AI | #31, #43, #44, #70 | none |
| 3 | #70u Settings Plan and Delete account (`Closes #70`) | UI-3 | #58, #70d, #64 | none |
| 3 | #32a Eval command on TestModel (`Refs #32`) | AI | #30, #31 | none |
| 4 | #65b MCP endpoint (`Closes #65`) | Domain | #65a, #31, `/mcp` route | settings |
| 4 | #66b Panel states and live updates (`Closes #66`) | UI-1 | #66a, #70, #71 | ui-shared |
| 4 | #32b Real-key eval (`Closes #32`) | AI | #32a; AI keys | settings (default model) |
| 5 | #67 Connected agents | UI-2 | #58, #65 | none |

- **Merge order:** #31a, #64, #65a (train M7 then M8), #65b; #66a after #64, #66b last on
  UI-1; #67 after #65b.
- **Waits on humans:** before #32b, pick how to pay for AI, set the spending cap, and put keys
  in the Keychain (the orchestrator copies them into the #32 worktree's `.env` only); to close
  #32, a reviewer agent checks the sample recipes and prep sessions and Jaden picks the default
  models; after #32, a yes to put the keys in Secret Manager.
- **Gate, cloud (Sun Dec 6, latest Mon Dec 7):** `https://<domain>/healthz/` is healthy on both
  servers; HTTP redirects to HTTPS; a login survives across both servers; the worker runs the
  smoke job on Cloud SQL; `/server_info/` shows only allowlisted values; `scripts/deploy.sh`
  redeploys without losing data; the seed is loaded.
- **Gate, product (S6, Tue Dec 8 morning, latest Tue Dec 8 18:00):** scenarios 5, 9, 10, and 11
  pass locally; #32's results table is in `ai.md` and the default models are set. Scenario 5's
  Callie steps run after #32's keys; the manual parts run on the test model.

### Stage 7: Harden and hand off (Thu Dec 10)

| Order | Issue | Lane | After |
| --- | --- | --- | --- |
| 1 | #40 Accessibility pass | UI-1 (others fix their own pages) | every UI issue, including #45, #66, #67, #68, #70 |
| 2 | #51 Hosted acceptance | Infra-Cloud, with both humans | #50, #61, #32, #40, #56, #71 |

- #40 ships in two PRs. Part 1 (`Refs #40`) starts once #33, #58, #34, #59, #37, #35, #60, #36,
  #38, #39 merge. The closing PR follows once #68, #45, #66, #67, #70 merge; target Tue Dec 8.
  It checks every page in [Design screens](#design-screens) at 320, 390, and 1440 wide in both
  themes beside the frames, with axe reporting zero serious or critical issues.
- From Tue Dec 8, fixes take every free builder slot. The [Bug policy](#bug-policy) sets what
  may merge after that. Each merge is redeployed with `scripts/deploy.sh`.
- **Waits on humans:** click through scenarios 1 to 12 on the live site (Thu Dec 10 morning,
  by 12:00); check the presentation slot on Canvas. An agent writes the `/server_info/`
  redaction rationale in `docs/deploy.md` and the README, and a verifier checks the Codespaces
  devcontainer.
- **Gate (code freeze, Thu Dec 10):** scenarios 1 to 12 recorded as passing on the live site in
  `docs/acceptance-hosted.md`, separate from local runs; no open PRs.
- **After the gate (humans):** record the demo video, submit on Canvas by Fri Dec 11 12:00,
  delete cloud resources after grades post.

## Critical path

#3, #4, #5, #6, #53, #69, #16, #18, #19, #20, #31a, #64, #66a, #66b, then the calendar-bound
#40, bug bash A and B, and #51.

- The AI route #28, #57, #29, #30 runs beside #19 and #20 and also feeds #31a. #59, #37, #36
  and #35, #60 carry Stage 5.
- After #66b the path waits on the human calendar, so there are about 3 days of slack on the
  committed dates (build done Mon Dec 7 to last merge Thu Dec 10 18:00), shared by #40 and both
  bug bashes.
- **Cloud track** (one Infra-Cloud agent, parked most of the time): #48 Thu Dec 3 13:00 to Fri
  Dec 4 12:00; DNS Fri 09:30; #49 Fri 12:00 to Sat Dec 5 23:00 (certificate); #50 stacked from
  Sat 14:00, live by Sun Dec 6 18:00; #61 merges by Mon Dec 7 03:00 (latest Tue Dec 8); #51 Wed
  Dec 9 to Thu Dec 10 19:30.
- **Scarce resources, in order:** the migration slot (M3 to M5 sit on the path), the 5
  builder slots, and the `capture` slot.
- **If the path slips:** attempt 2 swaps the model automatically, then `needs-human` while
  other lanes stay busy. The committed dates absorb one lost night through Stage 4.

## Bug policy

### Severity

- **The demo path** is the steps in acceptance scenarios 1 to 12 plus the demo script. When
  unsure whether something is on it, treat it as on it.
- **P0:** a written check in a scenario row fails; a [requirement map](assignment.md#requirement-map)
  row is unmet; the deployment is broken; a crash or 500 on the demo path; a cross-household read
  or write (pages, chat context chip, MCP); an auth or secrets issue; data loss. Also:
  - Numbers: a shared-batch input counted twice; servings that ignore eaters times portions; a
    unit toggle that changes a stored value; shopping or prep checks, edited amounts, or custom
    items lost on rebuild, edit, or Undo; a firm allergen missed after flattening (shortlist,
    validation, warnings, or a generated plan); a fridge-life meal not frozen or an unfreezable
    one not warned; Undo not restoring a Replace; two placements sharing a list.
  - Foundation: a migration that fails on a fresh database or `makemigrations --check` red on
    `main`; a model field missing that a downstream "Done when" needs; email uniqueness
    bypassable by case; household-only ingredients visible to another household; any secret in
    `/server_info/`, the image, metadata, logs, or page source.
  - Callie and MCP: a read-scope token that can write; a password reaching the model, a log, or
    the tool record; a real-key call without a human yes; a cancelled run publishing a draft; a
    generate or remove without Confirm; two AI jobs for one household.
  - Cloud: certificate not ACTIVE; a server unhealthy for more than 15 minutes; Cloud SQL
    backups off; a deploy that loses data; live reset email not delivered; forecast spend above
    $45; any scenario that passes locally but fails live.
- **P1:** the scenario's written checks pass but something else on the demo path is wrong.
  Numbers default to P1 unless they match the P0 list: rounding and display precision, minute
  totals off by a step, order ties, category grouping, warning wording, an estimate that differs
  from the placed list only in display. Also: a failing "Done when" item; a visible design
  mismatch on a demo screen (landing, login, onboarding, any Stage 5 or 6 page); storage days or
  nutrients without a cited source; onboarding losing an answer on Back or resume; `load_seed`
  not idempotent; Undo reverting only part of a turn; a live update swapping a form being
  edited; the panel losing a running turn on navigation; placement or the rotation placing a week twice;
  nutrition that differs from the [Nutrition](nutrition.md) examples; a limit message naming the
  wrong limit.
- **P2:** off-demo-path bugs, minor visual mismatch, rare edge cases, admin cosmetics, fixture
  realism, validator wording, recipe filter edges, panel drag and motion glitches, chip wording.
- **P3:** nits, refactors, naming, invisible performance. Dropped.

### Who does what

| Role | Who | Does | Never |
| --- | --- | --- | --- |
| PR reviewer | Reviewer slot (rule 14), high effort | Rule 13 review; findings stay in the PR | Edits code |
| Verifier | Reviewer slot (rule 14) | Runs a checkpoint on `main` at a pinned SHA; searches open bugs first, then files `bug` issues with a proposed severity | Writes app code or merges |
| Humans | Jaden, Anwaar | Test the live site when pinged and in the bug bashes; may raise or lower any severity with a comment | Run code |
| Triage | Orchestrator | Sets the final severity within one loop pass and assigns the fix lane | |
| Fix agent | The owning lane's model; an idle Engine or Catalog agent with the owner's locks if that lane is busy; Haiku 5.5 for a one-line copy or CSS fix | One bug per PR, with a regression test that fails before the fix (sweeps excepted) | Bundles unrelated fixes |

Checkpoint and bash findings become issues. A bug issue looks like this:

- Title `bug(<area>): <symptom>`. Labels: `bug`, one of `P0` to `P3`, an area label, one
  `found:` label (`found:S1` to `found:S6`, `found:cloud`, `found:bashA`, `found:bashB`,
  `found:freeze`), plus `live-only` or `regression` when true.
- Body: `Breaks:` (acceptance step, "Done when" of #N, requirement-map row, or demo-script
  step), where (local or live, with the SHA), steps, expected (quote the spec line), actual,
  evidence (no secrets, no real emails), suspected source, proposed severity with the rubric
  clause, and for a P0 the issues it blocks.

### Fix rounds

| Scope | Rounds |
| --- | --- |
| Per PR | At most 2 fix rounds, for P0 and P1 reviewer findings only. P2 goes to the sweep list, P3 is dropped. Still failing after round 2: `needs-human`, comment, move on. |
| Per issue | 2 attempts (rule 11); attempt 2 swaps the model. |
| Per bug | 2 attempts (a PR that merges or is abandoned), then `needs-human`. |
| Per checkpoint (S1 to S6, cloud) | 1 full pass plus 1 targeted re-verify of its P0 and P1 fixes. P0 fixed before dependents dispatch; P1 within a day; P2 to the sweep. |
| Bug bash A | 1 full pass Wed Dec 9 09:00 to 12:00 (verifiers) plus the human testing; fixes Wed afternoon; 1 re-verify Thu Dec 10 early morning, before bug bash B. P0 and P1 only. |
| Bug bash B | 1 full pass Thu Dec 10 morning, with areas swapped between verifiers, plus the human run-through; P1 fixes until 12:00; 1 re-verify Thu Dec 10 afternoon, before the last merge. P0 and P1 only. |
| Freeze smoke | 1 pass Thu Dec 10 19:00, no loop: one P0 hotfix attempt with Jaden's yes, otherwise `deploy.sh --rollback` to the last passing SHA. |

### Fix slots and the stop rule

- A P0 takes the next free builder slot ahead of all non-critical work, and the broken issue's
  dependents wait. It never stops a running agent.
- Until the product gate passes, P1 fixes and P2 sweeps share at most 1 builder slot, and only
  when no critical-path item waits. From Tue Dec 8, fixes take every free slot (up to 4).
- **Swarm rule:** more than 8 open P0 or P1 bugs from one checkpoint pauses non-critical
  dispatch for half a day, with 2 slots on fixes.
- P0 security, auth, and data-loss fixes get a high-effort reviewer. P1 copy or CSS fixes may
  use a medium-effort reviewer.
- **Stop:** P2 sweeps run only until Tue Dec 8 00:00; after that, open P2s are listed as known
  issues in `docs/acceptance-hosted.md`. With the Dec 3 start, that leaves little sweep time.
  P1 fixes merge until Thu Dec 10 12:00; after that, P0 only. Last merge Thu Dec 10 18:00, final
  deploy 18:30, freeze 23:59. A P0 still open at freeze: roll back and record the gap honestly.

## Where the pipeline waits on humans

Humans only decide and test. They never run code or a terminal: agents run every command, and
a human only signs in, clicks, or says yes. Every task below starts when the orchestrator pings
(see [Talking to humans](#talking-to-humans)). "By" is when a late answer starts to cost the
schedule.

### Decisions and accounts (Jaden)

| Starts when | Task | By | Blocks if late |
| --- | --- | --- | --- |
| Before the orchestrator starts | Merge the replan PRs | Start | Everything |
| Before the orchestrator starts | Mac on power and awake, pen.dev open on the repo's `design/callie.pen` (the orchestrator runs `caffeinate` and Docker) | Start | The whole run |
| Before the orchestrator starts | Check Claude and Codex quota for about 410 agent-hours over 8 days | Start | The whole run |
| Before the orchestrator starts | Answer the [open questions](#open-questions) or accept the defaults | Start | Nothing (defaults apply) |
| Pinged before #48 | Sign in to Google Cloud in the browser window the agent opens (school account) | Thu Dec 3 18:00 | #48 and the cloud chain |
| Pinged | #46 picks: region, Cloud SQL tier, domain and registrar, email provider, worker host; approve the spend | Thu Dec 3 18:00 | #48, domain, #61 |
| Pinged | Link billing; budget alerts at 50, 75, 90, and 100% | Before yes batch 1 | #48 |
| Pinged | Yes batch 1 (#48's command list, with costs) | Fri Dec 4 10:00 | #48 |
| Pinged | #63: connect claude.ai or ChatGPT to the tunnel URL the agent gives you, approve sign-in, ask it one question | Fri Dec 4 12:00 | #63, #65 |
| Pinged | Buy the domain (DNS-only if on Cloudflare) | Fri Dec 4 12:00 | DNS, certificate |
| Pinged | Point the domain at the static IP the agent gives you | Sun Dec 6 12:00 | Certificate (up to 24 h) |
| Pinged | Yes batch 2 (#49) | Sat Dec 5 12:00 | #49 |
| Pinged | AI payment route, spending cap (about $20), keys through the T3 secret card | Sat Dec 5 09:00 | #32b, product gate |
| Pinged | Email provider: add the domain records the agent lists; sending key through the T3 secret card | Sun Dec 6 18:00 | #61 |
| Pinged | Make a team test inbox for reset emails (a Gmail) | Sun Dec 6 | #61 |
| Pinged after #32b | Pick the default models; yes to keys in Secret Manager; yes to switch production to them | Wed Dec 9 09:00 | Live Callie |
| Anytime | Answer any `needs-human` hold | Its "by" time | That issue |
| Fri Dec 4 | Canvas: check the group and the required fields (both) | Thu Dec 10 | Submission |
| After freeze | Upload the demo to Drive; submit both assignments | Fri Dec 11 12:00 (23:59) | 185 points |
| About Dec 26 | Yes to teardown | | Credit |

### Testing (both)

| Starts when | Who | Task | By |
| --- | --- | --- | --- |
| Before the site is live | Both | Optional: glance at PR screenshots | Nothing required |
| Live (Sun Dec 6), pinged on a merged PR | Either | Open the PR's "Try it" link on your phone or laptop, follow the steps | Within a day |
| Pinged for #65 on the live site | Jaden | Connect claude.ai or ChatGPT to the live site and ask it to read your plan | Thu Dec 10 12:00 |
| Bug bash A, Wed Dec 9 | Anwaar (phone), Jaden (desktop) | Use the live site for about 2 hours, try to break it | Wed Dec 9 21:00 |
| Bug bash B and final run-through, Thu Dec 10 morning | Both | Click through acceptance scenarios 1 to 12 on the live site, split phone and desktop | Thu Dec 10 12:00 |
| Thu Dec 10 evening | Jaden (Anwaar narrates 7 to 9) | Narrate the demo while Playwright drives it | Fri Dec 11 10:00 |

**Report a bug:** comment on the PR, or open an issue with the `bug` label. Say what you did,
what happened, and add a screenshot. The orchestrator triages it within one loop.

Rough load: Jaden about 12 h (about 6 h decisions and accounts, about 6 h testing and the
demo). Anwaar about 8 h (testing and narrating).

## Issue fixes

Applied Nov 13: about 20 blocker corrections, text that contradicted the docs, and three splits:
#69 sample-plan fixture (from #56), #70 account deletion and Plan usage (from #58), and #71
Callie rotation and account tools (from #31). Replan, Nov 30: the issues' `Blocked by`, locks,
and "Done when" lines are edited to match this page, including the PR splits in [Lanes](#lanes).

## Open questions

Each has a default the orchestrator uses if nobody answers.

1. **Spike tunnel (#63).** Connecting ChatGPT or Claude needs a public HTTPS URL. Is a
   temporary free tunnel to a local container acceptable? Default: yes; an agent starts and
   stops it. #63 proves the server locally with Claude Code or MCP Inspector first and
   uses the tunnel only for the final client check.
2. **Production deploys.** Does each redeploy need a yes? Default: no. The orchestrator deploys
   at 13:00, 19:00, and 01:00 and on demand, holding `cloud`, and a human can roll back.
3. **Reworking a whole plan with Callie.** Default: rework runs the strong model and returns a
   draft to review, like Build a plan; nothing saved changes until Save; it uses the Callie
   budget, not a weekly plan.

Settled Nov 13: Nutrition is in (#68), and Callie reads its computed numbers through a read-only
tool; the splits are new issues (#69, #70, #71); the seed recipes ship as one PR; merges need no
human go-ahead; the design token gaps are resolved in `design-tokens.json`.

Settled Nov 30: the models and review pairs in rule 14; one dev server, through the `capture`
slot; checks that once said "confirm with the instructor" are now Canvas checks; scope is fixed,
and splits change PR shape only.
