# Shopping

Each dated plan has one shopping list with everything its batches need. There is no pantry
([why](decisions.md#changes-from-the-proposal)).

## Shopping calculation

1. Walk the plan's cooking batches. Each batch expands once, excluding inputs supplied by another
   batch ([example](data.md#components)).
2. Combine matching ingredients across the plan's batches within one unit dimension. An amount in
   an incompatible unit stays a separate line ([units](data.md#quantities-and-units)).
3. Group lines by ingredient category.
4. Show amounts in the household's display units.

## List scope and identity

- One list per dated plan. Two placements of one saved plan get independent lists.
- No date-window lists and no lists that span plans.
- Saved plans and drafts show a grocery estimate with no checks.
- The Shopping List page picks a dated plan (default: the next upcoming one) and shows checked
  and total counts and the plan's cook dates.
- Shopping is a planning aid: no prices, payment, checkout, or store stock.

## Checks, edits, and recalculation

- Users can edit a line's quantity, add their own items, and check items off as they buy. Checks
  and edits persist across logout and restart.
- When the plan changes, the list recalculates. Lines are identified by ingredient and unit
  dimension; checks and edited quantities stay on lines that still exist
  ([Edits keep progress](decisions.md#principles)). User-added items always stay.
