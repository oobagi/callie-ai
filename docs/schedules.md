# Schedules and recurrence

Generate, save, place on the calendar, then set repetition on the scheduled item. Repeat controls
use dates and meal slots. When background generation runs is internal worker configuration.

## Setting up a schedule

1. Pick a saved meal or 1-7-day saved plan from its detail page or the library.
2. Choose a start date, participants, portions, and meal slots where relevant.
3. Preview occupied slots, cooking sessions, shopping changes, and compatibility conflicts.
4. Confirm a one-time placement, or open Repeat to set a pattern and optional end date.
5. Choose the recipe mode for future occurrences.

One saved item can repeat on its own. Accepted placements are dated snapshots; editing the saved
item doesn't change them ([Library](library.md#editing)).

## Recipe modes

| Mode | Behavior |
| --- | --- |
| Fixed | Reuse exact saved plan/recipe versions with selected portions. No AI call unless adaptation is requested. |
| Library | Pick compatible saved meals/plans using filters, preferences, and an optional prompt. No match is shown as a result. Never invents recipes. |
| Fresh | Generate a new draft from current household constraints and a stored prompt, e.g. "Asian-inspired lunches using pantry ingredients". |

Frequency and recipe mode are independent: a Tuesday lunch can repeat the same meal, pick a
different saved meal, or ask for something fresh under the same pattern. Every mode revalidates
exclusions, equipment, quantities, and storage guidance. An incompatible fixed recipe reports a
conflict; it never silently switches modes.

## Plan rotations

An ordered list of saved plans. Each row has a saved version, participant/portion defaults, and
a positive repeat count. Rows can be added, removed, reordered, and resized. A loop toggle
controls whether the sequence restarts.

- One block = the plan's length. Two blocks of a 7-day plan = two weeks. For shorter plans,
  show the resulting dates explicitly.
- Each dated instance is still at most 7 days, even when the rotation runs for months.
- Example: Plan A x2, Plan B x1, loop gives A, A, B, A, A, B.
- The next entry is derived from the anchor date, ordered rows, durations, and exceptions.
  Opening or refreshing Today never advances it.
- Show active/paused state, next occurrence, upcoming placements/drafts, and conflicts.
- Pause stops future work; completed instances and accepted meals stay accessible. Resume
  previews future dates instead of replaying every missed block.

## Exceptions and edits

- Conflicts are scoped to household, participant, local date, meal slot, and slot index. Several
  members can share one meal; different groups can have different meals in a slot.
- Replacing an occupied target, or adding a second meal for the same participant and occasion,
  needs explicit confirmation. A new slot index alone doesn't authorize an extra meal.
- Editing a repeated meal defaults to This occurrence. Future occurrences is a separate choice
  that previews the rule change and affected instances.
- Skip, swap, portion change, and pin are explicit per-occurrence exceptions.
- Reordering a rotation previews changes from a chosen effective date; completed weeks and
  past cooking/purchases are untouched.

## Results and review

- Fixed mode: confirming the rule authorizes deterministic placements into free slots, subject
  to current constraints and exceptions.
- Library and fresh modes produce reviewable drafts. The owner accepts them before they change
  reservations or purchases.
- Results appear in Planner and Schedules with target dates, source request, affected meals, and
  compatibility results. Invalid or stale results leave the calendar unchanged.
- Confirming the same result twice creates no extra plan, batch, or reservation.
- Only a bounded upcoming window is materialized. Months of repeats never generate months of
  recipes at once.
- Run results stay in the app (no notifications in the MVP).

## Execution rules

The database-backed worker ([Architecture](architecture.md#jobs-and-worker)) runs the same
planning services as manual actions and prepares future work without anyone visiting Today.
Model fields are in [Data](data.md#entities).

- Each occurrence has a unique key and at most one accepted result. Before commit, recheck
  household ownership, rule version, exceptions, exclusions, and target calendar state.
- Edited, paused, deleted, or expired rules are rechecked before publishing; stale rules can't commit.
- Dates resolve in the household timezone. DST changes never duplicate or skip an occurrence,
  since it is identified by local date and meal slot.
- Retries and provider attempts share the household job/concurrency budget ([AI](ai.md#limits)).
- Failure, exhausted budget, cancellation, or provider outage keeps accepted plans intact.
- After downtime, process only the latest missed generation occurrence and show older ones as
  skipped. Preview current deterministic placements instead of generating obsolete weeks.
- A manual refresh gets its own attempt identity but still yields one accepted result per occurrence.
