# Data model

Entities, relationships, and invariants. The final Django table split may differ as long as
these contracts hold.

## Ownership

- Django's User owns one Household. HouseholdMember is an eater profile, not a login.
- All private records are household-scoped. Seed recipes and catalog ingredients are read-only
  reference data owned by no household; user adaptations are private versions.
- RecipeVersion, TemplateVersion, and PlanVersion are immutable once referenced, so a recipe
  change never rewrites a prior saved plan or shopping list.
- Ownership and references are foreign keys. Relational data never lives only in AI transcripts.

## Entities

| Entity | Purpose and relationships |
| --- | --- |
| Household | Owner User, defaults, timezone, display units, onboarding draft/completion version. |
| HouseholdMember | Household; profile, portion factor, preferences/exclusions. |
| Ingredient | Canonical identity, aliases, food/category tags, applicable units. |
| PantryItem | Household + Ingredient; presence state, optional amount/unit, last confirmation. |
| PantryEvent | Household + item; ledger event with actor, time, base version, unique event key. Types: confirmed_purchase, raw_use, correction, reservation_created, reservation_released, batch_yield_adjustment. |
| Recipe / RecipeVersion | Complete dish, reusable component, or simple snack; yield, steps, provenance, ownership. |
| RecipeIngredient | RecipeVersion + Ingredient; decimal amount and unit. |
| RecipeComponent | Parent RecipeVersion + child RecipeVersion; required child quantity/unit. |
| PrepStep | RecipeVersion; order, dependencies, equipment, reviewed storage references. |
| PlanTemplate / TemplateVersion | Household-owned 1-7-day pattern; name, default participants/portions, relative prep days, version, archive/favorite state. |
| TemplateMeal | TemplateVersion + RecipeVersion; relative day, meal slot/index, assembly/component requirements, default portions. |
| PlanAssignment | Household + TemplateVersion + start date; dated result, participant overrides, manual/rule origin, unique placement key. |
| MealPlan | Household; stable dated 1-7-day instance, source assignment, active version, lifecycle state. |
| PlanVersion | MealPlan; immutable composition, planned quantities, request/constraint snapshot, referenced occurrence/batch IDs. |
| MealOccurrence | MealPlan + local date/slot/index identity; versioned recipe/participant/quantity details, pins/exceptions, prep references. |
| CookingBatch | MealPlan + RecipeVersion; concrete prep identity, cook session, status, actual yield. Planned requirements are versioned. |
| BatchInput | CookingBatch + consumed ingredient requirement or upstream batch output. |
| BatchEvent | CookingBatch; produced/consumed/corrected output, amount/unit, actor, unique event key. Kept across plan versions. |
| MealAllocation | PlanVersion + MealOccurrence/member/group + batch output; planned amount. Active-version reservations are separate from actual consumption. |
| PrepSession / PrepTask | MealPlan + day/batch/step identity; executable walkthrough tasks and saved progress. |
| PantryReservation | MealPlan + active PlanVersion + PantryItem; current reservation of confirmed quantity, released/replaced on edits. |
| ShoppingItem / ShoppingOverride | MealPlan + Ingredient/unit; current derived deficit, category, manual delta, persistent purchased state. |
| GenerationRun / PlanChange | Actor/household, target kind (saved item or dated placement), base plan version, idempotency key, input snapshot, model/provider, deadlines, lease, cancel state, attempts/usage, proposed change or result, validation state, error summary. |
| Schedule | Household/owner; plan-or-meal target; fixed/library/fresh mode; saved references or prompt/filters; anchor/start date, recurrence pattern, optional end date, timezone; participant defaults; next occurrence; enabled state and version. |
| ScheduleEntry | Schedule; ordered rotation row, saved version or selection criteria, positive repeat-block count. |
| ScheduleException | Schedule + occurrence identity; skip, replacement, pin, or portion override. |
| ScheduledRun | Schedule + unique occurrence; rule/input snapshot, generation or placement job, base plan version, resulting draft, attempts, state, errors. |

A schedule occurrence is identified by rule/entry, block index, local date, meal slot/index, and
participant group.

- Unique constraints: household pantry entries (with units/lots as needed), allocation
  identities, event keys, placement keys, schedule occurrence keys.
- Index household/date/state lookups and reference joins.
- Transactions and version checks protect writes. Define on-delete behavior before the first migration.

## Saved patterns vs dated instances

- TemplateVersion uses relative day indexes 0-6 and needs no date. TemplateMeal uses meal slot +
  slot index so separate snacks and variants have stable IDs. A saved single meal references an
  immutable RecipeVersion with default portions.
- PlanAssignment maps a saved version to a start date with participant/portion overrides. It
  creates an independent MealPlan/PlanVersion with its own occurrences, batches, prep sessions,
  reservations, and shopping state. Retrying the same confirmation is idempotent via the placement key.
- Placement conflicts are evaluated per participant/date/slot/index. Replacement is explicit;
  shared attendance is one occurrence with several member allocations.

## Plan versions and execution

MealPlan is the stable dated execution root; PlanVersion is one immutable accepted composition.
Batches, prep progress, purchase events, and consumption attach to the MealPlan and concrete
batch/task IDs. Accepting an edit doesn't copy or reset them. A new placement is a new root
with fresh state.

An edit transaction:

1. Creates a PlanVersion and validates its proposed allocations.
2. Reconciles active pantry reservations and shopping requirements.
3. Advances `MealPlan.active_version`.

- Only the active version's allocations count, not historical snapshots.
- Actual cooked/consumed amounts are recorded once in the execution ledger. When an allocation is
  consumed, its reservation is replaced by consumption, never subtracted twice.
- A completed batch keeps its actual recipe, yield, and inputs. If an edit needs different prep,
  create a replacement batch for future work. Removing a cooked meal releases its unused allocation.
- Occurrence/task links update by stable ID so unchanged work keeps its progress.
- Lock affected household stock and dated-plan rows in a fixed order, then recheck active
  version and rule state before commit. Two concurrent edits or placements can't reserve the
  same pantry quantity or overspend the same cooked output.

## Components

- A recipe can depend on component recipes (a bowl needs rice, sauce, vegetables, tofu). This is
  a DAG: no cycles, configurable depth limit (initially 4 levels). Components can also be cooked
  and allocated on their own.
- A recipe dependency says what is needed; a CookingBatch says which concrete yield supplies it.
  Meals and downstream batches draw from one output ledger, so a portion can't be spent twice.
- Yields use output units: a rice batch yields 1,200 g, not "6 servings". Servings and grams are
  different unit types; converting needs a recorded recipe yield. Only compatible-dimension
  quantities merge.
- **Example:** a 1,200 g rice batch; a bowl uses 600 g and another meal 400 g, leaving 200 g.
  Raw rice is counted once, for the batch, not again for each meal using it.
- Shopping walks the scheduled batches. Each batch expands once; inputs supplied by another
  batch are excluded from the receiving batch's raw expansion. One output can have several
  consumption edges. Trim/cooking yield assumptions are recorded explicitly.

## Lifecycle and deletion

- AI job states: see [AI](ai.md#jobs).
- Saved/archived and scheduled/unscheduled are separate attributes. Archiving doesn't delete
  dated instances; active rules must be paused or retargeted first.
- Dated plans: draft, accepted, completed, cancelled. Batch/task progress belongs to the dated
  instance, never the template.
- Protect versions used by accepted plans and cooking/purchase records. Delete unreferenced draft
  children transactionally. Household deletion cancels jobs and rules before removing private
  content ([Accounts](accounts.md#account-deletion)).

## Invariants

- Every private reference belongs to the same authorized household.
- A saved pattern and each dated plan span 1-7 days; a rotation creates several instances.
- Template days are relative; dated occurrences reference valid members, local dates, and meal slots.
- Accepting a saved pattern consumes no pantry stock and doesn't touch the calendar.
- Independent placements have independent batches, task progress, and purchase state.
- New versions of a dated plan keep its existing cooking, purchase, and consumption records.
- The component graph is acyclic, depth-bounded, and dimensionally consistent.
- Batch yield minus actual consumption minus outstanding active allocations is never negative.
- Shared batch inputs are counted once; unused leftovers stay visible.
- Prep steps come before dependent steps and before the meals they supply.
- Firm exclusions apply to flattened ingredients, including nested sauces/components.
- Removing a meal releases its allocations; completed cooking is never silently undone.
- Quantities are positive decimals in compatible units with explicit rounding; no invented conversions.
- Pantry reservations never exceed confirmed amounts across overlapping active plans.
- Applying an edit rechecks actor, household, and base plan version at commit.
- Provider failure or failed validation never publishes a partly valid plan.
- Each schedule occurrence has at most one committed result; stale or paused rules can't commit.
