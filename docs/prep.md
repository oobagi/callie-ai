# Prep walkthrough and storage

## Walkthrough

Sessions are grouped by cook day. Each starts with a summary (batches, servings, equipment,
active and hands-off time), then ordered steps: shared components, dishes, portioning, labels,
and storage/reheating notes.

- The user checks steps off as they go. Steps that others depend on come first
  ([Data](data.md#invariants)).
- Shared component work appears once (one pot of rice), then each meal it feeds with its portion.
- Each step has active and hands-off minutes; the day shows its total time. There are no time
  limits or time warnings: the household's Effort setting shapes how much Callie plans per cook day.
- Progress survives navigation, logout, and restart. It belongs to the dated plan, so placing a
  saved plan again starts fresh ([Library](library.md#calendar-placement)).
- Batch states follow the checks ([states](data.md#lifecycle-and-deletion)).
- Checking the last step shows "Cook day done" with Review steps, which lists the steps again
  so a mistaken check can be unchecked. The day stays done until a step is unchecked.

## Storage guidance

Seven days of planning doesn't mean seven days in the fridge.

- Every recipe references a reviewed [storage rule](recipes.md#storage-rules): fridge days,
  freezer days or none, reheat note, and source.
- **Automatic freezing:** whenever a plan is built or changed, the planner checks each meal
  against its batch's fridge life. A meal that would be past it is frozen after cooking when its
  storage rule allows freezing, and a thaw step lands the day before. Freezer days still apply.
  Previews, plan pages, and prep show it, so a plan is safe as generated.
- **Can't freeze:** generation sees each recipe's fridge days and plans around them. If a meal
  that can't be frozen still lands past its fridge life, or a manual edit moves it there, it
  shows a warning with an "Add a cook day" fix. The user can still save without fixing it.
- A prompt can't extend a storage limit ([no invented facts](decisions.md#principles)).
- This is rule-driven content, not personalized medical or nutrition advice.

Source: [FoodSafety.gov cold storage chart](https://www.foodsafety.gov/food-safety-charts/cold-food-storage-charts).
