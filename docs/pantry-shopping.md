# Pantry and shopping

The pantry helps planning but is never a chore. With it skipped, the app still makes a useful
plan and a complete shopping list.

## Pantry input

- Onboarding: optional free text, common-staple picks, or ingredient chips.
- Later: fast have/low/out controls with an optional exact amount and unit. Presence alone is valid.
- AI may map free text to proposed ingredient identities; the user confirms ambiguous matches.
- Show when each item was last confirmed; never assume an entry stays accurate.
- Optional, visible, editable household setting: "assume these staples".
- No barcode, camera, receipt import, or mandatory per-item gram entry. Exact tracking is
  available, never required.

| Pantry state | Planning | Shopping |
| --- | --- | --- |
| Exact amount, compatible unit | Prefer using it; reserve within confirmed amount | Deduct the reserved amount once. |
| Have, amount unknown | Treat as a recipe preference | Show "Check pantry"; keep the full required quantity until the user confirms an amount or marks it covered. |
| Low | Prefer limited use where sensible | Ask for the amount; no invented deduction. |
| Out, or pantry skipped | Assume no supply | Include the full purchase. |

"Have" doesn't mean enough for every batch. Reservations across overlapping accepted plans never
claim the same confirmed stock twice.

## Shopping calculation

1. Resolve the scheduled component/batch graph.
2. Sum raw requirements once per scheduled batch, excluding child outputs supplied by another
   batch ([example](data.md#components)).
3. Normalize to canonical ingredient identity and compatible units with explicit conversions.
4. Allocate confirmed pantry stock across this plan and other active reservations.
5. Compute nonnegative deficits and group by ingredient category.
6. Apply user overrides, stored separately with their origin; show changed quantities.

Units:

- Decimal arithmetic. Same-dimension conversions (g/kg, mL/L) use known factors.
- Mass-to-volume needs a reviewed ingredient-specific factor; count-to-weight needs an explicit
  reference. Otherwise keep incompatible quantities as separate lines; never guess.
- Package rounding needs known package sizes and is separate from recipe quantities.

## List scope and identity

- The shopping page selects a dated plan or date window and shows what it covers. If the window
  changes, explain which dated requirements are included.
- An undated saved plan has a grocery template with full requirements: no purchase checks, no
  pantry deductions.
- Checked state and overrides persist by stable MealPlan/ingredient/unit identity across edits.
  A date window filters or aggregates those items; it is not a separate purchase ledger.
- Two dated uses of one saved plan, or any intentionally new placement, get independent,
  fresh checklist state.
- Opening the planner, changing a library filter, or advancing a rotation view never resets purchases.
- Show total/checked counts and upcoming prep dates. Shopping is a planning aid; no payment,
  checkout, or retailer stock claims.

## Purchases, cooking, and edits

- Checking an item purchased changes checklist state only. A single "add selected purchases to
  pantry" confirmation, with editable amounts, adds stock through idempotent events that
  reference the underlying item IDs, so repeats never double-add.
- Accepting a dated placement creates reservations, not consumption. Saving an undated item
  reserves nothing.
- Finishing a prep batch offers one compact confirmation of actual yield and pantry use.
  Eating cooked leftovers reduces batch availability, not raw ingredients again.
- An edit recomputes deficits, releases unneeded reservations, and keeps user overrides and
  purchased state by stable ingredient/unit identity. If a needed quantity changes after
  purchase, show the difference.
- Completed batches stay as history. Removing an already-cooked meal leaves its portions available.
- Version acceptance updates reservations and requirements in one transaction, with stock locking
  ([Data](data.md#plan-versions-and-execution)). Historical versions hold no live inventory claims.
  Each purchase and each consumption is recorded once as a ledger event.
