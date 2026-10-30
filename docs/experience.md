# Screens and navigation

The django-bootstrap5 navigation bar shows Planner, Prep, Recipes, Pantry, Shopping List,
Schedules, About, and account actions. Planner has three views: Today, Calendar, and Saved plans.
Visual rules are in the [Design system](design.md).

## Pages

| Page | Main content and actions | Spec |
| --- | --- | --- |
| Public landing / About | Explains the service and meal prep; Join/Login. | [Accounts](accounts.md) |
| Join / Login / reset | Django account forms; then onboarding or the requested authorized page. | [Accounts](accounts.md) |
| Onboarding | Focused setup steps, progress, editable answers, optional pantry, final review. | [Onboarding](onboarding.md) |
| Planner: Today | Today's meal timeline, relevant prep tasks, pending draft reviews, shopping status. | |
| Planner: Calendar | Dated meals/snacks, participants, cook sessions, schedule/swap/remove, repeat settings. | [Library](library.md) |
| Planner: Saved plans | Searchable library: name, length, defaults, favorites, next scheduled use. | [Library](library.md) |
| Plan detail | Meals, Schedule, Prep, and Groceries sections; Schedule/Duplicate/Edit/Archive. | [Library](library.md) |
| Generation / preview | Meal-or-plan request, progress/cancel, preview, Save, Save and schedule, Discard. | [Library](library.md) |
| Prep | Cook-day sessions, required ingredients/equipment, ordered shared tasks, quantities, saved progress. | [Prep](prep.md) |
| Recipes | Saved and seed recipes/components; search, favorites, detail, private edits, Schedule. | [Recipes](recipes.md) |
| Pantry | Have/low/out controls, optional amounts, confirmation dates, review of proposed updates. | [Pantry](pantry-shopping.md) |
| Shopping | Required/pantry-covered/to-buy quantities, categories, overrides, purchase checks, pantry confirmation. | [Shopping](pantry-shopping.md) |
| Schedules | Placements, ordered rotation rows and durations, loop, repeat modes, pause/resume, run results. | [Schedules](schedules.md) |
| Settings | Household and eater preferences, units, timezone, theme, password/account controls, deletion. | [Accounts](accounts.md#settings) |

Recipe and meal details show ingredients/components, per-serving and batch quantities,
equipment, active/total prep time where known, assembly, storage guidance, and scheduled uses.
Nutrition and cost totals appear only when backed by real data.

## Empty, loading, and conflict states

| Situation | Behavior |
| --- | --- |
| No saved plan | Offer generation or a saved recipe. Never show an empty schedule as active. |
| No meals today | Offer date navigation and calendar placement. Viewing does not advance repeat rules. |
| No pantry | Generate normally and list every required purchase. |
| Unknown pantry amount | Show "Check pantry"; ask for confirmation before any numeric deduction. |
| Occupied slot or incompatible recipe | Explain the affected people/dates and the resolution choices. |
| Unsaved edits | Keep the form on errors; confirm navigation that would discard them. |
| Provider unavailable or job invalid | Keep accepted state; offer retry or manual/saved-item actions. |
| Partly completed prep | Keep progress; reconcile affected cooked batches before applying edits. |
| Expired session | Return to Login; work already saved to the account is kept. |
