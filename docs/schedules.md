# Schedules and recurrence

A schedule places saved plans or recipes on the calendar every week, or every N weeks. Model
fields are in [Data](data.md#entities).

## Setting up a schedule

1. Choose Add to schedule from Schedules, a saved plan, or a recipe.
2. Pick a start date. The schedule repeats weekly on that weekday, or every N weeks.
3. Pick a mode and, for fixed mode, the rotation.
4. Save. Weeks land on the calendar 7 days ahead ([Execution rules](#execution-rules)).

The schedule page shows each schedule as a plain sentence ("Every Monday, Callie puts the next plan on
your planner a week early. After the last one, it starts over."), its plans in order, Active or
Paused, and a Coming up list of the next 4 weeks with each week's result and Skip or Undo. Mode
and rotation are changed in Edit. Past weeks sit behind a link.
The next occurrence is calculated from the start date, N, pause state, and skips; it's never
stored.

## Recipe modes

| Mode | Behavior |
| --- | --- |
| Fixed | Places the rotation's item for that week as-is. No AI. |
| Library | Picks from the household's favorite saved plans that fit current restrictions and equipment, least recently placed first. Library mode ignores the rotation list. If nothing fits, nothing lands and the week shows "nothing fits". |
| Fresh | Runs [AI generation](ai.md#generation-pipeline) from the schedule's saved prompt and creates a draft the user must approve. If it isn't approved by the week's start, nothing lands and Today shows "draft waiting". |

Fixed mode places meals as they are. If restrictions changed since, affected meals get the
warning badge ([Onboarding](onboarding.md#saving-and-later-changes)).

## Plan rotations

- The rotation is an ordered list of saved plans or recipes that always loops. List one twice to
  repeat it: A, A, B gives A, A, B, A, A, B.
- Week k of the schedule (counting occurrences from the start date) uses item k mod the list
  length. Skipped and missed weeks still count, so items stay tied to dates.
- Each item lands as its own dated plan starting on the week's start day. A plan shorter than 7
  days leaves the rest of the week open.
- Editing the rotation affects weeks that haven't landed yet.

## Exceptions and edits

- **Skip** a week: nothing lands that week. Skipping a week that already landed removes its dated
  plan.
- **Pause/resume:** nothing lands while paused. On resume, weeks fill from today on; paused weeks
  are skipped.
- Any other change to one week is a normal edit of its dated plan once it lands
  ([Editing](library.md#editing)).

## Results and review

- Each week's result (placed, skipped, draft waiting, nothing fits, failed) shows on the
  schedule page. Today shows "draft waiting" and failures.
- Fresh drafts are previewed, edited, and approved like any AI draft
  ([Library](library.md#generate-and-preview)). Approving places it on that week; approving after
  the week has started places only the days from today on.
- When a placed week clashes with existing meals, the worker keeps both and the calendar shows
  the clash for the user to resolve ([Calendar placement](library.md#calendar-placement)).
- Results stay in the app; no notifications in the MVP.

## Execution rules

- A daily worker task ([Architecture](architecture.md#jobs-and-worker)) places each week 7 days
  before it starts.
- Each week is one ScheduledRun, unique by (schedule, week start), so repeated or concurrent runs
  can't place a week twice.
- After downtime, the task fills from today on and marks weeks that already started as skipped.
- Dates resolve in the household timezone.
- Fresh-mode runs count toward the household's [AI limits](ai.md#limits).
- A failed run leaves the calendar unchanged.
