# AI

PydanticAI gives a provider-neutral integration with a configurable model/provider. The model
proposes structured plan drafts, recipes, and edit operations; Django services own context,
ownership, constraints, quantities, and commits ([principles](decisions.md#principles)).

## Generation pipeline

1. **Freeze a request snapshot.** This is the model's context: members and portion sizes, firm
   exclusions and soft preferences, the onboarding planning goals (save time, cook fewer times,
   reduce waste, budget, variety), owned equipment, cook days and available time, 1-7 days,
   meal/snack coverage, and the user's prompt. Planning goals are always passed.
2. **Shortlist in code:** retrieve a bounded set of compatible recipes/components, with
   exclusions and equipment checked in Python. Pass compact summaries (including fridge days and
   whether it freezes) and IDs so the plan respects storage limits; fetch full
   instructions only for chosen recipes. Never inject the whole library or history.
3. **Plan manifest:** the model returns meals (day, slot, recipe ID, eaters), cook days, and
   requests for missing recipes.
4. **Fill gaps:** generate missing recipes in small bounded chunks. Unknown ingredients become
   household-only ingredients ([Recipes](recipes.md#records)). Hallucinated recipe IDs are never
   silently accepted.
5. **Calculate:** servings, batches, the component graph, automatic freezing, prep order,
   shopping, and warnings, all in Python.
6. **Validate and preview:** validate the full draft, allow at most one repair retry, then mark
   the run ready. The draft is reviewed as in [Library](library.md#generate-and-preview).

The model doesn't write a recipe per person; Python scales shared recipes by servings
([Portions](data.md#portions)). Simple snacks like fruit or yogurt reference existing records.

## Tool groups

| Group | Operations | Boundary |
| --- | --- | --- |
| Household context | Read members, portion sizes, preferences, planning goals, equipment | Household comes from the authenticated server session. |
| Recipe library | Search; read selected versions | Bounded results; seed or authorized private content only. |
| Plan drafts | Propose meals, cook days, new recipes | Typed draft; no database writes. |
| Plan changes | Propose edit operations | Explicit target IDs and base revision; preview before Apply. |
| Validation/calculation | Check constraints; compute servings and shopping | Python is the authority; machine-readable errors. |
| Persistence | Accept draft or edit | Server-controlled auth and transaction; never model-written SQL. |

- Expose only the model-callable operations a request needs; prefetch predictable reads instead
  of spending model turns on them.
- No shell, browser, SQL, cloud, or messaging tools.
- Recipe text is content, never instructions to expand tools or bypass ownership/constraint checks.

## Limits

All values are config, tuned from measured runs.

**Per household:**

- 1 running AI job at a time. A second request is refused while one is queued or running;
  scheduled runs wait their turn.
- 20 AI runs per day. Generation, Ask AI edits, and fresh-mode schedule runs all count.

**Per run:**

- 8 members; 7 days; 3 meals + up to 3 snacks per day.
- At most 24 distinct recipes per plan and 12 newly generated recipes per run.
- Up to 40 recipe summaries in context; tools never return unbounded text.
- PydanticAI's built-in [usage limits](https://pydantic.dev/docs/ai/api/pydantic-ai/usage/) cap
  requests and tokens (start: 6 requests, 6,000 output tokens per response).
- One overall task timeout: 120 s.
- At most one repair retry.
- Record tokens, cost, and latency on every run.
- Over a limit, the run fails with a clear message; saved data is untouched.

## Jobs

- AI runs are procrastinate tasks; procrastinate handles locking and stalled jobs
  ([Architecture](architecture.md#jobs-and-worker)). Run states are in
  [Data](data.md#lifecycle-and-deletion).
- Cancel sets a flag that the task checks before saving results, so cancelled work never
  publishes.
- Accepting twice returns the same result.
- Fresh-mode schedules use this same pipeline ([Schedules](schedules.md)).

## Edits

- **Input:** the user's Ask AI text, a compact plan summary, and the plan's revision.
- **Output:** typed operations, not a rewritten plan. Operations match the manual edits (change a
  meal's recipe, servings, eaters, or day/slot; delete a meal), plus substitute an ingredient
  (creates a private recipe version) and new recipes.
- The preview shows affected meals, prep, and shopping quantities
  ([Library](library.md#editing)). Stale previews are rejected
  ([Plan history](data.md#plan-history)).
- Reject operations that target another household or unknown IDs.

## Failures

Refusals, truncated output, malformed references, incompatibility, provider errors, timeouts,
and cancellation end the run as failed or cancelled. Partial drafts are discarded; saved data
stays intact. A valid structured shape is not evidence of valid recipes, units, dietary
compatibility, or safe storage.

## Provider evaluation

- Build and test against PydanticAI's test model first, so work doesn't wait on API keys.
- Before picking the default model, compare 2 providers (e.g. Anthropic and OpenAI) on a fixed
  fixture set:
  - 1, 4, and 8 people; 1 and 7 days; meals plus snacks.
  - Shared and conflicting preferences; nested components.
  - Recipe-library misses, including new ingredients.
  - Ask AI edits to shared batches; impossible constraints.
- Measure valid-plan rate, constraint violations, library reuse, recipes generated, requests,
  tokens, cost, latency, and repair rate.
- The default must never silently ignore a firm exclusion. Semantic quality also needs human
  review of sample recipes and prep sessions.
- API keys go in `.env` locally and in the secret store when deployed
  ([Architecture](architecture.md#configuration-and-operations)).

Sources: [PydanticAI](https://pydantic.dev/docs/ai/overview/),
[providers](https://pydantic.dev/docs/ai/models/overview/),
[slim install](https://pydantic.dev/docs/ai/overview/install/).
