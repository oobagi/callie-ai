# Recipes and seed data

The library is a hybrid: reviewed starter recipes/components plus structured AI drafts saved
after validation and user acceptance. AI-generated does not mean tested or reviewed, and a
recipe description is not evidence the dish was cooked or tasted.

## Records

**Recipe** fields: kind (complete dish, reusable component, snack), version, yield and output
unit, ingredient quantities, component requirements, equipment, ordered/dependent steps,
category/cuisine tags, dietary/allergen tags, source/provenance, generated/reviewed status.

**Ingredient catalog** owns canonical names, aliases, units, categories, and reviewed exclusion tags.

**Dietary compatibility:**

- Check exclusions against flattened ingredient/component identities, not model-written labels.
- Resolve unknown or ambiguous ingredients before claiming compatibility.
- An empty tag list is not an "allergen-free" guarantee.

**Provenance:** don't copy arbitrary web recipes. A reference-derived record keeps its
URL/source, reuse permission where applicable, transformation notes, and reviewer status. Seed
records are shared reference data, separate from household-private adapted recipes and preferences.

## Versions and edits

- Saved plans reference accepted recipe versions. Changing a component (e.g. a sauce) creates a
  new version and shows which preparations are affected.
- A household substitution never modifies a shared seed recipe for all users; it creates a
  private version.
- Favorites and plan reuse point to stable versions.

## Starter collection

Target after schema design: about 24 complete dishes, 12 reusable components, and 12 simple
snacks. Not a prerequisite for building. Cover varied cuisines, shared staples, different prep
methods, and clearly described dietary variants. Ingredients come from canonical recipe requirements.

## Seed-content task

Run only after the import format and its validation are final. Stage and review data before import.

- **Inputs:** finalized schema, ingredient vocabulary, unit rules, component-DAG constraints,
  storage guidance catalog, sample accepted fixtures, scope targets, provenance policy.
- **Outputs:** staged records in the import format, canonical ingredient mapping, source and
  generation provenance, per-record validation results, unresolved questions. No direct
  production writes and no claim of culinary testing.
- **Checks:** unique stable IDs, valid foreign keys, numeric units, recipe yields, nonnegative
  amounts, no component cycles, complete step dependencies, consistent ingredient/allergen tags,
  no fabricated nutrition/price data, no unsupported storage durations. Re-import creates no
  duplicates. Human review is a separate step.

Storage and reheating guidance: [Prep](prep.md#storage-guidance).
