# Product

Callie AI is an AI meal-prep planner for individuals and households. It turns preferences, available food,
and a chosen 1-7 day window into a cooking plan, meal schedule, shopping checklist, and guided
prep session. Batch cooking with reusable components is the center of the product.

The plan answers: what am I eating, what do I cook and when, what can I prepare together, what
portions do I save, and what do I need to buy?

## Core loop

1. Join or sign in and complete [household onboarding](onboarding.md). Pantry input is optional.
2. Generate a meal or a 1-7-day plan for selected participants, meal/snack coverage, and cooking
   days, with an optional free-text request.
3. Preview shared recipes/components, portions, prep instructions, and groceries.
4. Save it to the [library](library.md), then place it on calendar dates now or later.
5. Optionally set repeat rules or a plan rotation ([Schedules](schedules.md)).
6. Shop, cook shared batches, assemble and portion meals ([Prep](prep.md)). Progress saves and
   resumes; saved meals/plans can be reused.

## MVP scope

- Django accounts with private household data. One owner account manages eater profiles; a
  profile needs no email or login. See [Accounts](accounts.md).
- Onboarding for allergens/exclusions, dietary patterns, dislikes, cuisines, cooking time and
  equipment, budget preference, repeat tolerance, portion needs, and meals/snacks. All editable later.
- Plans of 1-7 days with breakfast, lunch, dinner, and 0-3 configurable snack occasions per day.
- Versioned recipe and ingredient library, with AI recipe generation when needed ([Recipes](recipes.md)).
- Reusable prep components in the model from day one: rice, roasted vegetables, sauces, cooked
  proteins, and complete dishes can each supply several meals ([Data](data.md)).
- Explicit cooking batches, yields, portions, allocations, intentional leftovers, and
  storage/assembly steps; a step-by-step prep walkthrough with saved progress.
- AI swaps, substitutions, and removals shown as previews, then validated and recalculated.
- Optional low-friction pantry with approximate presence or exact quantities.
- Editable, categorized shopping checklist with aggregation, manual adjustments, and purchase checks
  ([Pantry and shopping](pantry-shopping.md)).
- Undated saved meals/plans and favorites. Each dated use has its own batches, prep progress,
  pantry reservations, and purchases.
- Recurring schedules for whole plans or selected meals: fixed recipe, selection from saved
  items, or fresh generation from preferences and a prompt. Ordered saved-plan rotations with
  repeat-block durations and looping. One saved item can repeat on its own.
- Configurable AI provider through PydanticAI ([AI](ai.md)).
- Green accents, neutral surfaces, rounded selection cards, and pill controls ([Design](design.md)).

Never present unverified prices or nutrition targets as calculated facts.

## Capacity

Recommended starting cap: 1-8 eater profiles per owner. This is a recommendation to validate
with representative plans, not a measured limit.

At that cap, 7 days x (3 meals + 3 snacks) = 42 eating occasions, and 8 members give at most
336 member/occasion allocations. That is ordinary application data, not 336 AI-generated
recipes: shared meals point to common dish/component IDs, and Python expands membership and
scales quantities.

AI cost is driven by unique recipes/components, dietary variants, context size, and repair
attempts. A large household eating the same food can be cheaper to plan than two people with
incompatible requirements. Portion count and number of generated recipes are separate limits
(see [AI limits](ai.md#limits)).

## Deferred

- Grocery checkout and delivery, recipe scraping/import, separate member logins and invitations,
  shared ownership, social login, photo-based inventory, and barcode scanning.
- Intake logging, photo-based meal estimates, biometric calorie calculations, weight coaching,
  verified nutrition analysis, live grocery prices, and medical diet planning.
- Outbound notifications for schedule results.

## First release is done when

A user can create and save a valid 7-day batch-cooking plan, preview and apply an AI edit, get
correct shopping quantities, follow component-aware prep steps, configure a recurring plan or
meal, and revisit saved plans and schedule history after an app restart or redeploy, all with
pantry input skipped. Full checks: [Acceptance](acceptance.md).
