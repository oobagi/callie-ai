# Data model

Entities, relationships, states, and data rules. Data invariants live only on this page. The final
Django table split may differ as long as these contracts hold.

## Ownership

- Django's User owns one Household. HouseholdMember is an eater profile, not a login.
- All private records are household-scoped. Seed recipes, shared catalog ingredients, equipment,
  and storage rules are read-only reference data owned by no household. Household-only
  ingredients and edited recipe versions are private.
- RecipeVersion is immutable once saved, so a recipe change never rewrites a placed meal or a
  plan's shopping lines.
- Ownership and references are foreign keys. Relational data never lives only in AI transcripts.

## Entities

| Entity | Purpose and relationships |
| --- | --- |
| Household | Owner User; timezone, display units, theme, planning goals, cook days, Effort (low, medium, high), owned equipment, onboarding progress, AI plan (free trial or demo, [AI limits](ai.md#limits)). |
| HouseholdMember | Household; name, portion size, preferences/exclusions; `is_owner` (the account holder's own profile, exactly one per household). |
| Ingredient | Name, aliases, category, unit dimension (mass, volume, or count), exclusion tags. Shared catalog, or household-only when created for an AI recipe. Optional nutrient values (kcal, carbs, protein, fat per 100 g, 100 mL, or 1 count) with FDC ID and portion weight; shared catalog only ([Nutrition](nutrition.md#data-source)). |
| Equipment | Shared list of equipment; each household marks what it has. |
| StorageRule | Reviewed reference: food type, fridge days, freezer days or none, reheat note, source. |
| Recipe / RecipeVersion | Complete dish, reusable component, or snack; yield, storage rule, required equipment, provenance, owner (none for seeds). Seeds have a stable slug. |
| RecipeIngredient | RecipeVersion + Ingredient; decimal amount and unit. |
| RecipeComponent | Parent RecipeVersion + child RecipeVersion; required child amount and unit. |
| PrepStep | RecipeVersion; order, dependencies, active and hands-off minutes. |
| FavoriteRecipe | Household + Recipe. |
| PlanTemplate | Saved plan, or an unsaved AI draft: household, name, 1-7 days, relative cook days, favorite, archived, draft flag, hidden flag for one-recipe plans. |
| TemplateMeal | PlanTemplate + RecipeVersion; relative day 0-6, meal slot and slot index, eaters, servings override. |
| MealPlan | Dated plan: household, source PlanTemplate, start date, 1-7 days, cook dates, state, revision number. No FK to RotationRun: the run that placed it, if any, is read through RotationRun's reverse accessor (`plan.rotation_run`). |
| Meal | MealPlan + RecipeVersion; date, meal slot and slot index, eaters (members), servings override, frozen flag (set by the planner from fridge life). |
| CookingBatch | MealPlan + RecipeVersion + cook date; computed amount; state. |
| MealAllocation | Supplying CookingBatch + consumer (a Meal or a downstream CookingBatch); computed amount. |
| PrepTask | CookingBatch; kind (recipe step or thaw), PrepStep for recipe steps, the frozen meal for thaw; checked state. |
| ShoppingItem | Household (required); MealPlan (nullable, null for user-added items); ingredient (or a name for user-added items), unit dimension, category, computed amount, user amount, checked state. Computed lines require the batch’s household-local cook date (`cook_date`). Household-added items have no plan or cook date. See [Shopping](shopping.md#list-scope-and-identity). |
| PlanChange | MealPlan or PlanTemplate (exactly one); actor, time, summary, source (manual, Callie, connected agent, calendar clash), the run that made it if any, before-snapshot. |
| GenerationRun | Household, actor; kind (new plan, agent turn, rotation run), conversation for agent turns, request snapshot, state, draft, tool-call log (tool, arguments, result), a pending confirmation if any, models, tokens, cost, latency, error summary, cancel flag. |
| Conversation | Household; the Callie chat's message history, trimmed to a bounded window. |
| ConnectedAgent | Household + OAuth client; name, scope (read, or read and write), last used, revoked. |
| Rotation | Household (one per household); on/off, the Monday it was turned on; after a row edit, the week and row the order follows on from (anchor week, anchor position). |
| RotationEntry | Rotation + position; either a PlanTemplate or a Callie request (prompt, days, meals) for a fresh draft. |
| RotationRun | Rotation + week start (unique together); skipped flag; result (placed, skipped, draft waiting, not approved, failed; a draft still waiting when its week ends becomes not approved); `meal_plan` (one-to-one, nullable) and `generation_run` (nullable) for what it made. |

- Unique constraints: RotationRun (rotation, week start), seed slugs, shopping line identity
  (plan, cook date, ingredient, unit dimension) for computed lines, prep task (batch, step).
- Index household/date/state lookups and reference joins.
- Transactions protect writes. Define on-delete behavior before the first migration.

### Planning migration constraints

The M4 migration creates these relationships before downstream services use them.

- Both plan types have a revision. A template has draft and hidden flags. Each PlanChange targets exactly one of a template or dated plan. A nullable dated-plan placement key is unique per household for repeat submissions (#20).
- A batch is unique per dated plan, recipe version and cook date. An allocation consumes output for exactly one meal or downstream batch. Meals record whether they are frozen.
- A prep task records its kind. Step tasks are unique per batch and step when the step is present. Thaw tasks reference a meal and are unique per batch and meal.
- Each ShoppingItem belongs to a household. A computed row requires a plan, cook date and ingredient. Enforce the computed-line key above in the database. Household-added rows use a name and can have a user amount and a check.
- Set deletion behavior for every relation. The generation-run link on PlanChange belongs to M5. RotationRun owns its link to MealPlan in M6.

## Portions

- Each member has a portion size from onboarding: 1 is one standard serving, 0.5 a small eater,
  1.5 a big one.
- Each meal stores its eaters (default: everyone) and an optional servings override.
- Servings = the sum of the eaters' portion sizes, unless overridden.
- Amounts = the recipe's per-serving amounts × servings. There are no per-member or group
  allocation records.

## Quantities and units

- Store metric: grams, millilitres, and counts, as decimals.
- Display follows the household setting. Metric shows g/kg and mL/L. US shows mass as oz/lb and
  volume as tsp/tbsp/cups (cups up to 16), then qt and gal. Conversion and rounding happen only at display time.
- No mass↔volume conversion and no ingredient densities. Counts stay counts.
- Quantities merge only within one dimension; an amount in an incompatible unit stays a separate
  line.

## Saved patterns vs dated instances

- PlanTemplate uses relative days 0-6 and has no dates. An unsaved AI draft is a PlanTemplate
  with the draft flag set; Save clears it.
- Placing a saved plan copies its meals onto dates as a new MealPlan with its own batches,
  shopping lines, and prep progress. Later edits on either side don't affect the other.
- A recipe placed or added to the rotation on its own becomes a hidden 1-day PlanTemplate
  ([Library](library.md)).
- Clashes are checked per date, meal slot, and slot index across the household's dated plans
  ([Calendar placement](library.md#calendar-placement)).

## Plan history

- Dated plans, saved plans, and drafts are edited in place. Each change (a manual edit, a write
  by Callie or a connected agent, or a calendar Replace) stores a PlanChange with a
  before-snapshot of the plan's meals and cook dates.
- History lists the changes and who made them. Undo restores the latest snapshot and removes
  that change, so pressing it again steps further back. Asking Callie to undo a reply reverts
  that turn's changes, newest first.
- Each change bumps the plan's revision number. Every write carries the revision it was based
  on and is rejected if the revision has moved. A form shows "Plan changed, reload."; an agent
  re-reads the plan and retries.
- After any change, batches, allocations, prep tasks, and shopping lines recalculate
  ([Edits keep progress](decisions.md#principles)).

## Components

- A recipe can depend on component recipes (a bowl needs rice, sauce, vegetables, tofu). This is
  a DAG: no cycles, depth limit 4. Components can also be served on their own.
- A dependency says what is needed; a CookingBatch says which cooking supplies it. In a dated
  plan, each recipe version gets one batch per cook date. A meal (or downstream batch) draws from
  the batch on the latest cook date on or before it.
- Batch amounts are computed from the servings of the meals they feed. Batch cooking stays: one
  rice batch can feed several meals.
- Yields use output units: a rice batch yields grams, not "servings". Converting servings to
  grams needs the recipe's recorded yield.
- **Example:** two meals need 600 g and 400 g of cooked rice, so one 1,000 g rice batch is cooked.
  Raw rice is counted once, for the batch, not again for each meal.
- A plan's shopping lines come from its batches. Each batch expands once; inputs supplied by another batch
  are excluded from the receiving batch's raw ingredients.

## Lifecycle and deletion

States:

- **Dated plan:** upcoming → done (all its dates have passed), or removed.
- **Batch:** not started → in progress → done, following its checked prep tasks.
- **Generation run:** queued → running → ready (draft to review) → accepted, discarded, failed,
  or cancelled.
- **Agent turn:** queued → running → done, failed, or cancelled; it can pause at waiting for
  confirmation.

Favorite, archived, draft, and paused are flags, not states.

- Removing a dated plan takes it off the calendar, Today, and Shopping; its history stays.
- Archiving a saved plan hides it from lists. If the rotation lists it, archiving asks first and
  removes its rows.
- Protect recipe versions used by meals. Household deletion cancels jobs and turns the rotation off
  before removing private content ([Accounts](accounts.md#account-deletion)).

## Invariants

- Every private reference belongs to the same authorized household.
- Saved plans and dated plans span 1-7 days. Template days are relative; meals reference valid
  members, dates inside their plan, and meal slots.
- The component graph is acyclic, depth-bounded, and dimensionally consistent.
- Shared batch inputs are counted once.
- Prep steps come before dependent steps and before the meals they supply.
- Firm exclusions apply to flattened ingredients, including nested sauces and components.
- Quantities are positive decimals in stored metric units, with no conversion across dimensions.
- Nutrient values exist only on reviewed shared catalog ingredients; AI and users never write them.
- The rotation places each week at most once.
- Every write rechecks actor, household, and plan revision at commit, whoever made it.
- A failed or cancelled generation never writes plan data. An agent turn's writes are each one
  transaction, logged on the run; a failed or cancelled turn keeps only writes that fully landed.
