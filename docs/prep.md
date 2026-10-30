# Prep walkthrough and storage

## Walkthrough

Sessions are grouped by cook day. Each starts with a summary (batches, portions, equipment,
active/total time), then a guided sequence: gather, prepare shared components, cook, assemble,
portion, label destinations, and review storage/reheating.

- Shared component work is tracked once, then each assembly use. Cooked rice can supply several
  meals; show which portions are reserved and which remain.
- Equipment limits can split work into multiple batches. Cooking time doesn't scale linearly
  with servings.
- Each task has a pending/in-progress/completed state and dependencies. Required steps come
  before the steps and meals that depend on them.
- Progress survives navigation, logout, and restart. It belongs to the dated plan, so a reused
  saved plan starts fresh ([Library](library.md#calendar-placement)).
- Correcting a completed task goes through an explicit review of dependent work.
- Finishing a batch asks once for actual yield and pantry use. No raw-ingredient inventory edits
  after each leftover meal ([Pantry](pantry-shopping.md#purchases-cooking-and-edits)).

## Storage guidance

Seven days of planning doesn't mean seven days in the fridge.

- Store reviewed guidance per food/preparation type, with its authoritative source. The
  FoodSafety.gov chart lists 3-4 refrigerated days for several leftovers, including cooked
  meat/poultry and soups/stews; rules vary by food.
- Later meals may need another cook session or freezer/thaw handling. Dated storage checks run
  at calendar placement.
- Unknown handling rules must be resolved, never filled with AI-invented dates. A prompt can't
  extend a storage limit.
- The walkthrough shows reviewed storage/reheat references and labels tied to actual cook times.
- This is rule-driven content, not personalized medical or nutrition advice.
- Review cooking/reheating guidance from official sources separately when writing seed steps.

Source: [FoodSafety.gov cold storage chart](https://www.foodsafety.gov/food-safety-charts/cold-food-storage-charts).
