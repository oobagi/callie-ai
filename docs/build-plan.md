# Build plan

Foundation first. Steps 1-2 build the shared systems every feature runs on; later steps layer
features onto them instead of adding one-off plumbing. GitHub issues hold each step's checks;
release uses the [Acceptance](acceptance.md) scenarios.

## 1. Foundation and persistence

Django project and apps, account flows, household ownership, django-bootstrap5 navigation,
PostgreSQL, and the core models in [Data](data.md): members with portion sizes, recipe versions
and components, saved and dated plans, meals, batches, allocations, prep tasks, shopping items,
and plan history. Persist resumable onboarding and account settings, including units and theme.
Add minimal hand-authored fixtures for one complete workflow. Local PostgreSQL is enough; no
cloud deployment needed.

Platform pieces in this step, so later features plug in:

- Settings from `.env` (django-environ), local PostgreSQL (`make db`), ruff and pytest config.
- Service-layer conventions: household-scoped queries, transactions, revision checks.
- procrastinate wired up with a smoke-test job and a periodic task.
- Base layout, navigation, light and dark design tokens as CSS variables, htmx, and
  django-cotton components for the shared controls in [Design](design.md).

## 2. Deterministic planning engine

Shared services with no AI and no pantry: servings from eaters and portion sizes, component graph
validation, batch amounts and allocations, prep ordering and time totals, automatic freezing,
metric storage with US display, the per-plan shopping list, food-safety and diet warnings, manual
edits with snapshots and Undo, and calendar clash handling. Build a plan by hand with shared
rice/sauce/vegetable components and snacks before adding AI.

## 3. Recipe catalog and seed content

Seed YAML format, validators, and the `load_seed` command
([Seed pipeline](recipes.md#seed-pipeline)). Write and review the 48 starter records and the
storage-rules table. Load only records marked reviewed; never load unreviewed records to hit a
count.

## 4. AI generation and editing

PydanticAI, built against its test model first: context snapshot with planning goals,
shortlist, structured drafts, new recipes and household-only ingredients, one repair retry,
usage limits and timeout, cancel flag, household limits, usage records, and the Ask AI edit
preview with stale-preview rejection. Then add API keys and run the
[provider evaluation](ai.md#provider-evaluation) to pick the default model.

## 5. Product workflow

Responsive onboarding, planner (Today, Calendar, Saved plans), the plan page editor, recipes,
shopping, and prep walkthrough, per [Screens](experience.md), [Onboarding](onboarding.md),
[Accounts](accounts.md), [Library](library.md), [Shopping](shopping.md), and [Prep](prep.md).
Apply the [Design system](design.md) in both themes; check responsive layout, readable color
pairs, keyboard focus, and reduced motion.

## 6. Recurring schedules

Schedule, ScheduleEntry, and ScheduledRun; a weekly start day with optional every N weeks; a
looping rotation of saved plans or recipes; Skip and pause/resume; a calculated next occurrence;
the daily task that places each week 7 days ahead, unique by (schedule, week start); fixed,
library, and fresh modes; "draft waiting" on Today. Add Schedules to navigation
([Schedules](schedules.md)).

## 7. Deployment and handoff

Settle the cloud [open items](decisions.md#open-items) first, including the email provider.
Build the nginx/Gunicorn Docker image and run the [Full Deployment](architecture.md#deployment):
registry, load balancer, managed group of 2+ app servers, Cloud SQL with automatic backups,
domain/HTTPS, non-secret `/server_info/`, and `/healthz/`. Write the deploy script and short
deploy doc, turn on password-reset email, give the instructor repository access, and check the
actual [Final Project Deliverables](assignment.md#final-deliverables).
