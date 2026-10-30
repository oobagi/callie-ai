# Household onboarding

Onboarding sets reusable household defaults. A single generation request can override soft
preferences; firm exclusions always apply.

## Flow

Join or sign in, complete setup, review answers, then open the planner.

- Focused steps with a progress indicator, Back, Continue, and clearly labeled optional steps.
- Each completed step saves to the account; returning resumes at the first unfinished step.
- Finishing onboarding never starts paid generation automatically.
- For one person, create the first eater profile and continue; adding people is optional.
- Household defaults reduce repeated entry; each profile can override its food requirements and
  portion needs.

## Steps

| Step | Information | Validation and behavior |
| --- | --- | --- |
| Household | Name, timezone, metric/imperial display units | Valid timezone. Units are display-only ([Settings](accounts.md#settings)). |
| People | Display name, active participants, default portion factor | At least one active eater; positive portion factors; recommended cap 8 profiles. |
| Planning goals | Save time, cook fewer times, reduce waste, budget preference, variety | Optional soft preferences. Budget preference implies no price estimate. |
| Meals and snacks | Breakfast/lunch/dinner participation, 0-3 snack occasions | At least one occasion per request; snack count is an integer with identical UI and server bounds. |
| Dietary patterns | Structured choices plus custom entries | Mark each as firm requirement or preference. Conflicts need resolution. |
| Allergens and exclusions | Per person and household | Confirm entries, including custom text. "Unanswered" differs from an explicit "none known". |
| Dislikes | Foods/ingredients to avoid when practical | Optional editable chips plus custom entry. Never weaken firm exclusions. |
| Cuisines | Preferred cuisines, optional free-text description | Optional; merge preset and custom values without duplicate tags. |
| Cooking | Equipment, available prep days/time, complexity | Selectable capabilities; generation respects equipment and active-time limits. |
| Repetition and portions | Repeat tolerance, intentional leftovers, default servings | Positive quantities; show how profiles combine into shared servings. |
| Pantry | Common staples or a short description | Optional and skippable; confirm interpreted items; amounts optional ([Pantry](pantry-shopping.md)). |
| Review | Grouped summary with Edit links | Going back keeps answers; unresolved constraints are highlighted before completion. |

Visible, editable defaults: one eater, portion factor 1, breakfast/lunch/dinner, zero snacks,
system-derived timezone, and the selected unit system. Never infer allergens, equipment, pantry
amounts, or cooking availability from defaults. Setup does not ask for birth date, sex, height,
or weight.

## Resolving requirements

- Household and person-level firm exclusions combine; a person-level preference cannot remove
  a household exclusion. Show the resulting restrictions before saving.
- Conflicting preferences: propose compatible variants or explain the conflict. Never silently
  drop a participant or ignore a requirement to finish generation.
- Map known ingredients to canonical identities. Ambiguous custom exclusions stay visible as
  constraints until resolved; an unchecked model-written label is not evidence of compatibility.
- Meal participation is separate from serving size: a profile may join dinner and skip lunch.
- Budget preference is separate from live prices; portion preference is separate from
  nutrition calculations.

## Saving and later changes

- Store an onboarding draft/version and completion state on the household.
- Validate on the server at each save and at completion. Invalid input returns a field-level
  error and keeps the other answers.
- A second browser session must not silently overwrite newer answers.
- After setup, Settings offers the same fields. Preference changes apply to future generation.
- Changing an exclusion shows affected scheduled meals with a review action. It never rewrites
  saved recipe versions, accepted plans, or completed cooking. A newly incompatible scheduled
  meal is flagged before use.
