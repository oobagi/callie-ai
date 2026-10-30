# Library, calendar placement, and edits

Generating, saving, and placing on the calendar are separate actions. A saved item can be reused
without AI. Each calendar placement has its own dates, prep progress, and purchases.

| Object | Meaning |
| --- | --- |
| Recipe | Versioned instructions, ingredients/components, output yield, and cooking requirements. |
| Saved meal | A saved recipe or assembly with default portions and a suggested meal slot. |
| Saved plan | Reusable 1-7-day pattern with relative day/slot positions and shared prep requirements. |
| Calendar placement | A dated instance of a saved plan or meal for selected participants. |
| Prep session | Concrete batches and tasks that supply the dated meals. |
| Repeat rule | Instructions for future placements or fresh drafts ([Schedules](schedules.md)). |

A saved plan uses Day 1-7, not a particular calendar week. Meal occasions have a slot index so
multiple snacks stay distinct. Saving a single meal can reuse its recipe version; it never needs
a separate recipe per person or date.

## Generate and preview

**Request:** meal or plan, 1-7 days for plans, participants, meal/snack coverage, relative
cooking days, cooking preferences, and an optional prompt. A prompt can emphasize cuisine,
ingredient use, simplicity, or repetition; firm exclusions still apply. A date is optional until
placement. Relative prep days describe how the pattern is cooked; dated storage checks run at
placement.

**Job progress:** paid calls start only from an explicit generate action. Show the real
queued/running/completed/failed state and allow cancel. Progress labels name stages actually
performed, never verification that hasn't happened. Failure or cancel keeps saved items and the
active week and offers a bounded retry.

**Preview:** eating pattern, cooking sessions, shared components, portions, quantities, prep
steps, unresolved conflicts, and estimated groceries. The estimate reserves no pantry stock.

**Actions:** Save, Save and schedule, Edit, Discard.

- Save accepts the version into the household library.
- Save and schedule saves first, then opens date/participant selection.
- Neither overwrites an existing placement without review.
- Drafts look visibly different from saved items, and saved items from scheduled ones.

## Saved plans view

- Lists name, length, serving defaults, prep summary, and next scheduled use.
- Search/filter by name, cuisine, favorites, and compatibility.
- Empty library offers Generate plan and a link to Recipes.

Plan detail sections:

- **Meals:** relative days, meal/snack slots, portions, recipe details, component reuse.
- **Schedule:** calendar placements, repeat settings, links to dated instances.
- **Prep:** reusable cooking/assembly walkthrough and equipment.
- **Groceries:** full requirement template, before dated pantry reservations and purchases.

Actions: Schedule, Duplicate, Edit as new version, Favorite, Archive. Recipes get the same
private-library and favorite behavior. Saved, draft, scheduled, and archived are independent
attributes, not one status flag.

## Calendar placement

1. Pick the saved version, then a start date (plan) or date/slot (meal), participants, and portions.
2. Preview the dated meals, concrete batches, pantry reservations, and shopping changes.
3. On apply, recheck restrictions, equipment, storage rules, and household ownership.

- One dated plan instance covers at most 7 consecutive days; repeats create new instances.
- If a date/slot is already taken for a participant, offer Keep existing, Replace selected, or
  another date. Different household groups can have different meals in the same slot.
- Placement creates fresh batch, task, and purchase state and keeps the source versions. Using
  one saved plan in two weeks shares no prep tasks or grocery checks.
- Confirmed pantry stock is reserved across weeks without double allocation.

## Editing

Manual edits: change quantities, move or remove an occurrence, pick a saved replacement. AI
edits: e.g. "swap Wednesday lunch" or "use tofu instead". Both go through the same services.
AI changes preview affected meals, batches, portions, prep steps, and shopping deltas before
acceptance; unrelated accepted meals stay unchanged.

- **Pin** meals to protect them from changes.
- **Repeated meals:** edits default to This occurrence ([Schedules](schedules.md#exceptions-and-edits)).
- **Stale edits:** if the accepted plan, constraints, or rule version changed while a job ran,
  reject or deliberately rebase.
- **Undo** creates a new accepted version; it doesn't undo purchases or completed cooking.
- **Dated meal edits** change only that placement. Saving them to the library is a separate
  action that creates a new saved version.
- **Saved plan edits** create a new version. Existing placements stay on their accepted version;
  the user can explicitly preview updating future placements.
- **Regenerate** produces a candidate draft. The accepted plan and shopping stay intact until the
  replacement is accepted.
- **Unschedule** removes future allocations/reservations and recalculates shopping. Completed
  cooking stays recorded; unused cooked portions stay visible.
- **Archive** hides an item from normal selection; historical placements keep their snapshots.
  Active repeat rules must be paused or retargeted before their required item is removed.
- **Delete** unreferenced drafts with no orphaned children. Referenced versions are retained or
  protected; deletion never cascades into another accepted week.
