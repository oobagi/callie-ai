# Recipes and seed data

The library is a hybrid: reviewed starter recipes plus AI-written recipes saved after the user
accepts them. AI-generated does not mean tested or reviewed, and a recipe description is not
evidence the dish was cooked or tasted.

## Records

**Recipe** fields: kind (complete dish, reusable component, snack), yield and output unit,
ingredient amounts, component requirements, required equipment, ordered steps with active and
hands-off minutes, storage rule, category/cuisine tags, dietary/allergen tags, provenance, and
reviewed status.

**Ingredient catalog** owns shared names, aliases, categories, unit dimensions, reviewed
exclusion tags, and optional reviewed nutrient values with their USDA FoodData Central source
([Nutrition](nutrition.md#data-source)). AI-written recipes may use ingredients that aren't in
the catalog: unknown ones are auto-created as household-only ingredients with a guessed category,
guessed exclusion tags (allergens included), and no nutrient values. Firm-exclusion checks use
those tags, and the plan preview lists each one under "things to check" in plain words ("Yuzu kosho is new, so Callie guessed its allergens: none found.") with a "Review allergens" link that opens Edit ingredient. There is no separate new-ingredients section. Users can rename
them and fix their tags later.

**Equipment** is have or don't have. Recipes that need equipment the household doesn't have are
excluded from AI shortlists, library-mode picks, and recipe pickers. No capacity limits and no
batch splitting.

**Dietary compatibility:**

- Exclusions are checked against flattened ingredients ([Data](data.md#invariants)), not
  model-written labels.
- An empty tag list is not an "allergen-free" guarantee.

**Provenance:** don't copy arbitrary web recipes. A reference-derived record keeps its source
and transformation notes. Seed records are shared reference data, separate from
household-private recipes.

## Versions and edits

- RecipeVersion is immutable. Editing a seed or saved recipe creates a new household-private
  version; seeds never change for other households.
- Meals keep the version they were placed with. New placements and AI picks use the latest
  version.
- Favorites point at the recipe and open its latest version.

## Starter collection

48 reviewed records: 12 reusable components, 24 complete dishes, and 12 simple snacks.
Cover varied cuisines, shared staples, different prep methods, and clearly described dietary
variants. Not a prerequisite for building the engine.

## Seed pipeline

- Seed data lives in YAML files in the repo: ingredients, equipment, storage rules, and recipes.
- `load_seed` is an idempotent management command. It runs the validators, loads only records
  marked `reviewed: true`, and uses `update_or_create` by stable slug, so re-running creates no
  duplicates. If a reviewed recipe's content changed, it adds a new version instead of editing
  the old one.
- **Validators:** unique slugs, valid references, known units, positive amounts and yields, no
  component cycles, valid step dependencies, a storage rule on every recipe, no price data, and
  no nutrition on recipes. Ingredient nutrient values need an FDC ID, and a per-mL or per-count
  value needs the FDC portion weight it came from.
- **Sources by script:** nutrient values come from USDA FoodData Central (API or bulk CSV)
  through a script, never typed by an agent. Fridge and freezer days come from USDA FoodKeeper
  data or FoodSafety.gov, with a cited source on every rule.
- **Review:** reviewed means the record passes the validators and an independent agent review.
  A reviewer agent on a different model than the writer checks every record against its cited
  sources, sets `reviewed: true` in its own commit, and puts a review table in the PR. No human
  step. Git history is the review log. Reviewed means checked, not culinary-tested.

## Storage rules

A reviewed table referenced by recipes: food type, fridge days, freezer days or none, reheat
note, and source. It loads through `load_seed` and drives the
[food-safety warning](prep.md#storage-guidance).
