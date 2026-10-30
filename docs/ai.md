# AI

PydanticAI gives a provider-neutral integration with a configurable model/provider and explicit
capability checks. The model proposes structured recipe/plan drafts and edit operations; Django
services own context, ownership, constraints, quantities, and commits
([principles](decisions.md#principles)).

## Generation pipeline

1. **Freeze a request snapshot:** target kind (saved item or dated placement), profiles and
   exclusions, pantry confirmation states, 1-7 relative days and optional target dates,
   meal/snack coverage, cooking sessions, equipment, pinned meals, and the user's prompt.
2. **Shortlist in code:** retrieve a bounded set of compatible recipes/components. Pass compact
   summaries and IDs; fetch full instructions only for chosen recipes. Never inject the whole
   library or history.
3. **Plan manifest:** the model returns shared recipe/component references, audience groups,
   cooking sessions, yields, and compact allocations. Unknown recipes are explicit draft requests.
4. **Fill gaps:** generate missing recipe/component definitions in small bounded chunks. Validate
   nested references before completing the plan; hallucinated IDs are never silently accepted.
5. **Calculate:** expand group allocations and compute the component DAG, yields, pantry
   reservations, shopping deficits, and prep dependencies in Python.
6. **Validate and preview:** validate the full draft, allow one targeted repair, then preview.
   Save only on acceptance, in a version-checked transaction. Accepting an undated item saves
   library content; a dated placement separately commits batches, reservations, and shopping.

The model doesn't write a recipe per person's meal; shared outputs use IDs and scale factors.
Batch snacks when it makes sense; simple snacks like fruit or yogurt reference existing records.

## Tool groups

| Group | Operations | Boundary |
| --- | --- | --- |
| Household context | Read profiles/preferences and pantry snapshot | Household comes from the authenticated server session. |
| Recipe library | Search; read selected versions | Bounded results; seed or authorized private content only. |
| Plan drafts | Propose batches, allocations, new recipe requests | Typed draft; no database writes. |
| Plan changes | Replace/remove meals, change a component, scale selected batches | Base version, explicit targets, preview including propagated effects. |
| Validation/calculation | Check constraints; compute portions, pantry, shopping | Python is the authority; detailed machine-readable errors. |
| Persistence | Accept draft/change; save recipe/plan version | Server-controlled auth and transaction; never model-written SQL. |

- Expose only the model-callable operations a request needs; prefetch predictable reads instead
  of spending model turns on them.
- No shell, browser, SQL, cloud, or messaging tools.
- Recipe text is content, never instructions to expand tools or bypass ownership/constraint checks.

## Limits

Initial configurable values; tune them from measured runs.

- 8 profiles; 7 days; 3 meals + up to 3 snacks per day.
- At most 24 distinct recipe/component definitions per manifest; reuse raises coverage.
- At most 12 newly generated definitions per job, in chunks of at most 6. Needing more returns
  a scope/compatibility issue or asks the user to allow more reuse.
- Plan job: 1 planning call + up to 2 recipe-completion calls + at most 1 repair call.
- Edit job: 1 edit call + at most 1 repair; missing recipes draw from the same job budget.
- Up to 40 recipe summaries in initial context; tools never return unbounded text.
- Job deadline 120 s; per-provider-request deadline 45 s; record actual latency.
- Output token cap per request: start at 6,000.

Enforcement:

- Count physical provider attempts in an outer counter, not framework turns. Pair PydanticAI
  [usage limits](https://pydantic.dev/docs/ai/api/pydantic-ai/usage/) with outer deadlines,
  token caps, and tracked usage.
- Reserve budget for the repair call before optional generation starts.
- SDK/transport retries are bounded and share the job deadline. No opaque automatic fallback.
- Manual and scheduled work share concurrency, physical-call, deadline, and household budgets.
- Over budget returns a clear scope/compatibility result or fails cleanly.
- Reconcile measured usage with provider billing before treating a budget as a cost ceiling.

## Jobs

Fields are on GenerationRun ([Data](data.md#entities)); worker leasing is in
[Architecture](architecture.md#jobs-and-worker).

- States: queued, running, then reviewable, failed, or cancelled. Acceptance records the
  committed saved version or dated placement; accepting again returns that same result.
- Cancelled work can never publish a late result.
- Library saves and calendar placements use separate result contracts. Undated drafts may
  estimate requirements but never reserve inventory; date-sensitive prep/storage checks run at placement.
- Recurring rules use this same pipeline ([Schedules](schedules.md)).

## Edits

- Input: the selected objects, a compact plan summary, and the immutable base version.
- Output: typed operations and dependency changes, not a rewritten plan.
- The user previews removed/added meals, shared-component impacts, and shopping changes
  ([Library](library.md#editing)).
- Reject edits that target another household, unknown IDs, stale versions, completed batch
  facts, or pinned meals without explicit unpinning.

## Failures

Refusals, truncated output, malformed references, incompatibility, provider errors, timeouts,
and cancellation are job states. Partial drafts are discarded; saved versions stay intact. A
valid structured shape is not evidence of valid recipes, units, dietary compatibility, or safe storage.

## Provider evaluation

Run a fixed fixture set against at least two provider/model options:

- 1, 4, and 8 people; 1 and 7 days; meals plus snacks.
- Shared preferences, conflicting preferences, nested components.
- Sparse pantry, exact pantry, recipe-library misses.
- Edits to shared batches; impossible constraints.

Measure valid-plan rate, constraint violations, quantity errors, library reuse, recipes
generated, physical requests, tokens, recorded cost, elapsed time, cancellation, and repair rate.
Release requires zero negative yields or double counting and no silently ignored firm exclusion.
Semantic quality also needs human review of sample recipes and prep sessions.

Sources: [PydanticAI](https://pydantic.dev/docs/ai/overview/),
[providers](https://pydantic.dev/docs/ai/models/overview/),
[slim install](https://pydantic.dev/docs/ai/overview/install/).
