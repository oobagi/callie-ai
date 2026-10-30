# Prep walkthrough and storage

## Walkthrough

Sessions are grouped by cook day. Each starts with a summary (batches, servings, equipment,
active and hands-off time), then ordered steps: shared components, dishes, portioning, labels,
and storage/reheating notes.

- The user checks steps off as they go. Steps that others depend on come first
  ([Data](data.md#invariants)).
- Shared component work appears once (one pot of rice), then each meal it feeds with its portion.
- Each step has active and hands-off minutes. If a cook day's active minutes exceed the
  household's available time for that day, the day shows a warning.
- Progress survives navigation, logout, and restart. It belongs to the dated plan, so placing a
  saved plan again starts fresh ([Library](library.md#calendar-placement)).
- Batch states follow the checks ([states](data.md#lifecycle-and-deletion)).

## Storage guidance

Seven days of planning doesn't mean seven days in the fridge.

- Every recipe references a reviewed [storage rule](recipes.md#storage-rules): fridge days,
  freezer days or none, reheat note, and source.
- **Food-safety warning:** if a meal falls after its batch's fridge life, the meal shows a
  warning with suggested fixes:
  - "Freeze it and add a thaw step," when the storage rule allows freezing. The meal is frozen
    after cooking and thawed the day before; freezer days still apply.
  - "Add a cook day," so a later batch supplies the meal.
- The user can still save without fixing it.
- A prompt can't extend a storage limit ([no invented facts](decisions.md#principles)).
- This is rule-driven content, not personalized medical or nutrition advice.

Source: [FoodSafety.gov cold storage chart](https://www.foodsafety.gov/food-safety-charts/cold-food-storage-charts).
