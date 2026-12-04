# Product

Callie AI is an AI meal-prep planner for individuals and households. It turns preferences and a
chosen 1-7 day window into a cooking plan, meal schedule, shopping checklist, and guided prep
session. Batch cooking with reusable components is the center of the product.

The plan answers: what am I eating, what do I cook and when, what can I prepare together, how
much do I make, and what do I need to buy?

## Core loop

1. Complete [household onboarding](onboarding.md) and create an account at the end, or sign in.
2. Generate a 1-7-day plan for chosen eaters, meal/snack coverage, and cook days, with an
   optional free-text request.
3. Preview shared recipes/components, servings, prep steps, and groceries. Edit by hand or ask
   Callie.
4. Save it to the [library](library.md), then place it on calendar dates now or later.
5. Optionally add saved plans or recipes to the weekly [rotation](schedules.md).
6. Shop from the plan's [list](shopping.md), cook shared batches, and portion meals
   ([Prep](prep.md)). Progress saves and resumes.

## MVP scope

- Django accounts with private household data. One owner account manages eater profiles; a
  profile needs no email or login. See [Accounts](accounts.md).
- Onboarding for allergens/exclusions, dietary patterns, dislikes, cuisines, planning goals,
  cooking time and equipment, repeat tolerance, portion sizes, and meals/snacks. All editable later.
- Plans of 1-7 days with breakfast, lunch, dinner, and 0-3 configurable snack occasions per day.
- Versioned recipe library with 48 reviewed starter recipes and AI recipe generation when needed
  ([Recipes](recipes.md)).
- Reusable prep components in the model from day one: rice, roasted vegetables, sauces, cooked
  proteins, and complete dishes can each supply several meals ([Data](data.md#components)).
- Cooking batches sized from each meal's eaters and servings; a step-by-step prep walkthrough
  with saved progress and food-safety warnings.
- Manual edits plus Callie, an agent that makes changes across plans, the calendar, shopping,
  the rotation, and household settings when asked, with Undo and change history ([AI](ai.md)).
- An MCP server, so a user's own ChatGPT or Claude agent can use the same tools
  ([AI](ai.md#mcp-server)).
- One editable, categorized shopping checklist per dated plan ([Shopping](shopping.md)).
- A library of favorite recipes and saved plans. Each dated use has its own batches, shopping
  list, and prep progress.
- One weekly rotation per household: a looping list of saved plans, recipes, or "New plan from
  Callie" rows.
- Estimated calories and macros per plan, eater, and recipe, computed from sourced ingredient
  data ([Nutrition](nutrition.md)).
- Metric or US display units; light and dark themes.
- Configurable AI provider through PydanticAI ([AI](ai.md)).
- Green accents, neutral surfaces, rounded selection cards, and pill controls ([Design](design.md)).

There is no pantry ([Decisions](decisions.md#changes-from-the-proposal)).

## Capacity

Recommended starting cap: 1-8 eater profiles per owner. This is a recommendation to validate
with representative plans, not a measured limit.

At that cap, 7 days x (3 meals + 3 snacks) = 42 meals per plan. Each meal lists its eaters and
Python scales amounts from portion sizes, so a bigger household doesn't mean more AI-written
recipes.

AI cost is driven by unique recipes/components, dietary variants, context size, and repair
attempts. A large household eating the same food can be cheaper to plan than two people with
incompatible requirements. Limits are in [AI](ai.md#limits).

## Deferred

- Grocery checkout and delivery, recipe scraping/import, separate member logins
  and invitations, shared ownership, and social login.
- Intake logging, photo-based meal estimates, biometric calorie calculations, nutrition targets,
  weight coaching, live grocery prices, and medical diet planning. Nutrition stays an estimate
  ([Nutrition](nutrition.md#not-included)).
- Outbound notifications for rotation results.

## First release is done when

A user can create and save a valid 7-day batch-cooking plan, have Callie edit it and undo the
edit, get correct shopping quantities, follow component-aware prep steps, set up the weekly rotation,
and revisit saved plans and rotation results after an app restart or redeploy. Full checks:
[Acceptance](acceptance.md).
