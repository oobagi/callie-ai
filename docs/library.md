# Library, calendar placement, and edits

The library holds favorite recipes and saved plans. Both can be reused without AI. Generating,
saving, and placing on the calendar are separate actions ([principles](decisions.md#principles)).

| Object | Meaning |
| --- | --- |
| Recipe | Versioned instructions, ingredients/components, yield, and equipment. Favorite it to keep it in the library ([Recipes](recipes.md)). |
| Saved plan | Reusable 1-7-day plan with relative days, meal slots, eaters, and cook days. |
| Dated plan | A saved plan or recipe placed on dates. It owns its batches and prep progress, and adds its shopping lines to the household list; its Groceries tab shows them. |
| Schedule | Places saved plans or recipes every week ([Schedules](schedules.md)). |

A saved plan uses Day 1-7, not a calendar week. Meal slots have an index so several snacks stay
distinct.

A recipe can go on the calendar or into a schedule directly: pick it, then a date (or schedule)
and meal slot. Underneath, this creates a 1-day plan with one meal, so recipes and plans share a
single placement and scheduling path. These one-meal plans don't appear in the Saved plans list.

## Generate and preview

**Request:** 1-7 days, eaters, meal/snack coverage, cook days, and an optional prompt. A prompt
can emphasize cuisine, ingredients, simplicity, or repetition; firm exclusions still apply. A date
is optional until placement.

**Job progress:** paid calls start only from an explicit Generate action. Show the run's real
state ([states](data.md#lifecycle-and-deletion)) and allow Cancel. Progress labels name stages
actually performed. A failed or cancelled run offers Retry.

**Preview:** meals, cook days, shared components, servings, quantities, prep steps (including
freeze and thaw), warnings, newly created ingredients, and a grocery estimate.

**Actions:** Save, Save and schedule, Edit, Discard.

- Save adds the draft to Saved plans.
- Save and schedule saves first, then opens [calendar placement](#calendar-placement).
- Edit uses the same two ways as any plan ([Editing](#editing)).
- Discard deletes the draft.
- Drafts look visibly different from saved plans, and saved plans from dated ones.

## Saved plans view

- Lists name, length, servings, cook days, and next scheduled use.
- Search/filter by name, cuisine, and favorites. Plans that break current restrictions show the
  warning badge ([Onboarding](onboarding.md#saving-and-later-changes)).
- Empty library offers Generate plan and a link to Recipes.

Plan detail sections:

- **Meals:** relative days, meal/snack slots, eaters, servings, recipe details, component reuse.
- **Schedule:** dated uses and the schedules that list this plan.
- **Prep:** cooking and assembly steps and equipment.
- **Groceries:** full requirement estimate, with no checks.

Actions: Place on calendar, Add to schedule, Duplicate, Edit, Favorite, Archive. Editing a saved
plan changes it in place; dated plans already placed keep their own copy. Recipes get the same
favorite behavior.

## Calendar placement

1. Pick a saved plan and a start date, or a recipe and a date and meal slot.
2. Preview the dated meals, warnings, and clashes.
3. Apply. The server rechecks household ownership and creates a dated plan with its own batches,
   shopping lines, and prep progress.

- One dated plan covers at most 7 consecutive days.
- Placing one saved plan twice gives two independent dated plans.
- **Clashes:** if a meal slot on a date already has a meal, the preview lists each clash with
  three choices:
  - **Keep existing:** the new meal isn't placed.
  - **Replace:** the old meal is removed from its plan as a normal change in that plan's history,
    so Undo brings it back.
  - **Keep both:** both meals stay in the slot.

## Editing

Dated plans, saved plans, and unsaved drafts all edit the same two ways.

1. **Manual:** on the plan page, change a meal's recipe, servings, eaters, or day/slot, delete a
   meal, or add a cook day (a new batch for the meals that need it). Changes apply immediately.
   Freezing is automatic; adding a cook day is the [food-safety fix](prep.md#storage-guidance)
   for meals that can't be frozen.
2. **Ask Callie:** say it in plain words ("make Tuesday vegetarian", "use tofu instead of
   chicken", "drop Friday's snack"). Callie makes the change right away and replies with what
   changed in meals, prep, and shopping; "undo that" reverts the turn. Unrelated meals stay
   unchanged ([the agent](ai.md#the-agent)). A connected agent can make the same edits over
   [MCP](ai.md#mcp-server).

- **Undo** reverts the last change, and **History** lists every change and who made it (you,
  Callie, or a connected agent) ([Plan history](data.md#plan-history)).
- Editing a dated plan never changes its source saved plan. **Save to library** copies the dated
  plan's meals into a new saved plan.
- **Remove** takes a dated plan off the calendar, with its shopping lines and prep.
- Editing a recipe creates a private version ([Recipes](recipes.md#versions-and-edits)).
