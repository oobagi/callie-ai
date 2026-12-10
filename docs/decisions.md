# Decisions and open items

Cross-cutting rules that apply to every feature. Feature pages assume these and don't repeat them.
Data rules (entities, states, invariants) live in [Data](data.md). The stack is listed in
[Architecture](architecture.md#stack).

## Principles

- **The app owns data and math.** Callie is an agent that calls typed tools; Python retrieves
  context, checks constraints, calculates quantities, and commits. See [AI](ai.md).
- **One service layer.** Manual edits, Callie's tools, connected agents (MCP), and scheduled runs
  call the same server-side validation and calculation services, with the same authorization
  rules.
- **Household scoping.** Every read and write derives the household from the signed-in owner.
  See [Accounts](accounts.md#household-ownership).
- **Components are core.** The component graph, cooking batches, and meal allocations are domain
  entities from the first migration. See [Data](data.md#components).
- **Recipes are versioned; plans are edited in place.** Editing a recipe creates a new version.
  Editing a plan changes it directly and keeps a before-snapshot per change for history and Undo
  ([Plan history](data.md#plan-history)).
- **Stable IDs, not names.** Recipes, components, meals, and batches are referenced by ID. Titles
  and ingredient names are editable display text; two dishes can share a name.
- **Save is not place.** Generating, saving, and placing on the calendar are separate actions.
  Only a dated plan has batches, shopping lines, and prep progress. See [Library](library.md).
- **Callie acts; Undo covers it.** Edits by hand, by Callie, or by a connected agent apply
  directly and can be undone. Callie asks first only for what Undo can't bring back
  ([AI](ai.md#tools)). A generated plan is a new draft and stays a preview until Save; a failed,
  cancelled, or discarded generation never touches saved data.
- **Edits keep progress.** When a plan changes, its batches, prep steps, and shopping lines
  recalculate. Checks and user edits stay on the steps and lines that still exist.
- **Warn, don't block or rewrite.** Diet conflicts and food-safety limits show
  warnings with suggested fixes. The user can still save, and nothing changes planned meals
  automatically. The one automatic step is freezing a meal that would outlast its fridge life;
  that changes storage, not the meal ([Prep](prep.md#storage-guidance)).
- **No invented facts.** No prices, no AI-invented storage durations or nutrient values, no
  mass↔volume conversions of quantities, no "tested" label on untested recipes. Nutrition is
  shown only as estimates computed from reviewed per-ingredient USDA FoodData Central values
  ([Nutrition](nutrition.md)).
- **Firm vs soft.** Firm exclusions always apply ([checked on flattened
  ingredients](data.md#invariants)); soft preferences can be overridden per request.
- **Provider independence.** PydanticAI with a configurable provider; no automatic fallback to an
  unrelated provider.

- **One shopping list (Dec 3).** One household list chosen by date window replaces per-plan
  lists, because people shop by date, not by plan ([Shopping](shopping.md)).

## Changes from the proposal

- **Pantry cut.** The approved proposal includes optional pantry input, pantry deductions on the
  shopping list, pantry updates after shopping or cooking, a Pantry page, and a PantryItem model.
  All of it is cut to keep the scope buildable; the shopping list always lists everything a plan
  needs. This deliberately differs from the approved proposal, and the owner will tell the
  instructor.

## Cloud

Recorded Dec 9 for #46. Jaden chose Standard over Full on Dec 9. Details and costs are in
[Deploy](deploy.md).

| Item | Choice |
| --- | --- |
| Project | `csci565-jwatson2-f26` on Jaden's school account, $50 credit; gcloud configuration `csci565` |
| Region | `us-central1` for everything (cheapest tier, every service we need) |
| Web | Cloud Run `callie-web`, 1 vCPU, 512 MiB, min and max 2 instances, request-based billing, default `run.app` URL |
| Worker host | One free-tier `e2-micro` VM, Container-Optimized OS with cloud-init: the procrastinate worker plus the Auth Proxy. Not on Cloud Run, because request-based billing throttles CPU between requests. An ephemeral external IP gives it outbound access, so no NAT. |
| Database | Cloud SQL PostgreSQL 18, `--edition=ENTERPRISE` (18 defaults to Enterprise Plus, which has no shared-core tier), `db-f1-micro`, 10 GB SSD, automatic backups, no authorized networks |
| Images and secrets | Artifact Registry repo in `us-central1`, keep 3 images; Secret Manager |
| Domain and email | None. No domain means no sending domain, so reset email waits on #61. |
| Spend | About $1.17 a day, about $19 from Dec 10 through Dec 25 ([Cost](deploy.md#cost)) |
| Spending controls | $50 budget with alerts at 50, 75, 90, and 100%; teardown by Sat Dec 26 ([Teardown](deploy.md#teardown)) |
| Not chosen | Full (load balancer, instance group, NAT, domain), about $2.05 a day. Standard is a Cloud Run hybrid, not the handout's Full Deployment, so Jaden tells the instructor. |

## Open items

| Item | Needed by |
| --- | --- |
| Seed YAML schema and ingredient vocabulary | [Agent queue](plan.md#agent-queue), order 1 |
| Default AI model (after the [provider evaluation](ai.md#provider-evaluation)) and API keys | [Our checklist](plan.md#our-checklist) |
| Write the `/server_info/` redaction rationale in `docs/deploy.md` and the README | #50, #51 |
| Presentation slot and format, if any (deliverables and demo video are due Dec 11) | [Team plan](plan.md#deadlines) |
