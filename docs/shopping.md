# Shopping

The household has one shopping list, viewed one cook day at a time. Every dated plan adds the lines
its batches need. There is no pantry ([why](decisions.md#changes-from-the-proposal)).

## Shopping calculation

1. For each dated plan, walk its cooking batches. Each batch expands once, excluding inputs
   supplied by another batch ([example](data.md#components)). This gives the plan's own lines.
2. For the selected cook day, take the lines of every dated plan's batches cooked from the day
   after the previous cook day (or today) through that cook day, and combine matching ingredients across plans for the same batch cook date and unit dimension. An amount
   in an incompatible unit stays a separate line ([units](data.md#quantities-and-units)).
3. Group lines by ingredient category.
4. Show amounts in the household's display units.

## List scope and identity

- Tabs at the top pick the cook day you're shopping for: "This week" and "Next week". A
  household that cooks more than once a week gets day names instead ("Wednesday", "Sunday",
  "Next Wednesday"), up to three tabs. The next cook day is selected by default. No plan picker.
- With no cook day ahead, there are no tabs and the list covers the next 7 days.
- The subtitle gives the selected cook day's date: "Buy by Sun, Nov 22".
- Each computed line belongs to one dated plan and one batch cook date. Within that date,
  combine matching ingredients with the same unit dimension. The cook-day tab merges the
  contributing lines across plans. Household-added items keep their existing lifecycle.
- Removing a dated plan removes its lines from the list.
- A dated plan's Groceries tab on the plan page shows only that plan's lines. Saved plans and
  drafts show a grocery estimate with no checks.
- Shopping is a planning aid: no prices, payment, checkout, or store stock.

## Checks, edits, and recalculation

- Users can edit a line's quantity, add their own items, and check items off as they buy. Checks
  and edits persist across logout and restart.
- Checking a merged ingredient checks only the lines contributing to that cook day. Divide
  an edited quantity among those same lines in proportion to their computed amounts.
- Example: Sunday needs 200 g of raw rice from one plan and 100 g from another. Wednesday
  needs 400 g from the first plan. Sunday shows 300 g. Change Sunday to 240 g and check it.
  The Sunday lines now have overrides of 160 g and 80 g. Wednesday still shows 400 g,
  unchecked. Both tabs keep their values after a rebuild and a fresh login.
- User-added items (paper towels) belong to the household, not a plan. They show on the default
  (next cook day) tab until checked. Checked items move to a Bought section; "Clear bought" removes checked
  user-added items.
- When a plan changes, its lines recalculate. Checks and edited quantities stay on lines that
  still exist ([Edits keep progress](decisions.md#principles)). User-added items always stay.
- Callie's shopping tools (add an item, change an amount, check or uncheck) act on this same
  list the same way.
