# Acceptance

Release scenarios, run against representative fixtures with domain-level checks and complete
user flows.

## Scenarios

| Area | Scenario and expected result | Spec |
| --- | --- | --- |
| Accounts | Join, log in, reset password, log out, and resume saved work in the same household. | [Accounts](accounts.md) |
| Ownership | Send another household's IDs to reads, edits, generation, schedules, and nested recipe references; nothing is exposed or changed. | [Accounts](accounts.md) |
| Onboarding | Set up one person and a mixed-preference household; add profiles; skip pantry and optional fields; add custom exclusions/dislikes/cuisines; leave and resume midway; correct invalid portions; no answers lost. | [Onboarding](onboarding.md) |
| Constraints | Apply differing firm exclusions and preferences; get compatible variants or an explicit unresolved conflict. Edit a firm exclusion after scheduling; affected meals are flagged. | [Onboarding](onboarding.md) |
| Units | Switch metric/imperial and round-trip quantities; stored requirements and ingredient dimensions don't change. | [Accounts](accounts.md#settings) |
| Generation | Generate a meal and 1- and 7-day plans; preview, save, discard. Discarded or failed drafts never replace accepted data. | [Library](library.md) |
| Capacity | Run 1, 4, and 8 profiles with meals and snacks; shared references keep growth in check; budget exhaustion returns a clear result. | [Product](product.md#capacity) |
| Library | Save undated meals/plans, find favorites, duplicate, edit as a new version, archive; historical uses are unchanged. | [Library](library.md) |
| Calendar | Schedule one saved plan in two date ranges; each has fresh batches/checklists and independent edits. | [Library](library.md) |
| Overlap | Place a meal on an occupied participant/date/slot; replacement requires explicit resolution. | [Library](library.md) |
| Repetition | Repeat one saved item; rotate several plans with unequal durations; reorder and loop; recipe mode stays independent of dates. | [Schedules](schedules.md) |
| Recurrence modes | Fixed reuses versions with no AI calls; library picks compatible saved items; fresh follows the stored prompt and yields a reviewable draft. | [Schedules](schedules.md) |
| Occurrence control | Pause, resume, skip, and edit one occurrence; run duplicate workers; every occurrence has at most one accepted result. | [Schedules](schedules.md) |
| Calendar stability | Open/refresh Today repeatedly and cross a week boundary; nothing advances, duplicates, or resets purchases from reads. | [Schedules](schedules.md) |
| Rule changes | Edit, pause, or delete a rule and change constraints during generation; change timezone; simulate downtime and DST; stale results can't commit. | [Schedules](schedules.md) |
| Components | A 1,200 g rice batch supplies 600 g and 400 g, leaving 200 g; raw rice is counted once. | [Data](data.md#components) |
| Graph validation | Reject component cycles, unknown IDs, duplicate snack identities, negative yields, over-allocation. | [Data](data.md) |
| AI edits | Swap, substitute, remove, pin, undo; propagated changes are previewed and unrelated meals kept. | [Library](library.md#editing) |
| Execution continuity | Accept a new version after shopping and partial prep; unchanged purchases/tasks keep state, completed batches keep actual facts, only active reservations count. | [Data](data.md#plan-versions-and-execution) |
| Stale previews | Change the plan or constraints before accepting a preview; it is revalidated and deliberately rejected or rebased. | [AI](ai.md) |
| Pantry | Skip pantry; enter "some rice" (unknown amount); allocate one exact bag across shared components and active plans; mark an item out. Deductions follow confirmed amounts only. | [Pantry](pantry-shopping.md) |
| Shopping | Combine matching ingredients, keep incompatible units separate, keep overrides, show deltas when a purchased item's need changes; remove a meal after shopping. | [Pantry](pantry-shopping.md) |
| Purchases | Repeat a purchase confirmation and retry a request; stock increases once. A new placement gets fresh purchase state. | [Pantry](pantry-shopping.md) |
| Prep | Finish shared components and assembly, record actual yield for a component batch used by several meals, resume after logout/restart; cooked facts stay intact. | [Prep](prep.md) |
| Recipe changes | Rename recipes and create same-named dishes; ID-based component and leftover links still resolve. | [Data](data.md) |
| Failure | Provider failure, invalid output, cancellation, missing credentials, lease recovery: retries bounded, no partial plan published. | [AI](ai.md#failures) |
| Accessibility | Complete forms by keyboard with visible focus, enlarged text, narrow layout, reduced motion; controls stay readable and reachable. | [Design](design.md) |
| Deletion | Delete an owner with pending work; sessions and rules stop and delayed jobs can't recreate private data. | [Accounts](accounts.md#account-deletion) |
| Persistence | Two app servers; replace a container; accounts, accepted plans, prep progress, purchases, and schedule results survive. | [Architecture](architecture.md#deployment) |

## Fixtures

- One person, pantry skipped, a saved 1-day plan, then a dated placement.
- Four people with shared dishes, a firm exclusion, a dislike, differing portions, multiple snacks.
- Eight profiles over seven days with reusable batches, a sparse pantry, and bounded generation.
- Impossible dietary/equipment requirements and not enough prep time.
- Two dated uses of one saved plan with different shopping progress and portions.
- A rotation of Plan A for two weeks and Plan B for one, including pause and restart.
- Prepared rice/vegetables/sauce shared across meals, with a meal removed after cooking.
- A concurrent edit, a pending provider response, and account/rule changes before acceptance.

AI provider comparison uses its own fixture set: [AI](ai.md#provider-evaluation).
Course submission checks: [Assignment](assignment.md#final-deliverables).
