# Shopping

The household has one shopping list, viewed one cook day at a time. Every dated plan adds the lines
its batches need. There is no pantry ([why](decisions.md#changes-from-the-proposal)).

## Shopping calculation

1. For each dated plan, walk its cooking batches. Each batch expands once, excluding inputs
   supplied by another batch ([example](data.md#components)). This gives the plan's own lines.
2. For the selected cook day, take the lines of every dated plan's batches cooked from the day
   after the previous cook day (or today) through that cook day, and combine matching ingredients across plans within one unit dimension. An amount
   in an incompatible unit stays a separate line ([units](data.md#quantities-and-units)).
3. Group lines by ingredient category.
4. Show amounts in the household's display units.

## List scope and identity

- Tabs at the top pick the cook day you're shopping for: "This week" and "Next week". A
  household that cooks more than once a week gets day names instead ("Wednesday", "Sunday",
  "Next Wednesday"), up to three tabs. The next cook day is selected by default. No plan picker.
- With no cook day ahead, there are no tabs and the list covers the next 7 days.
- The subtitle gives the selected cook day's date: "Buy by Sun, Nov 22".
- Under the hood each dated plan keeps its own computed lines, identified by plan, ingredient,
  and unit dimension. The page merges them, so plan edits recalculate correctly and checks
  survive.
- Removing a dated plan removes its lines from the list.
- A dated plan's Groceries tab on the plan page shows only that plan's lines. Saved plans and
  drafts show a grocery estimate with no checks.
- Shopping is a planning aid: no prices, payment, checkout, or store stock.

## Checks, edits, and recalculation

- Users can edit a line's quantity, add their own items, and check items off as they buy. Checks
  and edits persist across logout and restart.
- Checking a merged line checks every plan line under it. Editing a merged line's amount sets
  the user amount on its plan lines in proportion to their computed amounts (one plan: just
  that line).
- User-added items (paper towels) belong to the household, not a plan. They show on the default
  (next cook day) tab until checked. Checked items move to a Bought section; "Clear bought" removes checked
  user-added items.
- When a plan changes, its lines recalculate. Checks and edited quantities stay on lines that
  still exist ([Edits keep progress](decisions.md#principles)). User-added items always stay.
- Callie's shopping tools (add an item, change an amount, check or uncheck) act on this same
  list the same way.
