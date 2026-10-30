# Build plan

Foundation first. Steps 1-2 build the shared systems every feature runs on; later steps layer
features onto them instead of adding one-off plumbing. Each step ends with its pass checks;
release uses the full [Acceptance](acceptance.md) scenarios. Keep evidence of each check, with
local and deployed verification recorded separately.

## 1. Foundation and persistence

Django project and apps, account flows, household ownership, django-bootstrap5 navigation,
PostgreSQL, and core versioned models. Include component relationships and
allocations from the start, with saved patterns separate from dated assignments, batches, and
progress. Persist resumable onboarding and account settings. Add minimal hand-authored fixtures
for one complete workflow. Local PostgreSQL is enough; no cloud deployment needed.

Platform pieces in this step, so later features plug in:

- Settings from `.env` (django-environ), local PostgreSQL (`make db`), ruff and pytest config.
- Service-layer conventions: household-scoped queries, transactions, version checks.
- procrastinate wired up with a smoke-test job and a periodic task.
- Base layout, navigation, design tokens as CSS variables, htmx, and django-cotton components
  for the shared controls in [Design](design.md).

**Pass:** signup/login/logout; cross-household reads and writes denied; migrations apply; two app
processes read the same saved plan; one saved plan has independent dated uses; data survives an
app restart; the smoke job runs in the worker and its result shows on a page via htmx polling.

## 2. Deterministic planning engine

Shared services for component graph validation, batch yields, group/member allocations,
dependency ordering, decimal unit arithmetic, pantry reservations, and shopping. Build a plan
by hand with shared rice/sauce/vegetable components and snacks before adding AI.

**Pass:** no graph cycles, no overspent portions, no double counting, valid meal dates and
participants, nested exclusions caught, incompatible units kept separate, pinned and prepared
batches respected.

## 3. Recipe catalog and seed content

Finalize the seed format and validation, then prepare content per the
[seed-content task](recipes.md#seed-content-task). Stage and review before import. Import is
repeatable and preserves provenance and immutable versions. Never import unreviewed records just
to hit a count.

**Pass:** foreign keys, yields, units, constraints, source status, and graph checks; re-import
creates no duplicates; generated recipes aren't labeled tested.

## 4. AI generation and editing

Add PydanticAI and the provider extras: scoped context retrieval, structured drafts, bounded
jobs, validator errors and repair, preview/apply, stale-version handling, and usage records.
Run the [provider evaluation](ai.md#provider-evaluation).

**Pass:** 1- and 7-day cases with meals, snacks, and nested components; shared households and
preference variants; impossible constraints reported; retries and cancellation bounded; old
plans kept on failure. Compare real request counts, tokens, cost, and latency before fixing limits.

## 5. Product workflow

Responsive onboarding, planner, recipes, optional pantry, shopping, and prep walkthrough, per
[Screens](experience.md), [Onboarding](onboarding.md), [Accounts](accounts.md),
[Library](library.md), and [Prep](prep.md). Show change previews, quantity explanations, save
state, and resumable prep progress. Apply the [Design system](design.md); check responsive
layout, readable color pairs, keyboard focus, and reduced motion.

**Pass:** skip pantry; confirm approximate stock; generate and save; swap/remove; buy
ingredients; cook shared components; portion meals; resume after logout/restart; open an old
recipe/plan version without rewriting it.

## 6. Recurring schedules

Schedule, ScheduleEntry, ScheduleException, and ScheduledRun; rule controls; fixed/library/fresh
modes; plan-or-meal targets; timezone and next-occurrence calculation; due-job claims; draft
acceptance; run history; ordered rotations with repeat-block counts, looping, and occurrence
exceptions. Reuse the generation services and household budgets. Add Schedules to navigation.

**Pass:** duplicate workers create one occurrence result; fixed mode makes no unneeded AI calls;
library mode invents no recipes; fresh mode follows the prompt; pause/edit blocks stale writes;
drafts preserve accepted, pinned, and completed plans; DST, downtime, and provider failure behave
as specified; repeated page reads don't advance rotations or reset purchases; a single saved
item can repeat.

## 7. Deployment and handoff

Settle the cloud [open items](decisions.md#open-items) first. Build the nginx/Gunicorn Docker
image and run the [Full Deployment](architecture.md#deployment): registry, load balancer,
managed group of 2+ app servers, GCP PostgreSQL, domain/HTTPS, non-secret `/server_info/`.

**Pass:** hosted auth and ownership flows; shared database and sessions; plans persist through
redeploy; worker recovery; API keys stay secret; health checks; backup/restore procedure;
instructor repository access; the actual [Final Project Deliverables](assignment.md#final-deliverables) checklist.
