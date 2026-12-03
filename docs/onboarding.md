# Household onboarding

Onboarding sets reusable household defaults. Requests can override soft preferences, never firm
exclusions ([principles](decisions.md#principles)).

## Flow

From the landing page, start setup (or log in with an existing account). Complete setup, review
answers, create the account, then open the planner.

- Focused steps with a progress indicator, Back, Continue, and clearly labeled optional steps.
- Setup needs no account. Each completed step saves to the server session, so returning in the
  same browser resumes at the first unfinished step. The last step creates the account and stores
  every answer on the household.
- Finishing onboarding never starts paid generation automatically.
- For one person, create the first eater profile and continue; adding people is optional. The
  first profile is the account holder ("You", `is_owner`).
- Household defaults reduce repeated entry; each profile can override its food requirements and
  has its own portion size.

## Steps

| Step | Information | Validation and behavior |
| --- | --- | --- |
| Household | Name, timezone, metric or US display units | Valid timezone. Units are display-only ([units](data.md#quantities-and-units)). |
| People | Display name, portion size | At least one eater; positive portion sizes ([Portions](data.md#portions)); recommended cap 8 profiles. |
| Planning goals | Save time, cook fewer times, reduce waste, budget preference, variety | Optional soft preferences, used as AI context ([AI](ai.md#generation-pipeline)). Budget preference implies no price estimate. |
| Meals and snacks | Breakfast/lunch/dinner to plan, 0-3 snack occasions | At least one occasion; snack count is an integer with identical UI and server bounds. |
| Dietary patterns | Structured choices plus custom entries | Mark each as firm requirement or preference. Conflicts need resolution. |
| Allergens and exclusions | Per person and household | Confirm entries, including custom text. "Unanswered" differs from an explicit "none known". |
| Dislikes | Foods/ingredients to avoid when practical | Optional editable chips plus custom entry. Never weaken firm exclusions. |
| Cuisines | Preferred cuisines, optional free-text description | Optional; merge preset and custom values without duplicate tags. |
| Cooking | Equipment (have or don't have), cook days, Effort (Low: simple recipes, short cook days; Medium; High: bigger recipes and longer cook days) | Missing equipment excludes recipes ([Recipes](recipes.md#records)); Effort shapes recipe choice and how much each cook day holds ([Prep](prep.md#walkthrough)). |
| Repetition and portions | Repeat tolerance, intentional leftovers | Show how portion sizes add up to servings. |
| Review | Grouped summary with Edit links | Going back keeps answers; unresolved constraints are highlighted before completion. |
| Account | Name, email, password | Last step, after Review. Creates the user and household and saves every answer ([Accounts](accounts.md#account-flows)). Links to Login for people who already have an account. |

Visible, editable defaults: one eater, portion size 1, breakfast/lunch/dinner, zero snacks,
system-derived timezone, and metric units. Never infer allergens, equipment, or cooking
availability from defaults. Setup does not ask for birth date, sex, height,
or weight.

## Resolving requirements

- Household and person-level firm exclusions combine; a person-level preference cannot remove
  a household exclusion. Show the resulting restrictions before saving.
- Conflicting preferences: propose compatible variants or explain the conflict. Never silently
  drop a participant or ignore a requirement to finish generation.
- Map known ingredients to canonical identities. Ambiguous custom exclusions stay visible as
  constraints until resolved; an unchecked model-written label is not evidence of compatibility.
- Who eats a meal is set per meal (default: everyone), separate from portion size
  ([Portions](data.md#portions)).
- Budget preference is separate from live prices; portion preference is separate from
  nutrition calculations.

## Saving and later changes

- Before the account exists, progress lives in the server session. Creating the account stores
  progress and completion on the household.
- Validate on the server at each save and at completion. Invalid input returns a field-level
  error and keeps the other answers.
- After setup, Settings offers the same fields. Preference changes apply to future generation.
- **Diet changes later:** already-planned meals that now break an allergy or exclusion show a
  warning badge. Nothing changes automatically; the user edits the meal or asks AI
  ([Editing](library.md#editing)).
