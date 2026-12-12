# Rotation

Each household has one rotation: an ordered list of plans that repeats every week, like a playlist
on repeat. Callie puts each week's plan on the planner a week ahead. Model fields are in
[Data](data.md#entities).

## The Rotation page

Opened from Rotation in the sidebar (desktop) and the menu (phone).

- **Header:** "Rotation", subtitle "Repeats every week".
- **Switch:** "Repeat every week", on or off. Caption: "Callie adds each week's plan to your
  planner a week ahead." Off means nothing new lands; the list dims and reads "Off. Nothing new
  goes on your planner."
- **List:** one row per week, in order. Each row shows the plan's picture and name, the week's
  dates and its result ("Nov 16–22 · This week", "Nov 23–29 · On your planner", "Dec 7–13 ·
  Skipped", "Nov 23–29 · Draft waiting"), a drag handle to reorder, and a ⋯ menu.
- **Add a plan:** the last row. Under the list: "Then it starts over with Weeknight bowls."
- **Past weeks:** a link at the bottom to earlier weeks and their results.
- **Empty:** "No rotation yet", "Add a few saved plans and Callie puts one on your planner each
  week.", and an Add a plan button.

## Adding plans

- **From the Rotation page:** Add a plan opens a picker. The first row is "A new plan from
  Callie"; below it, search, All and Favorites chips, and saved plans. Picking a plan adds it to
  the end and shows "Added for Dec 14–20 · Undo".
- **From anywhere else:** a saved plan, a recipe, or a plan preview has "Add to rotation" (in a
  preview, "Save and add to rotation"). It adds to the end in one tap and shows "Added to your
  rotation · Dec 14–20 · View · Undo". A recipe added this way becomes a hidden 1-day plan
  ([Data](data.md#saved-patterns-vs-dated-instances)).
- **A new plan from Callie:** asks "What should Callie plan?" and adds a row named "New plan from
  Callie". Each time that row comes up, Callie drafts a fresh plan from the saved prompt a week
  ahead ([AI generation](ai.md#generation-pipeline)); it counts toward the weekly
  [AI limits](ai.md#limits). The draft needs approval; until it's approved, the row reads "Draft waiting" with a Review
  button and Today links to it. If the week ends (or a shorter plan's last day passes) before it's
  approved, nothing lands and the week reads "Not approved".
- Drafts and archived plans can't join the rotation.

## Row menu

- **Open plan:** opens the saved plan (or the draft, for a Callie row).
- **Skip `<week>`:** nothing lands that week; the row dims and reads Skipped. On a skipped row
  this is "Don't skip". Skipping a week that's already on the planner asks first ("Skip Nov 23–29?
  Batch Sunday comes off your planner for that week.") and takes its dated plan off. Skipping a
  Callie week while its draft is still being made stops it. Skip needs the rotation turned on at
  least once, so the week has a row. A week that started can be skipped only while its plan is
  on the planner, so Don't skip can always undo a skip.
- **Don't skip** on a week whose skip took its plan off the planner puts that same plan back,
  with its edits, until the week ends, even while the rotation is off. Days already past show as
  they were. A plan removed some other way (its plan page, the Planner) stays removed. Any other week shows Don't
  skip only before it starts; once it starts, it stays skipped, since it would land with days
  already gone. On a Callie week, a draft still waiting comes back as "Draft waiting", and a plan
  approved before the skip lands again; neither drafts a new plan.
- **Remove from rotation:** removes the row; later weeks move up. The toast reads "Removed from
  your rotation · Undo". Undo puts the row back where it was, with the same weeks, and turns the
  rotation back on if removing the last row turned it off.

## How weeks are assigned

- Weeks start on Monday in the household timezone. Week k of the rotation (counting from the
  week it was turned on) uses row k mod the list length. Skipped and missed weeks still count, so
  rows stay tied to dates. List a plan twice to repeat it: A, A, B gives A, A, B, A, A, B.
- Each row lands as its own dated plan starting that Monday. A plan shorter than 7 days leaves
  the rest of the week open.
- Reordering, adding, or removing rows affects only weeks that haven't landed yet. The week after
  the latest one that started or landed uses the row after the one that week used, in the new
  order, and later weeks follow in order. So later weeks move up at any point in the cycle, and a
  row added at the end lands after the rows ahead of it. A skipped or failed week that hasn't
  started keeps its date and moves to the row that now has that week, so it still shows and can
  be undone. Emptying the list and adding rows again starts from the first row, at the week after
  the latest one that started or landed. Weeks while the rotation was off still count as
  skipped, so after time off the first row to land may not be row 1.
- Turning it on for the first time starts with next Monday's week (row 1 lands then). Turning it
  off and on again keeps the original start: weeks fill from today on, and weeks while it was off
  count as skipped, so rows stay tied to dates.
- The switch is disabled while the list is empty, and removing the last row turns it off.
- Fixed rows place meals as they are. If restrictions changed since, affected meals get the
  warning badge ([Onboarding](onboarding.md#saving-and-later-changes)).
- Any other change to one week is a normal edit of its dated plan once it lands
  ([Editing](library.md#editing)).

## Results and review

- Each week's result (placed, skipped, draft waiting, not approved, failed) shows on its row and
  in Past weeks.
- A failed week (for example a Callie row when the weekly plan limit is used up) reads "Nov 23–29
  · Couldn't make this week's plan" with the reason as a footnote ("Weekly plan limit reached.")
  and a Try again button, which reruns it if the limit allows. Try again only shows before the
  week starts; once it starts, the failed week stays as it is. A Callie week whose draft was
  discarded reads "Not approved" with Try again too, until the week starts; Callie drafts it
  afresh.
- Today's Callie Summary links to a waiting draft ("Callie drafted next week's plan (Nov 23–29).
  Review") and a failed week ("Couldn't make next week's plan: weekly limit reached. Try again").
- Callie drafts are previewed, edited, and approved like any AI draft
  ([Library](library.md#generate-and-preview)). Approving places it on that week; approving after
  the week has started places only the days from today on.
- When a placed week clashes with existing meals, the worker keeps both and the calendar shows
  the clash for the user to resolve ([Calendar placement](library.md#calendar-placement)).
- Results stay in the app; no notifications in the MVP.

## Execution rules

- A daily worker task ([Architecture](architecture.md#jobs-and-worker)) places each week 7 days
  before it starts.
- Each week is one RotationRun, unique by (rotation, week start), so repeated or concurrent runs
  can't place a week twice.
- After downtime, the task fills from today on and marks weeks that already started as skipped.
- A failed run leaves the calendar unchanged.
