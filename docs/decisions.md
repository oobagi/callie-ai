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

Recorded Dec 9 for #46. Details, costs, batches, and fallbacks are in [Deploy](deploy.md).
Items marked *pending* wait on Jaden's yes. Nothing is created before the batch yes.

| Item | Choice |
| --- | --- |
| Project | `csci565-jwatson2-f26` on Jaden's school account, $50 credit; gcloud configuration `csci565` |
| Region | `us-central1` for everything (cheapest tier, every service we need) |
| App servers | Regional managed instance group, 2 × `e2-small`, Container-Optimized OS with cloud-init. `e2-micro` (1 GB) is too tight for nginx, Gunicorn, the worker, and the Auth Proxy. The container startup agent is deprecated, so no `create-with-container`. |
| Worker host | The procrastinate worker runs as a second container on each app server. No extra VM; procrastinate's PostgreSQL locks keep the two workers from running the same job. |
| Database | Cloud SQL PostgreSQL 18, `--edition=ENTERPRISE` (18 defaults to Enterprise Plus, which has no shared-core tier), `db-f1-micro`, 10 GB SSD, automatic backups, Auth Proxy only |
| Images and secrets | Artifact Registry repo in `us-central1`, keep 3 images; Secret Manager |
| Front door | Global external Application Load Balancer, reserved global static IP, Google-managed certificate, HTTP to HTTPS redirect, Cloud NAT for egress |
| Domain | *Pending.* A `.com` at Porkbun, $11.81 a year, bought by Jaden. Cloud Domains now registers through Squarespace, so it saves nothing. Avoid cheap first-year TLDs like `.xyz`; they hurt email delivery. |
| Email | *Pending.* Resend free plan: 3,000 emails a month, 100 a day, 3 domains. SMTP relay, so Django's built-in backend works with no new package. |
| Spend | *Pending.* About $2.05 a day, about $32 from Dec 10 through Dec 25 ([Cost](deploy.md#cost)) |
| Spending controls | $50 budget with alerts at 50, 75, 90, and 100%; teardown by Sat Dec 26 ([Teardown](deploy.md#teardown)) |
| Fallback | Decide Thu Dec 10 at noon: Full, Standard (Cloud Run + Cloud SQL), or Minimal ([Fallbacks](deploy.md#fallbacks)) |

## Open items

| Item | Needed by |
| --- | --- |
| Seed YAML schema and ingredient vocabulary | [Agent queue](plan.md#agent-queue), order 1 |
| Default AI model (after the [provider evaluation](ai.md#provider-evaluation)) and API keys | [Our checklist](plan.md#our-checklist) |
| Write the `/server_info/` redaction rationale in `docs/deploy.md` and the README | #50, #51 |
| Presentation slot and format, if any (deliverables and demo video are due Dec 11) | [Team plan](plan.md#deadlines) |
