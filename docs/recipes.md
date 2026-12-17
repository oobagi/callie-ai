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
- Meals keep the version they were placed with. New placements and AI picks use the
  household's current version: its own newest edit if it has one, else the newest seed
  version. A seed update never hides a household's own edit.
- Favorites point at the recipe and open its current version for the household.

## Starter collection

128 reviewed records: 20 reusable components (8 of them sides), 92 complete dishes (breakfast, lunch, and dinner), and 16 simple snacks. The first 48 and the Dec 2026 expansion of 80 are outlined in `seed/OUTLINE.md`.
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

## Seed format

Files in `seed/`, read with `yaml.safe_load`. Samples: `seed/ingredients.yaml`,
`seed/equipment.yaml`, `seed/storage_rules.yaml`, and one file per recipe in
`seed/recipes/<slug>.yaml`.

**Every record** has:

- `slug`: stable ID, lowercase letters, digits, and hyphens. Unique within its kind; a recipe's
  file name is its slug. Never renamed once loaded; references use slugs.
- `reviewed`: `true` or `false`. `load_seed` skips `false` records, and a reviewed record may
  reference only reviewed records.
- Provenance: `provenance` (`source`, plus `url`, `author`, or `notes` as needed). Storage
  rules use `sources` instead (below).

**Units.** Every amount is `{amount, unit}` with `unit` one of `g`, `mL`, or `count`, and a
positive number. An ingredient's `dimension` fixes its unit: `mass` is `g`, `volume` is `mL`,
`count` is `count`. A recipe line must use its ingredient's unit. Load amounts as `Decimal`
through `str()`, never as floats.

**Ingredient** (`ingredients:` list): `slug`, `name`, `aliases` (list), `category`,
`dimension`, `exclusion_tags` (list), `shoppable` (boolean, default `true`), optional `nutrients`,
`provenance`, `reviewed`.

- `shoppable`: `false` for items people don't buy, like tap water. The shopping list (#18)
  skips their lines; prep and nutrition still count them.

- `category`, used to group shopping lines: `produce`, `meat-seafood`, `dairy-eggs`,
  `grains-pasta`, `bakery`, `canned-jarred`, `condiments-sauces`, `oils-vinegars`,
  `spices-seasonings`, `baking`, `frozen`, `other`.
- `exclusion_tags`: the nine major US allergens `milk`, `egg`, `fish`, `crustacean-shellfish`,
  `tree-nut`, `peanut`, `wheat`, `soy`, `sesame`; plus `gluten`, `mollusc`, `meat` (beef,
  pork, lamb, game), `pork`, `beef`, `poultry`, `alcohol`, `animal-product` (anything from an
  animal, including eggs, dairy, honey, and gelatin). Tag every one that applies. An empty
  list means none apply, not "checked allergen-free" ([dietary compatibility](#records)).
- `nutrients`: `fdc_id`, `data_type` (`foundation` or `sr_legacy`), `fdc_description`, `per`
  (`100 g`, `100 mL`, or `1 count`, matching `dimension`), and `kcal`, `carbs_g`,
  `protein_g`, `fat_g`. A `100 mL` or `1 count` basis also needs `portion`: the FDC portion's
  `description` and `grams`, plus `ml` for volume. Values are the FDC per-100 g values times
  `grams / 100` (count) or `grams / ml` (volume). The FDC script writes this block.

**Equipment** (`equipment:` list): `slug`, `name`, `provenance`, `reviewed`.

**Storage rule** (`storage_rules:` list): `slug`, `food_type`, `fridge_days` (positive
integer), `freezer_days` (positive integer, or `null` for don't freeze), `reheat_note`,
`sources` (one or more `{title, url, says}`, where `says` quotes the times), `reviewed`. Use the
low end of a source's range and count a month as 30 days. When a recipe mixes foods, use the
shortest fridge time and `null` if any part can't be frozen, citing each source.

**Recipe** (one per file): `slug`, `title`, `kind` (`dish`, `component`, or `snack`),
`summary`, `yield`, `serving_amount` (components only), `storage_rule` (slug), `equipment`
(slugs), `tags` (`cuisine` and `category` lists of free-text lowercase words), `ingredients`, `components`, `steps`,
`provenance`, `reviewed`.

- **Scaling rule:** every ingredient and component amount is for one batch of the recipe's
  stated `yield`. Dishes and snacks yield N servings, written `{amount: N, unit: count}`.
  Components yield `g`, `mL`, or `count` and carry `serving_amount` for when one is served as
  its own meal. Per serving = amount / yield for dishes and snacks, and amount x
  `serving_amount` / yield for a component served alone. `serving_amount.unit` must equal the
  component's `yield.unit`.
- `ingredients`: `{ingredient: slug, amount, unit}`.
- `components`: `{recipe: slug, amount, unit}`. The child must be a `component` and `unit` must
  match the child's yield unit. No cycles, depth at most 4 ([Components](data.md#components)).
- `steps`: ordered list of `{id, text, active_minutes, hands_off_minutes, after}`. `id` is
  unique within the recipe; `after` lists earlier step ids. Minutes are whole numbers, 0 or
  more. Component steps live in the component's own file.
- No allergen or diet tags on recipes: they come from flattened ingredients
  ([dietary compatibility](#records)). No prices and no nutrition on recipes.
- `provenance.source`: `original` or `adapted`; `adapted` needs `reference` (URL or title) and
  `notes` on what changed.

Example: `rice-bowl-with-egg` yields 2 servings and needs 300 g of `steamed-white-rice`, so one
serving draws 150 g of rice, the component's own `serving_amount`. The rice component yields
1,000 g from 330 g raw rice, so that serving counts 49.5 g of raw rice
([Nutrition](nutrition.md#acceptance-examples)).

## Storage rules

A reviewed table referenced by recipes: food type, fridge days, freezer days or none, reheat
note, and source. It loads through `load_seed` and drives the
[food-safety warning](prep.md#storage-guidance).
