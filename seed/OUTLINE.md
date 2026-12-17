# Starter collection outline

The contract for the #25 and #26 builder: 48 starter recipes by slug, with the storage rule,
equipment, components, and ingredient slugs each one uses. Every slug below exists in
`ingredients.yaml`, `equipment.yaml`, or `storage_rules.yaml`. Amounts, steps, and summaries are
the recipe builder's job. Keep the recipes simple meal-prep staples. Format:
[docs/recipes.md](../docs/recipes.md#seed-format).

If a recipe needs an ingredient that isn't listed, add it to `ingredients.yaml` in that PR with
FDC values from `scripts/fdc_nutrients.py` (or blank nutrients), and get it reviewed there.

## Components (12)

| Slug | Title | Cuisine | Storage rule | Equipment | Ingredients |
| --- | --- | --- | --- | --- | --- |
| `steamed-white-rice` | Steamed white rice | | `cooked-leftovers` | saucepan-with-lid, stovetop | white-rice-long-grain-raw, water |
| `rice-cooker-brown-rice` | Rice cooker brown rice | | `cooked-rice` | **rice-cooker** | brown-rice-long-grain-raw, water, salt |
| `cooked-quinoa` | Fluffy quinoa | | `cooked-quinoa` | saucepan-with-lid, stovetop | quinoa-raw, water, salt |
| `cooked-penne` | Cooked penne | italian | `cooked-pasta` | large-pot, stovetop | penne-pasta-dry, water, salt |
| `roasted-chicken-thighs` | Roasted chicken thighs | | `cooked-poultry` | oven, sheet-pan | chicken-thigh-boneless-raw, olive-oil, garlic-powder, paprika, dried-oregano, salt, black-pepper |
| `pressure-cooker-shredded-chicken` | Pressure cooker shredded chicken | mexican | `cooked-poultry` | **electric-pressure-cooker** | chicken-breast-boneless-raw, water, chili-powder, ground-cumin, garlic-powder, salt |
| `seasoned-ground-turkey` | Taco-seasoned ground turkey | mexican | `cooked-poultry` | skillet, stovetop | ground-turkey-raw, olive-oil, yellow-onion, garlic, chili-powder, ground-cumin, paprika, salt |
| `slow-cooker-black-beans` | Slow cooker black beans | mexican | `leftovers-without-meat` | **slow-cooker** | black-beans-dry, water, yellow-onion, garlic, ground-cumin, salt |
| `sheet-pan-roasted-vegetables` | Sheet pan roasted vegetables | | `leftovers-without-meat` | oven, sheet-pan | broccoli, bell-pepper, zucchini, red-onion, olive-oil, salt, black-pepper |
| `marinara-sauce` | Simple marinara sauce | italian | `leftovers-without-meat` | saucepan-with-lid, stovetop | crushed-tomatoes-canned, olive-oil, yellow-onion, garlic, dried-oregano, basil, salt |
| `baked-tofu` | Crispy baked tofu | | `leftovers-without-meat` | oven, sheet-pan | tofu-firm, cornstarch, canola-oil, garlic-powder, salt |
| `lemon-herb-vinaigrette` | Lemon herb vinaigrette | mediterranean | `homemade-vinaigrette` | none | olive-oil, red-wine-vinegar, lemon, yellow-mustard, garlic, dried-oregano, salt, black-pepper |

## Snacks (12)

| Slug | Title | Cuisine | Storage rule | Equipment | Ingredients |
| --- | --- | --- | --- | --- | --- |
| `hard-cooked-eggs` | Hard-cooked eggs | | `hard-cooked-eggs` | saucepan-with-lid, stovetop | egg-large, water |
| `deviled-eggs` | Deviled eggs | american | `deli-salads` | saucepan-with-lid, stovetop | egg-large, water, mayonnaise, yellow-mustard, paprika, salt |
| `air-fryer-chickpeas` | Air fryer crispy chickpeas | | `leftovers-without-meat` | **air-fryer** | chickpeas-canned, olive-oil, paprika, garlic-powder, salt |
| `salted-edamame` | Salted edamame | japanese | `leftovers-without-meat` | saucepan-with-lid, stovetop | edamame-shelled-frozen, water, salt |
| `guacamole-with-carrots` | Guacamole with carrot sticks | mexican | `guacamole` | none | avocado, lime, red-onion, cilantro, salt, carrot |
| `pico-de-gallo-with-chips` | Pico de gallo with chips | mexican | `fresh-salsa` | none | tomato, red-onion, cilantro, lime, salt, tortilla-chips |
| `cinnamon-applesauce` | Cinnamon applesauce | american | `homemade-applesauce` | saucepan-with-lid, stovetop | apple, water, ground-cinnamon |
| `spiced-roasted-almonds` | Spiced roasted almonds | | `roasted-nuts` | oven, sheet-pan | almonds, olive-oil, paprika, salt |
| `yogurt-berry-parfait` | Yogurt berry parfait | | `yogurt-with-berries` | none | greek-yogurt-plain-nonfat, blueberries, honey |
| `tuna-salad-cucumber-bites` | Tuna salad cucumber bites | american | `deli-salads` | none | tuna-canned-in-water, mayonnaise, celery, lemon, black-pepper, cucumber |
| `turkey-cheddar-roll-ups` | Turkey and cheddar roll-ups | american | `deli-meat-roll-ups` | none | deli-turkey-sliced, cheddar-cheese, spinach |
| `cheese-crackers-grapes` | Cheese, crackers, and grapes | american | `cheese-crackers-grapes` | none | cheddar-cheese, whole-wheat-crackers, grapes |

## Dishes (24)

| Slug | Title | Cuisine | Storage rule | Equipment | Components | Ingredients |
| --- | --- | --- | --- | --- | --- | --- |
| `rice-bowl-with-egg` | Rice bowl with hard-cooked egg | | `leftovers-with-hard-cooked-egg` | saucepan-with-lid, stovetop | steamed-white-rice | egg-large, water, soy-sauce |
| `chicken-burrito-bowl` | Chicken burrito bowl | mexican | `leftovers-with-meat` | skillet, stovetop | rice-cooker-brown-rice, slow-cooker-black-beans, pressure-cooker-shredded-chicken | tomato, red-onion, cilantro, lime, frozen-corn, salt |
| `turkey-taco-stuffed-peppers` | Turkey taco stuffed peppers | mexican | `leftovers-with-meat` | oven, baking-dish | seasoned-ground-turkey, steamed-white-rice | bell-pepper, diced-tomatoes-canned, cheddar-cheese |
| `turkey-black-bean-chili` | Turkey black bean chili | american | `soups-and-stews` | large-pot, stovetop | slow-cooker-black-beans | ground-turkey-raw, yellow-onion, bell-pepper, garlic, diced-tomatoes-canned, chili-powder, ground-cumin, olive-oil, salt, water |
| `mediterranean-chicken-quinoa-bowl` | Mediterranean chicken quinoa bowl | mediterranean | `leftovers-with-meat` | none | cooked-quinoa, roasted-chicken-thighs, sheet-pan-roasted-vegetables, lemon-herb-vinaigrette | feta-cheese, cucumber |
| `pesto-chicken-penne` | Pesto chicken penne | italian | `leftovers-with-meat` | **food-processor** | cooked-penne, roasted-chicken-thighs | basil, pine-nuts, parmesan-grated, olive-oil, garlic, lemon, salt, spinach |
| `baked-ziti` | Baked ziti with spinach | italian | `leftovers-without-meat` | oven, baking-dish | cooked-penne, marinara-sauce | mozzarella-part-skim, parmesan-grated, spinach |
| `chana-masala` | Chana masala with rice | indian | `soups-and-stews` | saucepan-with-lid, stovetop | steamed-white-rice | chickpeas-canned, yellow-onion, garlic, ginger-root, diced-tomatoes-canned, garam-masala, ground-cumin, ground-turmeric, canola-oil, salt, cilantro, water |
| `chicken-coconut-curry` | Chicken coconut curry | indian | `leftovers-with-meat` | large-pot, stovetop | steamed-white-rice | chicken-thigh-boneless-raw, coconut-milk-canned, curry-powder, yellow-onion, garlic, ginger-root, diced-tomatoes-canned, canola-oil, salt, spinach |
| `peanut-tofu-noodle-bowl` | Peanut tofu noodle bowl | thai | `leftovers-without-meat` | large-pot, stovetop | baked-tofu | rice-noodles-dry, peanut-butter, soy-sauce, lime, maple-syrup, garlic, carrot, scallions, cucumber, water |
| `chicken-fried-rice` | Chicken fried rice | chinese | `leftovers-with-meat` | skillet, stovetop | steamed-white-rice, roasted-chicken-thighs | egg-large, frozen-peas-and-carrots, scallions, soy-sauce, sesame-oil, canola-oil, garlic |
| `beef-and-broccoli` | Beef and broccoli | chinese | `leftovers-with-meat` | skillet, stovetop | steamed-white-rice | beef-sirloin-raw, broccoli, soy-sauce, brown-sugar, cornstarch, garlic, ginger-root, canola-oil, water |
| `teriyaki-salmon-bowl` | Teriyaki salmon bowl | japanese | `leftovers-with-meat` | oven, sheet-pan, saucepan-with-lid, stovetop | rice-cooker-brown-rice | salmon-fillet-raw, soy-sauce, honey, garlic, ginger-root, edamame-shelled-frozen, scallions, water |
| `korean-beef-rice-bowl` | Korean-style beef rice bowl | korean | `leftovers-with-meat` | skillet, stovetop | steamed-white-rice | ground-beef-85-lean-raw, soy-sauce, brown-sugar, sesame-oil, garlic, ginger-root, scallions, sesame-seeds, carrot |
| `sheet-pan-shrimp-fajitas` | Sheet pan shrimp fajitas | mexican | `leftovers-with-meat` | oven, sheet-pan | none | shrimp-raw, bell-pepper, red-onion, olive-oil, chili-powder, ground-cumin, lime, salt, corn-tortilla |
| `lemon-garlic-cod-quinoa` | Lemon garlic cod with quinoa | mediterranean | `leftovers-with-meat` | oven, baking-dish | cooked-quinoa, sheet-pan-roasted-vegetables | cod-fillet-raw, lemon, garlic, olive-oil, dried-oregano, salt, black-pepper |
| `tuna-pasta-salad` | Tuna pasta salad | american | `deli-salads` | none | cooked-penne | tuna-canned-in-water, mayonnaise, celery, red-onion, frozen-peas-and-carrots, lemon, salt, black-pepper |
| `spinach-cheddar-egg-muffins` | Spinach cheddar egg muffins | american | `casseroles-with-eggs` | oven, muffin-tin | none | egg-large, milk-2-percent, spinach, bell-pepper, cheddar-cheese, canola-oil, salt, black-pepper |
| `banana-baked-oatmeal` | Banana blueberry baked oatmeal | american | `casseroles-with-eggs` | oven, baking-dish | none | rolled-oats, milk-2-percent, egg-large, banana, maple-syrup, baking-powder, ground-cinnamon, salt, blueberries |
| `red-lentil-soup` | Red lentil soup | middle eastern | `soups-and-stews` | large-pot, stovetop, **blender** | none | red-lentils-dry, yellow-onion, carrot, garlic, ground-cumin, paprika, vegetable-broth, water, lemon, olive-oil, salt |
| `tofu-vegetable-stir-fry` | Tofu vegetable stir-fry | chinese | `leftovers-without-meat` | skillet, stovetop | baked-tofu, steamed-white-rice | broccoli, bell-pepper, carrot, soy-sauce, brown-sugar, garlic, ginger-root, cornstarch, canola-oil, water |
| `chickpea-shawarma-bowl` | Chickpea shawarma bowl | middle eastern | `leftovers-without-meat` | oven, sheet-pan | cooked-quinoa, sheet-pan-roasted-vegetables | chickpeas-canned, olive-oil, ground-cumin, paprika, ground-turmeric, garlic-powder, salt, tahini, lemon, garlic, water, cucumber, tomato |
| `turkey-breakfast-burritos` | Turkey breakfast burritos | mexican | `leftovers-with-meat` | skillet, stovetop | seasoned-ground-turkey, slow-cooker-black-beans | egg-large, flour-tortilla, cheddar-cheese, canola-oil, salt |
| `pork-carnitas-tacos` | Slow cooker pork carnitas tacos | mexican | `leftovers-with-meat` | **slow-cooker**, oven, sheet-pan | none | pork-shoulder-raw, orange-juice, lime, garlic, ground-cumin, dried-oregano, salt, yellow-onion, corn-tortilla, cilantro, red-onion |

Non-basic equipment is in **bold**.

## Coverage checks (#26)

**Components reused by dishes:** every component is used by at least one dish.
`steamed-white-rice` (8 dishes), `cooked-quinoa` (3), `cooked-penne` (3),
`roasted-chicken-thighs` (3), `sheet-pan-roasted-vegetables` (3), `rice-cooker-brown-rice` (2),
`seasoned-ground-turkey` (2), `slow-cooker-black-beans` (3), `baked-tofu` (2),
`pressure-cooker-shredded-chicken` (1), `marinara-sauce` (1), `lemon-herb-vinaigrette` (1).

**Allergens after flattening (dishes only).** Each count is dishes free of it, out of 24; the
target is at least 8.

| Allergen | Dishes that contain it | Free |
| --- | --- | --- |
| milk | turkey-taco-stuffed-peppers, mediterranean-chicken-quinoa-bowl, pesto-chicken-penne, baked-ziti, spinach-cheddar-egg-muffins, banana-baked-oatmeal, turkey-breakfast-burritos | 17 |
| egg | rice-bowl-with-egg, chicken-fried-rice, tuna-pasta-salad, spinach-cheddar-egg-muffins, banana-baked-oatmeal, turkey-breakfast-burritos | 18 |
| peanut | peanut-tofu-noodle-bowl | 23 |
| tree-nut | pesto-chicken-penne | 23 |
| soy | rice-bowl-with-egg, peanut-tofu-noodle-bowl, chicken-fried-rice, beef-and-broccoli, teriyaki-salmon-bowl, korean-beef-rice-bowl, tofu-vegetable-stir-fry | 17 |
| wheat | rice-bowl-with-egg, pesto-chicken-penne, baked-ziti, peanut-tofu-noodle-bowl, chicken-fried-rice, beef-and-broccoli, teriyaki-salmon-bowl, korean-beef-rice-bowl, tuna-pasta-salad, tofu-vegetable-stir-fry, turkey-breakfast-burritos | 13 |
| fish | teriyaki-salmon-bowl, lemon-garlic-cod-quinoa, tuna-pasta-salad | 21 |
| crustacean-shellfish | sheet-pan-shrimp-fajitas | 23 |
| sesame | chicken-fried-rice, korean-beef-rice-bowl, chickpea-shawarma-bowl | 21 |

Wheat comes from soy sauce, penne, and flour tortillas. Coconut milk carries no `tree-nut` tag:
FDA's 2025 allergen guidance (Edition 5) dropped coconut from its tree nut list. Rolled oats carry
`gluten` (cross-contact with wheat is common unless labeled gluten-free).

**Storage (scenario 8).** No freezer days (7): hard-cooked-eggs, deviled-eggs,
tuna-salad-cucumber-bites, turkey-cheddar-roll-ups, lemon-herb-vinaigrette,
rice-bowl-with-egg, tuna-pasta-salad. Fridge life of 3 days or less: every recipe on
`cooked-leftovers`, `cooked-pasta`, `cooked-poultry`, `leftovers-with-meat`,
`leftovers-without-meat`, `soups-and-stews`, `casseroles-with-eggs`, `deli-salads`,
`guacamole`, `deli-meat-roll-ups`, and `leftovers-with-hard-cooked-egg` (39 recipes).

**Non-basic equipment (7 recipes):** rice-cooker-brown-rice, pressure-cooker-shredded-chicken,
slow-cooker-black-beans, pork-carnitas-tacos, pesto-chicken-penne, air-fryer-chickpeas,
red-lentil-soup.

**Cuisines:** mexican (10 recipes), american (9), italian (4), mediterranean (3), indian (2),
chinese (3), japanese (2), korean (1), thai (1), middle eastern (2), plus plain staples.

**Dietary variants:** vegetarian dishes: rice-bowl-with-egg, baked-ziti, chana-masala, peanut-tofu-noodle-bowl,
spinach-cheddar-egg-muffins, banana-baked-oatmeal, red-lentil-soup, tofu-vegetable-stir-fry,
chickpea-shawarma-bowl. Vegan among those: chana-masala, peanut-tofu-noodle-bowl,
red-lentil-soup, tofu-vegetable-stir-fry, chickpea-shawarma-bowl. Gluten-free: the 13
wheat-free dishes above except banana-baked-oatmeal (oats carry `gluten`), so 12. Pork: pork-carnitas-tacos. Beef: beef-and-broccoli,
korean-beef-rice-bowl.

## Expansion: 80 more recipes (Dec 2026)

Goal: more variety and more simple meals. Two writers split the list: **Batch A** (breakfast and
lunch, 40) and **Batch B** (dinners, sides, snacks, 40). Same format, validators, and review
bar as the starter 48. Rules for both:

- Simple: most dishes 30 minutes or less of active time, about 8 ingredients or fewer (salt,
  pepper, oil, water don't count). Plain home cooking, nothing fussy.
- Equipment: only slugs already in `equipment.yaml` (every slug needs its own catalog PNG).
  Prefer stovetop, oven, and the basic pans.
- `tags.category` starts with the meal: `breakfast`, `lunch`, or `dinner` for dishes, then the
  type (`sandwich`, `wrap`, `soup`, `pasta`, `sheet pan`, ...). Sides are components tagged
  `side`. The AI shortlist keeps places for `breakfast` recipes and leaves them out of
  requests with no breakfast, so tag breakfast dishes `breakfast` and nothing else for meals
  that also suit lunch.
- Reuse existing components where natural (`steamed-white-rice`, `cooked-penne`,
  `marinara-sauce`, `roasted-chicken-thighs`, `baked-tofu`, `hard-cooked-eggs` is a snack so
  it can't nest; use egg-large instead).
- Shared new ingredients already added: `butter`, `black-beans-canned`,
  `cannellini-beans-canned`, `brown-lentils-dry`, `chia-seeds`, `sweet-potato`,
  `romaine-lettuce`, `hummus`, `black-olives-canned`. Each batch adds its own other new
  ingredients (FDC values via `scripts/fdc_nutrients.py`, never typed) and storage rules
  (cited sources). Use the canonical slugs below when one is listed. If you need a new
  ingredient the other batch owns, pick a different one instead.
- About a third of the lunches and dinners are vegan (no `animal-product` after flattening).

### Batch A: breakfast (20)

Category `breakfast`. Slugs: `peanut-butter-banana-overnight-oats` (vegan),
`scrambled-eggs-on-toast`, `avocado-egg-toast`, `yogurt-granola-bowl`, `sheet-pan-pancakes`,
`tofu-veggie-scramble` (vegan), `breakfast-quesadillas`, `apple-cinnamon-oatmeal` (vegan,
stovetop), `berry-chia-pudding` (vegan), `ham-and-cheese-egg-bake`, `french-toast-bake`,
`peanut-butter-banana-toast` (vegan), `sausage-egg-muffin-sandwiches`,
`sweet-potato-black-bean-hash` (vegan), `berry-banana-smoothie` (vegan, blender),
`cottage-cheese-berry-bowl`, `huevos-rancheros`, `spinach-feta-omelet`, `blueberry-muffins`
(muffin-tin), `savory-rice-porridge` (chinese congee, rice-cooker).

### Batch A: lunch (20)

Category `lunch`. Slugs: `turkey-avocado-wraps`, `hummus-veggie-wraps` (vegan),
`chicken-caesar-wraps` (uses `roasted-chicken-thighs`), `grilled-cheese-tomato-soup`,
`caprese-pasta-salad` (uses `cooked-penne`), `black-bean-quesadillas`,
`greek-chickpea-salad` (vegan, uses `lemon-herb-vinaigrette`), `cold-sesame-noodles` (vegan),
`egg-salad-sandwiches`, `smashed-chickpea-sandwiches` (vegan, tahini not mayo), `tuna-melts`,
`minestrone-soup` (vegan), `loaded-sweet-potatoes` (vegan), `tofu-banh-mi-bowls` (vegan,
vietnamese, uses `baked-tofu` and `steamed-white-rice`), `chicken-noodle-soup`,
`pita-pizzas` (uses `marinara-sauce`), `turkey-cobb-salad`, `lentil-salad` (vegan),
`bean-and-cheese-burritos` (freezer friendly, uses `slow-cooker-black-beans`),
`veggie-sushi-bowls` (vegan, japanese, uses `steamed-white-rice`).

Batch A new ingredient slugs: `whole-wheat-bread`, `soy-milk-unsweetened`, `granola`,
`strawberries`, `all-purpose-flour`, `ham-sliced`, `english-muffin`, `pork-breakfast-sausage`,
`cottage-cheese`, `balsamic-vinegar`, `rice-vinegar`, `sriracha`, `egg-noodles-dry`,
`pita-bread`, `nori-sheets`. Batch A storage rule slugs: `leafy-green-salad`, `sandwiches`,
`baked-goods`, `overnight-oats` (also chia pudding), `smoothies`.

### Batch B: dinner (28)

Category `dinner`. Slugs: `spaghetti-meat-sauce` (uses `marinara-sauce`),
`garlic-parmesan-spaghetti`, `sausage-potato-sheet-pan`, `one-pot-mac-and-cheese`,
`turkey-meatballs-marinara` (uses `marinara-sauce`, `cooked-penne`), `mini-meatloaves`
(muffin-tin), `honey-garlic-chicken` (uses `steamed-white-rice`, `steamed-broccoli`),
`black-bean-tacos` (vegan, cabbage and lime slaw),
`thai-red-curry-vegetables` (vegan, tofu, uses `steamed-white-rice`), `lentil-bolognese`
(vegan), `vegetable-fried-rice` (vegan, tofu, uses `steamed-white-rice`),
`sweet-potato-chickpea-sheet-pan` (vegan), `garlic-mushroom-spaghetti` (vegan),
`three-bean-chili` (vegan), `tofu-lettuce-wraps` (vegan), `greek-chicken-sheet-pan`,
`lemon-salmon-potatoes` (uses `roasted-potatoes`), `spicy-shrimp-corn-skillet` (uses
`cilantro-lime-rice`), `pork-chops-green-beans` (uses `garlic-green-beans`),
`ground-beef-tacos`, `chicken-tortilla-soup`, `butter-chicken` (indian, uses
`steamed-white-rice`), `chicken-egg-rice-bowls` (japanese oyakodon), `sheet-pan-gnocchi`,
`baked-potato-bar`, `vegetable-lo-mein` (vegan), `shakshuka`, `chicken-rice-casserole`.

### Batch B: sides (8 components)

Category `side`. Slugs: `garlic-green-beans`, `roasted-potatoes`, `cilantro-lime-rice`,
`steamed-broccoli`, `creamy-coleslaw`, `mashed-sweet-potatoes` (vegan, olive oil),
`roasted-carrots`, `cucumber-tomato-salad`. Most vegan. Give each a `serving_amount`.

### Batch B: snacks (4)

`apple-slices-peanut-butter`, `hummus-and-veggies`, `trail-mix` (almonds, raisins),
`oat-energy-bites` (oats, peanut butter, honey, chia).

Batch B new ingredient slugs: `spaghetti-dry`, `smoked-sausage`, `russet-potato`,
`elbow-macaroni-dry`, `breadcrumbs-dry`, `ketchup`, `green-cabbage`, `red-curry-paste`,
`cremini-mushrooms`, `kidney-beans-canned`, `hoisin-sauce`, `cayenne-pepper`,
`pork-loin-chop-raw`, `green-beans`, `chicken-broth`, `gnocchi-shelf-stable`, `raisins`.
Batch B storage rule slugs: whatever new ones it needs (not the Batch A slugs above); prefer
the existing `leftovers-with-meat`, `leftovers-without-meat`, `soups-and-stews`, `deli-salads`.
