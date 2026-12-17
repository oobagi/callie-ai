"""Write ingredient nutrient blocks in seed/ingredients.yaml from USDA FoodData Central CSVs.

Nutrient values are never typed by hand. This script reads the FDC bulk CSV download, looks up
each mapped ingredient's FDC food, and rewrites its `nutrients` and `provenance` blocks. Every
other ingredient field is kept as written. Format: docs/recipes.md#seed-format.

Download and unzip the SR Legacy CSVs (and Foundation Foods, if a mapping uses it) from
https://fdc.nal.usda.gov/download-datasets somewhere outside the repo, then run:

    python scripts/fdc_nutrients.py --fdc-dir ~/fdc/FoodData_Central_sr_legacy_food_csv_2018-04

`--check` exits 1 instead of writing when the file is out of date.
"""

import argparse
import csv
import json
import sys
from decimal import ROUND_HALF_UP, Decimal
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parent.parent
SEED = ROOT / "seed" / "ingredients.yaml"

# slug -> (FDC ID, FDC portion modifier). Mass ingredients use no portion. Count ingredients
# name the FDC portion that is one count. Volume ingredients name an FDC portion whose volume
# is a US customary unit (VOLUME_ML). The ID is chosen by matching the FDC description.
FDC_FOODS = {
    # Grains, pasta, breads
    "white-rice-long-grain-raw": (169756, None),
    "brown-rice-long-grain-raw": (169703, None),
    "quinoa-raw": (168874, None),
    "penne-pasta-dry": (169736, None),
    "rice-noodles-dry": (169742, None),
    "rolled-oats": (173904, None),
    "flour-tortilla": (175037, 'tortilla (approx 10" dia)'),
    "corn-tortilla": (175036, "tortilla"),
    "tortilla-chips": (173143, None),
    "whole-wheat-crackers": (172749, None),
    # Meat, poultry, seafood, and other proteins
    "chicken-thigh-boneless-raw": (173627, None),
    "chicken-breast-boneless-raw": (171077, None),
    "ground-turkey-raw": (171505, None),
    "ground-beef-85-lean-raw": (171796, None),
    "beef-sirloin-raw": (174055, None),
    "pork-shoulder-raw": (167845, None),
    "salmon-fillet-raw": (175167, None),
    "cod-fillet-raw": (171955, None),
    "shrimp-raw": (175179, None),
    "tuna-canned-in-water": (173709, None),
    "deli-turkey-sliced": (174572, None),
    "tofu-firm": (172475, None),
    "black-beans-dry": (173734, None),
    "chickpeas-canned": (173800, None),
    "red-lentils-dry": (174284, None),
    "edamame-shelled-frozen": (168410, None),
    "egg-large": (171287, "large"),
    # Dairy
    "cheddar-cheese": (173414, None),
    "feta-cheese": (173420, None),
    "mozzarella-part-skim": (170847, None),
    "parmesan-grated": (171247, None),
    "greek-yogurt-plain-nonfat": (170894, None),
    "milk-2-percent": (171267, "cup"),
    # Produce
    "yellow-onion": (170000, 'medium (2-1/2" dia)'),
    "red-onion": (170000, 'medium (2-1/2" dia)'),
    "scallions": (170005, None),
    "carrot": (170393, None),
    "celery": (169988, None),
    "broccoli": (170379, None),
    "spinach": (168462, None),
    "tomato": (170457, None),
    "cucumber": (168409, None),
    "zucchini": (169291, None),
    "bell-pepper": (170108, 'medium (approx 2-3/4" long, 2-1/2 dia.)'),
    "cilantro": (169997, None),
    "basil": (172232, None),
    "ginger-root": (169231, None),
    "garlic": (169230, "clove"),
    "blueberries": (171711, None),
    "grapes": (174683, None),
    "apple": (171688, None),
    "banana": (173944, 'medium (7" to 7-7/8" long)'),
    "avocado": (171706, "fruit, without skin and seed"),
    "lime": (168155, 'fruit (2" dia)'),
    "lemon": (167746, 'fruit (2-1/8" dia)'),
    # Frozen
    "frozen-corn": (168398, None),
    "frozen-peas-and-carrots": (170425, None),
    # Canned and jarred
    "diced-tomatoes-canned": (170051, None),
    "crushed-tomatoes-canned": (170501, None),
    "coconut-milk-canned": (170173, "cup"),
    "vegetable-broth": (171583, "cup"),
    # Condiments, sweeteners, baking
    "soy-sauce": (174277, "tbsp"),
    "tahini": (170189, None),
    "peanut-butter": (174294, None),
    "mayonnaise": (171009, None),
    "yellow-mustard": (172234, None),
    "honey": (169640, None),
    "maple-syrup": (169661, "cup"),
    "brown-sugar": (168833, None),
    "cornstarch": (169698, None),
    "baking-powder": (172803, None),
    # Oils and vinegars
    "olive-oil": (171413, "cup"),
    "canola-oil": (172336, "cup"),
    "sesame-oil": (171016, "cup"),
    "red-wine-vinegar": (172240, "cup"),
    # Spices
    "salt": (173468, None),
    "black-pepper": (170931, None),
    "garlic-powder": (171325, None),
    "chili-powder": (171319, None),
    "ground-cumin": (170923, None),
    "paprika": (171329, None),
    "dried-oregano": (171328, None),
    "ground-cinnamon": (171320, None),
    "curry-powder": (170924, None),
    "ground-turmeric": (172231, None),
    # Nuts and seeds
    "pine-nuts": (170591, None),
    "almonds": (170567, None),
    "sesame-seeds": (170150, None),
    # Drinks
    "orange-juice": (169098, "cup"),
    "spaghetti-dry": (169736, None),
    "elbow-macaroni-dry": (169736, None),
    "breadcrumbs-dry": (174928, None),
    "smoked-sausage": (174584, None),
    "pork-loin-chop-raw": (168286, "chop"),
    "chicken-broth": (174536, "cup"),
    "heavy-cream": (170859, "tbsp"),
    "russet-potato": (170027, 'Potato medium (2-1/4" to 3-1/4" dia)'),
    "green-cabbage": (169975, None),
    "cremini-mushrooms": (168434, None),
    "green-beans": (169961, None),
    "kidney-beans-canned": (174285, None),
    "raisins": (168165, None),
    "ketchup": (168556, None),
    "hoisin-sauce": (172886, None),
    "cayenne-pepper": (170932, None),
    "butter": (173410, None),
    "black-beans-canned": (175238, None),
    "cannellini-beans-canned": (175204, None),
    "brown-lentils-dry": (172420, None),
    "chia-seeds": (170554, None),
    "sweet-potato": (168482, None),
    "romaine-lettuce": (169247, None),
    "hummus": (174289, None),
    "black-olives-canned": (169094, None),
    "whole-wheat-bread": (172688, "slice"),
    "soy-milk-unsweetened": (175215, "cup"),
    "granola": (171646, None),
    "strawberries": (167762, None),
    "all-purpose-flour": (168894, None),
    "ham-sliced": (173864, None),
    "english-muffin": (175063, "muffin"),
    "pork-breakfast-sausage": (172934, None),
    "cottage-cheese": (172182, None),
    "balsamic-vinegar": (172241, "tbsp"),
    "sriracha": (171186, "tsp"),
    "egg-noodles-dry": (169731, None),
    "pita-bread": (174915, 'pita, large (6-1/2" dia)'),
    "water": (175103, "liter"),
}

# US customary volumes in mL, rounded to 4 places. The rounded value is written to the file and
# used in the math so a reviewer can redo it from the file alone.
VOLUME_ML = {
    "liter": Decimal("1000"),
    "cup": Decimal("236.5882"),
    "tbsp": Decimal("14.7868"),
    "tablespoon": Decimal("14.7868"),
    "tsp": Decimal("4.9289"),
    "fl oz": Decimal("29.5735"),
}

# FDC nutrient IDs: Energy (kcal), Carbohydrate by difference, Protein, Total lipid (fat).
NUTRIENTS = {"kcal": "1008", "carbs_g": "1005", "protein_g": "1003", "fat_g": "1004"}
DATA_TYPES = {"sr_legacy_food": "sr_legacy", "foundation_food": "foundation"}
PER = {"mass": "100 g", "volume": "100 mL", "count": "1 count"}

HEADER = """\
# Shared ingredient catalog. Format and vocabulary: docs/recipes.md#seed-format
# Nutrient blocks are written by scripts/fdc_nutrients.py from the USDA FoodData Central bulk
# CSVs. Never edit them by hand; change the script's FDC_FOODS map and rerun it.
# Every record stays `reviewed: false` until a reviewer agent checks it.
"""


def load_fdc(dirs, wanted):
    """Read food, nutrient, and portion rows for the wanted FDC IDs from the CSV dirs."""
    foods, values, portions = {}, {}, {}
    nutrient_ids = set(NUTRIENTS.values())
    for d in dirs:
        d = Path(d)
        with open(d / "food.csv", newline="") as f:
            for row in csv.DictReader(f):
                if row["fdc_id"] in wanted:
                    foods[row["fdc_id"]] = row
        with open(d / "food_nutrient.csv", newline="") as f:
            for row in csv.DictReader(f):
                if row["fdc_id"] in wanted and row["nutrient_id"] in nutrient_ids:
                    values.setdefault(row["fdc_id"], {})[row["nutrient_id"]] = row["amount"]
        with open(d / "food_portion.csv", newline="") as f:
            for row in csv.DictReader(f):
                if row["fdc_id"] in wanted:
                    portions.setdefault(row["fdc_id"], []).append(row)
    return foods, values, portions


def text(value):
    """A Decimal as plain text without trailing zeros or exponent."""
    return format(value.normalize(), "f")


def number(value):
    """A Decimal as a plain int or float for YAML, without trailing zeros."""
    value = value.normalize()
    return int(value) if value == value.to_integral_value() else float(value)


def scaled(value, factor):
    return (value * factor).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)


def find_portion(rows, modifier, fdc_id):
    matches = [r for r in rows if r["modifier"] == modifier and r["amount"] in ("1", "1.0")]
    if len(matches) != 1:
        raise SystemExit(f"FDC {fdc_id}: expected one portion '1 {modifier}', found {len(matches)}")
    return matches[0]


def nutrient_block(ingredient, fdc, foods, values, portions):
    """Build one ingredient's nutrients dict, plus a comment showing the per-100 g source."""
    fdc_id, modifier = fdc
    key = str(fdc_id)
    if key not in foods:
        raise SystemExit(f"{ingredient['slug']}: FDC {fdc_id} not found in the CSVs")
    food = foods[key]
    per_100g = {}
    for name, nutrient_id in NUTRIENTS.items():
        if nutrient_id not in values.get(key, {}):
            raise SystemExit(f"{ingredient['slug']}: FDC {fdc_id} has no nutrient {nutrient_id}")
        per_100g[name] = Decimal(values[key][nutrient_id])

    dimension = ingredient["dimension"]
    block = {
        "fdc_id": fdc_id,
        "data_type": DATA_TYPES[food["data_type"]],
        "fdc_description": food["description"],
        "per": PER[dimension],
    }
    comment = None
    if dimension == "mass":
        if modifier:
            raise SystemExit(f"{ingredient['slug']}: mass ingredients take no portion")
        block.update({name: number(v) for name, v in per_100g.items()})
        return block, comment

    if not modifier:
        raise SystemExit(f"{ingredient['slug']}: {dimension} ingredients need an FDC portion")
    portion = find_portion(portions.get(key, []), modifier, fdc_id)
    grams = Decimal(portion["gram_weight"])
    block["portion"] = {"description": f"1 {modifier}", "grams": number(grams)}
    if dimension == "count":
        factor = grams / 100
        how = f"x {text(grams)} g / 100 g"
    else:
        if modifier not in VOLUME_ML:
            raise SystemExit(f"{ingredient['slug']}: portion '{modifier}' has no known volume")
        ml = VOLUME_ML[modifier]
        block["portion"]["ml"] = number(ml)
        factor = grams / ml
        how = f"x {text(grams)} g / {text(ml)} mL"
    block.update({name: number(scaled(v, factor)) for name, v in per_100g.items()})
    comment = (
        f"FDC per 100 g ({text(per_100g['kcal'])} kcal, {text(per_100g['carbs_g'])} g carbs, "
        f"{text(per_100g['protein_g'])} g protein, {text(per_100g['fat_g'])} g fat) {how}."
    )
    return block, comment


def scalar(value):
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, (int, float)):
        return str(value)
    return yaml.safe_dump(value, width=1000).removesuffix("\n...\n").rstrip("\n")


def flow_scalar(value):
    """A scalar safe inside a flow list or mapping, where commas and brackets are syntax."""
    if isinstance(value, str) and any(c in value for c in ',[]{}"'):
        return json.dumps(value)
    return scalar(value)


def flow(items):
    return "[" + ", ".join(flow_scalar(i) for i in items) + "]"


def render(ingredients, comments):
    """Write the catalog in the house style: block records, flow lists, a blank line apart."""
    out = [HEADER, "ingredients:"]
    order = ["slug", "name", "aliases", "category", "dimension", "exclusion_tags", "shoppable"]
    for ing in ingredients:
        lines = []
        for k in order:
            if k not in ing:
                continue
            v = ing[k]
            lines.append(f"{k}: {flow(v) if isinstance(v, list) else scalar(v)}")
        if "nutrients" in ing:
            n = ing["nutrients"]
            lines.append("nutrients:")
            for k in ("fdc_id", "data_type"):
                lines.append(f"  {k}: {scalar(n[k])}")
            lines.append(f"  fdc_description: {json.dumps(n['fdc_description'])}")
            lines.append(f"  per: {n['per']}")
            if "portion" in n:
                p = n["portion"]
                inner = ", ".join(f"{k}: {flow_scalar(v)}" for k, v in p.items())
                lines.append(f"  portion: {{{inner}}}")
            if comments.get(ing["slug"]):
                lines.append(f"  # {comments[ing['slug']]}")
            for k in NUTRIENTS:
                lines.append(f"  {k}: {scalar(n[k])}")
        lines.append("provenance:")
        for k, v in ing["provenance"].items():
            lines.append(f"  {k}: {scalar(v)}")
        lines.append(f"reviewed: {scalar(ing.get('reviewed', False))}")
        if len(out) > 2:
            out.append("")
        out.append("  - " + lines[0])
        out.extend("    " + line for line in lines[1:])
    return "\n".join(out) + "\n"


def build(seed_text, fdc_dirs):
    data = yaml.safe_load(seed_text)
    ingredients = data["ingredients"]
    wanted = {str(FDC_FOODS[i["slug"]][0]) for i in ingredients if i["slug"] in FDC_FOODS}
    foods, values, portions = load_fdc(fdc_dirs, wanted)
    comments = {}
    for ing in ingredients:
        fdc = FDC_FOODS.get(ing["slug"])
        if fdc is None:
            ing.pop("nutrients", None)
            continue
        ing["nutrients"], comments[ing["slug"]] = nutrient_block(ing, fdc, foods, values, portions)
        ing["provenance"] = {
            "source": "USDA FoodData Central",
            "url": f"https://fdc.nal.usda.gov/food-details/{fdc[0]}/nutrients",
        }
    unused = set(FDC_FOODS) - {i["slug"] for i in ingredients}
    if unused:
        raise SystemExit(f"FDC_FOODS has slugs not in the catalog: {sorted(unused)}")
    return render(ingredients, comments)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--fdc-dir", action="append", required=True, help="unzipped FDC CSV dir")
    parser.add_argument("--seed", type=Path, default=SEED)
    parser.add_argument("--check", action="store_true", help="fail if the file is out of date")
    args = parser.parse_args(argv)

    current = args.seed.read_text()
    updated = build(current, args.fdc_dir)
    if args.check:
        if updated != current:
            print(f"{args.seed} is out of date; rerun scripts/fdc_nutrients.py", file=sys.stderr)
            return 1
        print(f"{args.seed} matches FDC")
        return 0
    args.seed.write_text(updated)
    print(f"Wrote {args.seed}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
