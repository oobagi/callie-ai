# Shopping

The household has one shopping list, viewed one calendar week at a time. Every dated plan adds
the lines its batches need. There is no pantry ([why](decisions.md#changes-from-the-proposal)).

## Shopping calculation

1. For each dated plan, walk its cooking batches. Each batch expands once, excluding inputs
   supplied by another batch ([example](data.md#components)). This gives the plan's own lines.
2. For the selected week, take the lines of every dated plan's batches cooked that week, from
   Monday (or today, in the current week) through Sunday. Combine matching ingredients across
   plans for the same batch cook date and unit dimension. An amount in an incompatible unit stays
   a separate line ([units](data.md#quantities-and-units)).
3. Show each cook date as its own section, and group its lines by ingredient category.
4. Show amounts in the household's display units.

## List scope and identity

- The Planner's week picker moves between calendar weeks, Monday to Sunday: "This week",
  "Next week", then dates ("Dec 21–27"). The next cook day's week opens by default, or this week
  with no cook day ahead. No plan picker.
- Each cook date in the week that has shopping is a section with a date heading ("Wednesday,
  Dec 16"), even when separate plans or recipes put it there. Cook dates already past are left
  out.
- The subtitle gives the week's dates: "Dec 14–20".
- Each computed line belongs to one dated plan and one batch cook date. Within that date,
  combine matching ingredients with the same unit dimension. A cook date's section merges the
  contributing lines across plans. Household-added items keep their existing lifecycle.
- Removing a dated plan removes its lines from the list.
- A dated plan's Groceries tab on the plan page shows only that plan's lines. Saved plans and
  drafts show a grocery estimate with no checks.
- Shopping is a planning aid: no prices, payment, checkout, or store stock.

## Checks, edits, and recalculation

- Users can edit a line's quantity, add their own items, and check items off as they buy. Checks
  and edits persist across logout and restart.
- Checking a merged ingredient checks only the lines contributing to that cook date's section. Divide
  an edited quantity among those same lines in proportion to their computed amounts.
- Example: Sunday needs 200 g of raw rice from one plan and 100 g from another. Wednesday
  needs 400 g from the first plan. Sunday shows 300 g. Change Sunday to 240 g and check it.
  The Sunday lines now have overrides of 160 g and 80 g. Wednesday still shows 400 g,
  unchecked. Both sections keep their values after a rebuild and a fresh login, whether the two
  dates fall in one week or two.
- User-added items (paper towels) belong to the household, not a plan. They show once, in a
  "Your items" section on the default week, until "Clear bought" removes them. Checked items move
  to a Bought list inside their own section.
- When a plan changes, its lines recalculate. Checks and edited quantities stay on lines that
  still exist ([Edits keep progress](decisions.md#principles)). User-added items always stay.
- Callie's shopping tools (add an item, change an amount, check or uncheck) act on this same
  list the same way.
