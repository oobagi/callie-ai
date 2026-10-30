# Decisions and open items

Cross-cutting rules that apply to every feature. Feature pages assume these and don't repeat them.
The stack is listed in [Architecture](architecture.md#stack).

## Principles

- **The app owns data and math.** AI proposes typed drafts and edit operations; Python retrieves
  context, checks constraints, calculates quantities, and commits. See [AI](ai.md).
- **One service layer.** Manual actions, AI proposals, and scheduled runs call the same
  server-side validation and calculation services, with the same authorization rules.
- **Household scoping.** Every read and write derives the household from the signed-in owner.
  See [Accounts](accounts.md#household-ownership).
- **Components are core.** The component graph, cooking batches, and output allocations are
  domain entities from the first migration. See [Data](data.md).
- **Immutable versions.** Accepted recipe, saved-plan, and dated-plan versions never change;
  edits create a new version or a dated exception. Undo is a new version.
- **Stable IDs, not names.** Recipes, components, occurrences, batches, and allocations are
  referenced by ID. Titles and ingredient labels are editable display text; two dishes can share a name.
- **Save is not schedule.** Generating, saving, and placing on the calendar are separate actions
  and states. Undated items never reserve pantry stock or create purchases. See [Library](library.md).
- **Preview before apply.** AI changes, regenerations, and AI-selected schedule results are
  reviewable drafts until the owner accepts them. Failures never touch accepted data.
- **Completed facts stay.** Edits, undo, and removal never undo recorded cooking or purchases.
- **No invented facts.** No unverified nutrition or prices, no AI-invented storage durations,
  no guessed unit conversions, no "tested" label on untested recipes.
- **Firm vs soft.** Firm exclusions always apply, including inside nested components; soft
  preferences can be overridden per request.
- **Provider independence.** PydanticAI with a configurable provider; no automatic fallback to an
  unrelated provider.
- **Pantry is optional.** Every flow works with the pantry skipped.

## Open items

| Item | Needed by |
| --- | --- |
| Private GitHub repo with Codespaces config; instructor access | Start of build |
| Seed-data schema and ingredient vocabulary | [Build step 3](build-plan.md) |
| AI model choice and API keys | [Build step 4](build-plan.md) |
| Cloud account/project, domain, region, database sizing, estimated cloud/API spend, spending controls | [Build step 7](build-plan.md) (deployment, not to start) |
| Confirm the redacted `/server_info/` meets the instructor's intent | Final assessment |
| Final deliverables deadline; presentation slot and format | [Assignment](assignment.md) |
