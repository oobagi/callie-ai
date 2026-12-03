# Nutrition

Estimated calories, carbs, protein, and fat for a dated plan, computed from sourced ingredient
data. Numbers never come from the AI ([No invented facts](decisions.md#principles)).

## User goal

See roughly what a planned week adds up to, per person and per eater, and which meals carry the
most calories, without logging food or setting targets.

## What it shows

Opened from the Nutrition item in the sidebar (desktop) and the Planner header (phone), at
`/nutrition/`. Matches the
Desktop and Mobile "Nutrition" screens in `design/callie.pen`.

- **Header:** "Nutrition", the plan name and dates (phone: dates and the selected view). The plan
  is chosen as on [Shopping List](shopping.md#list-scope-and-identity): the current or next
  upcoming dated plan by default, any dated plan by picker.
- **View tabs:** "Per person", then one tab per eater on the plan.
  - **Per person:** one standard serving (portion size 1) of every meal in the plan.
  - **An eater:** only the meals that eater is on, scaled by their
    [portion size](data.md#portions). With a servings override, their share scales by the
    override divided by the meal's default servings.
- **Daily average card:** kcal a day; a split bar and legend for carbs, protein, and fat with
  grams and percent of macro calories, in the `macroDefaults` colors
  ([Design](design.md#look)).
- **Calories by day:** one stacked bar per plan day (carbs, protein, fat), with the day's kcal
  total above it.
- **Per meal:** each recipe in the plan with its thumbnail, name, and kcal per serving for the
  selected view, or "No data yet".
- **Partial-data note** (when needed): "Counts 9 of 10 meals. Edamame has no nutrition data yet."
- **Source line:** "Estimates from USDA FoodData Central ingredient data. Not medical advice."
- The Ask Callie bar floats at the bottom as on other pages.

The same numbers appear elsewhere through two shared controls:

- **Macro Bar** (desktop): on a recipe page, kcal and grams per serving; Planner Today's side
  panel shows "Today's nutrition" with one row per eater on today's meals (the account holder's
  own profile first, as "You"): kcal, a split bar, and carbs, protein, and fat grams, each
  scaled by that eater's portion. A Details link opens the Nutrition page.
- **Macro Mini** (phone): kcal and C/P/F grams on Planner meal rows, per standard serving.

Both are hidden, not zeroed, when the recipe or day has no data.

## Data source

- Each shared catalog ingredient may carry four values: energy (kcal), carbohydrate, protein,
  and fat (g). They come from [USDA FoodData Central](https://fdc.nal.usda.gov/) (public
  domain), stored in `seed/ingredients.yaml` with the FDC ID and data type (Foundation or SR
  Legacy preferred).
- Values are per the ingredient's own unit dimension: per 100 g, per 100 mL, or per 1 count. A
  per-mL or per-count value uses the FDC entry's own portion weight (for example "1 large egg =
  50 g"), recorded in the seed. That weight is used only for nutrients, never to convert
  shopping or recipe quantities ([units](data.md#quantities-and-units)).
- A script pulls the values from FDC; agents never type them. A reviewer agent checks them with
  the rest of the ingredient record and sets `reviewed: true` ([Seed pipeline](recipes.md#seed-pipeline)).
- Household-only ingredients created for AI recipes get no values. The AI never writes, guesses,
  or edits nutrient values, and users can't type them in.

## Calculation

Python only, in `planning/services/`:

1. **Recipe per serving:** flatten the recipe version ([components](data.md#components)) to raw
   ingredient amounts per serving and sum amount x value. A component's share is its ingredients
   scaled by the amount used over its recorded yield.
2. **Meal:** recipe per serving x the view's servings (1 for Per person; the eater's share
   otherwise).
3. **Day:** sum of counted meals on that date. **Daily average:** plan total / plan days.
4. **Macro percent:** carbs x 4, protein x 4, fat x 9, each over the sum of the three.
5. **Display:** kcal rounded to the nearest 10, grams to the nearest 1 g, percent to whole
   numbers. Compute in full precision; round only for display.

Raw-ingredient values ignore cooking losses and absorbed oil or water, which is one reason the
page says "estimates".

## Empty and partial data

- **A recipe is counted only if every flattened ingredient has values** for its unit dimension.
  Otherwise it shows "No data yet" and adds nothing to any total; no partial sums.
- If any meal is left out, show the note "Counts N of M meals." and name up to two recipes
  without data.
- No dated plan: empty state offering Generate plan and calendar placement (as on Shopping).
- No meal in the plan has data: hide the cards and show "No nutrition data for this plan yet."
- An eater on no meals: "Not on any meals in this plan."
- Plan edits recalculate on the next page load; nothing is stored.

## Not included

Intake logging, calorie or macro targets, goals, biometric or BMR calculations, micronutrients,
fiber, sodium, diet scoring, planning to hit numbers, nutrition on saved plans or drafts, and
any AI-estimated or user-entered values. Callie can quote these numbers only through a read-only
`read_nutrition` tool that returns what this page computes; it never estimates its own.

## Acceptance examples

- **Single ingredient:** cooked white rice (FDC values per 100 g: 130 kcal, 28.2 g carbs, 2.7 g
  protein, 0.3 g fat), 150 g per serving: 195 kcal shown as "200 kcal", 42 g carbs, 4 g protein,
  0 g fat.
- **Eater scaling:** that rice in a meal for Jaden (1.0) and Anwaar (0.5). Jaden's tab counts
  200 kcal, Anwaar's 100 kcal; Per person counts 200 kcal.
- **Component counted once per serving:** a bowl using 150 g of a rice component that yields
  1,000 g from 330 g raw rice counts 49.5 g raw rice per serving, not the full batch.
- **Missing data:** a plan with 10 meals where one snack uses a household-only ingredient shows
  that snack as "No data yet", the note "Counts 9 of 10 meals.", and totals from the other nine.
- **Units:** switching to US display units changes no numbers on the page (all grams and kcal).
- **Seed check:** a nutrient value without an FDC ID, or a per-mL or per-count value without a
  portion weight, fails `load_seed --check`.
