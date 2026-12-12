# Screens and navigation

On desktop, a left sidebar holds the Callie logo, then Planner, Shopping, Recipes, Rotation, and
Nutrition, with the account avatar at the bottom (Settings, theme, Log out). The current section is
highlighted green. Signed-out pages keep a top bar. Planner has three views: Today, Calendar, and
Saved plans. Visual rules are in the [Design system](design.md).

On phones, the five sections are top-level pages. Each has a menu button at the top left that opens
the Menu: the same five sections, then an account row to Settings and Log out. Planner,
Shopping, and Nutrition put previous and next week buttons at the top right. Prep opens from a cook day, and
pages inside a section have a back link on phones and a breadcrumb on desktop.

## Callie on every page

Callie is part of every app page, not a separate screen
([AI](ai.md#the-agent)).

- **Opening it.** An Ask Callie bar floats at the bottom of every signed-in page, on phone and
  desktop. Page actions sit in the page, never in a bottom bar. Cmd+K (Ctrl+K) opens Callie and
  puts the cursor in the message box. Esc closes an open dialog or menu first; otherwise it
  minimizes Callie. While Callie works in the background the bar shows its progress, and a dot
  when a reply or plan is ready.
- **What it knows.** Each message carries what you're looking at: the page and the item you last
  opened or selected (a plan, a day, a meal, a recipe, a shopping list). It shows as a chip above
  the message box ("Wed dinner · Shrimp fried rice"); remove the chip to ask without it. "Make
  this lighter" works on whatever is on screen.
- **Desktop panel.** Callie opens as a floating panel on the right, over the page. Move it to the
  left or right side (drag its header or use the move button), or minimize it back into the bar.
  The panel stays open, minimized, and on its side as you move between pages and after a reload
  (saved per browser). Below 1200px wide it opens as a full-height sheet on its side instead of
  floating, so it doesn't cover half a small laptop screen.
- **Changing pages mid-reply.** Pages are full loads, so the panel reconnects on the new page and
  keeps showing the running turn's steps and reply.
- **Minimized.** The bar shows when Callie is working and when a reply is waiting.
- **Phones.** Callie opens full screen; back minimizes it to the bar.
- **Changes show up live.** Each reply shows the steps taken and what changed, and the page
  behind updates the affected parts without a reload. If you're mid-edit in a form on that page,
  it doesn't swap under you: a banner says Callie changed it, and Refresh loads the new version.
  The What changed card offers one Undo for a turn with reversible plan changes. Selecting it or asking Callie to undo uses the same turn-level action.

## Pages

| Page | Main content and actions | Spec |
| --- | --- | --- |
| Public landing / About | Explains the service and meal prep; Get started (onboarding) or Login. | [Accounts](accounts.md) |
| Join / Login / reset | Django account forms. Join is the last onboarding step; Login opens the planner or the requested authorized page. | [Accounts](accounts.md) |
| Onboarding | Focused setup steps, progress, editable answers, final review, then account creation. | [Onboarding](onboarding.md) |
| Planner: Today | On the phone the header is the selected day ("Today" / "Wed, Nov 18"; "Tomorrow" or the date for other days), not "Planner". Desktop keeps "Planner" and the week's dates. On desktop, the plan placed this week shows as a green bar spanning its days (like a multi-day calendar event, inside the week grid, right under the day headers) with its name; tapping it opens the plan. The bar covers only the plan's days; two plans in a week sit side by side in the same row; when plans overlap, the later one shows as a "+1" chip that opens "This week's plans"; a plan that continues from last week or into next week has a squared edge with a chevron on that side. The bar's row always keeps its space, empty when nothing is placed, so the grid never changes height. Under it, each slot the week uses is one grid row, so a slot's meals line up and share a height across days, and each meal has its ⋯ menu (Change recipe, Servings, Eaters, Move, Remove from planner with Undo). The phone week strip is only a day picker: each day is one link with its weekday over its date, the selected day is a filled pill, and under the date a short bar marks a cook day and a dot marks a day with meals (that row keeps its height too). The selected day's agenda carries the rest: a cook day row (time and steps, opens Prep) above the meals, and the plans that cover the day under them, each with its full name and dates (a one-day plan shows its meal count instead), opening the plan. A Callie Summary line under the page header (today's cooking, items left to buy before the next cook day, a waiting draft or failed rotation week, as links, in Callie's speech bubble; on desktop it sits at the top of the right column under the week grid), today's meals, today's prep steps, and warnings. Desktop adds today's nutrition per eater and the next cook day. | |
| Planner: Calendar | One week at a time, Mon to Sun: dated meals and snacks, cook days, clashes, warning badges; place a saved plan or recipe. A meal shows who's eating only when it isn't everyone ("Just you", "Ava only"). Desktop moves between weeks with the week picker ("‹ This week ›") in the header, the same control as Nutrition; the phone swipes the week strip. | [Library](library.md#calendar-placement) |
| Planner: Saved plans | Searchable library: name, length, favorites, next use. | [Library](library.md#saved-plans-view) |
| Plan page | Meals, Prep, and Groceries for a dated plan, saved plan, or draft; manual edits, Ask Callie, Undo, History. Saved plans add Place, Add to rotation, Duplicate, Favorite, Archive. | [Library](library.md#editing) |
| Generation / preview | Plan request, progress/cancel, preview, Save, Save and add to rotation, Edit, Discard. | [Library](library.md#generate-and-preview) |
| Prep | Cook-day walkthrough: equipment, ordered steps to check off, saved progress. | [Prep](prep.md) |
| Recipes | Seed and private recipes; search, favorites, detail, edit (private version), Place, Add to rotation. | [Recipes](recipes.md) |
| Shopping List | One household list, one calendar week at a time with the Planner's week picker (the next cook day's week by default). Each cook date in the week is a section, merged across plans: categories, editable quantities, own items, checkboxes. | [Shopping](shopping.md) |
| Rotation | One list of plans that repeats weekly: on/off switch, rows with dates and results, Add a plan, reorder, Skip, Remove, Past weeks. | [Rotation](schedules.md) |
| Nutrition | A week picker; for each eater, daily average, macro split, and calories by day; an Everyone view comparing eaters; and the week's highest-calorie meals, from USDA ingredient data. | [Nutrition](nutrition.md) |
| Settings | Household and eater preferences, portion sizes, units, theme, timezone, email, password, plan and usage, connected agents, deletion. | [Accounts](accounts.md#settings) |
| Add to rotation | One tap from a saved plan, recipe, or preview; from the Rotation page, a picker with "A new plan from Callie" and saved plans. | [Rotation](schedules.md#adding-plans) |
| Recipe edit | Name, servings per batch, ingredients and amounts, steps; saving makes a household-private version. | [Recipes](recipes.md#versions-and-edits) |
| Delete account | What gets deleted, then the password and a red Delete account button. | [Accounts](accounts.md#account-deletion) |
| Connect agent | The OAuth approval page for an MCP client: signed-in account, Read only or Read and write, Allow or Cancel. | [AI](ai.md#mcp-server) |
| Not found / error | 404 for a missing page or another household's item (never 403, so nothing leaks); 500 with a way back to the Planner. | |

Recipe and meal details show ingredients/components, per-serving and batch quantities,
equipment, active and hands-off time, assembly, storage guidance, and rotation weeks. Nutrition
and cost totals appear only when backed by real data.

## Empty, loading, and conflict states

| Situation | Behavior |
| --- | --- |
| No saved plan | Offer generation or a recipe. Never show an empty rotation as on. |
| No meals today | Offer date navigation and calendar placement. |
| Calendar clash | Keep existing, Replace, or Keep both ([Library](library.md#calendar-placement)). |
| Meal breaks a diet rule | Warning badge; edit or ask Callie ([Onboarding](onboarding.md#saving-and-later-changes)). |
| Meal past fridge life | Frozen automatically with a thaw step; if it can't be frozen, a warning with an "Add a cook day" fix ([Prep](prep.md#storage-guidance)). |
| Rotation draft waiting or week failed | Today's Callie Summary links to Review or Try again; a draft never approved before its week ends reads "Not approved" ([Rotation](schedules.md#results-and-review)). |
| Plan changed mid-turn | Callie re-reads the plan and retries; it never writes over a newer revision ([Data](data.md#plan-history)). |
| Callie needs a yes | Removing a dated plan or a firm exclusion, generating a plan, deleting the account, and changing the email or password pause with Confirm / Cancel in the chat ([AI](ai.md#tools)). |
| AI limit reached | Say which limit and when it frees up ([AI](ai.md#limits)). |
| Unsaved edits | Keep the form on errors; confirm navigation that would discard them. |
| Provider unavailable or run failed | Keep saved data; offer Retry or manual edits. A failed generation shows Try again and Edit request. |
| Callie changed the page mid-edit | Keep the form; show the live-update banner with Refresh. |
| Expired session | Return to Login; work already saved to the account is kept. |
