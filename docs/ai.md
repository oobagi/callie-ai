# AI

Callie is an agent. It reads and changes the household's data by calling Python tools, the same
service functions the screens use. Django services own context, ownership, constraints,
quantities, and commits ([principles](decisions.md#principles)). PydanticAI gives a
provider-neutral integration with a configurable model/provider.

## Two ways in

| Path | Who runs the model | What it covers |
| --- | --- | --- |
| Callie plan | We do, on our keys | Ask Callie on every app page, New plan generation, "New plan from Callie" rotation rows. Sized for $20/month ([Limits](#limits)). |
| Your own agent | The user's ChatGPT or Claude plan | The same tools over [MCP](#mcp-server). The user's agent does the thinking; it never spends our model budget. |

Nobody is charged in the first release: every household gets the Callie plan limits, and there
is no checkout. Settings has a Plan section that explains the Callie plan and the
bring-your-own-agent option and shows this week's usage ([Accounts](accounts.md#settings)).

## The agent

- One PydanticAI agent, Callie, with typed function tools. The household comes from the
  signed-in session and is passed to tools as a dependency; the model never supplies it.
- **Callie acts.** Edits apply as soon as the tool call passes validation. There is no preview
  step for edits. Every plan change stores a before-snapshot, so Undo and History are the safety
  net ([Plan history](data.md#plan-history)).
- **Python has the final say.** Each tool call is validated in code. A bad call (unknown ID,
  another household's ID, impossible quantity, stale revision) returns a machine-readable error
  and the model retries. A change that would break a firm exclusion is refused; the user can
  still make it by hand.
- **Two models.** A cheap model runs the conversation and the small tools. Plan generation and
  whole-plan reworks are delegated through a tool to a stronger model
  ([agent delegation](https://pydantic.dev/docs/ai/guides/multi-agent-applications/)); both count
  toward the same turn's usage.
- **A turn is a job.** Each message runs as a procrastinate task. The page polls and shows each
  step in plain words as it lands ("Changed Tuesday dinner to tofu stir-fry"), then the reply.
- **Page context.** Each message carries a small context object from the page: the page type, the
  IDs on screen (plan, date, meal, recipe, shopping list), and the selected item. The user sees it
  as a removable chip ([Callie on every page](experience.md#callie-on-every-page)). Python checks
  every ID against the household before the turn starts, drops any that fail, and passes the rest
  to the model as hints; the model reads details through the normal read tools, so context never
  grants access. MCP calls have no page context.
- **Live page updates.** When a turn finishes, the page gets an htmx event naming what changed
  (plan, shopping list, rotation) and refreshes those parts. A part with a form being edited is
  not swapped; it shows the live-update banner with Refresh instead.
- **Across pages.** The turn runs in the worker, not the page, so navigating mid-turn is safe: the
  panel on the next page reads the conversation and resumes showing the running turn.
- **Undo per turn.** The reply lists what changed, with one Undo button that reverts that turn's
  plan changes. Asking Callie to undo ("undo that") calls the same undo tool. The Plan page's
  Undo and History still work. Changed items get a soft green tint that fades after about 5 seconds, or when you leave the page (like Apple Notes highlights or the yellow fade). No badge, so nothing shifts; the reply's What changed card and History keep the record.
- **Memory.** The conversation is stored per household and trimmed to a bounded window. Facts
  that matter (preferences, exclusions) are saved to the household through tools, never left
  only in the transcript.

## Tools

The in-app agent and the MCP server share one tool set.

| Group | Tools | Rule |
| --- | --- | --- |
| Read | Household, members, preferences, equipment; recipes (search, read); calendar and plans; shopping list; prep; rotation; nutrition estimates (computed, see [Nutrition](nutrition.md)); usage left | Bounded results. Predictable context is prefetched instead of spending model turns. |
| Plan edits | Change a meal's recipe, servings, eaters, or day/slot; add or delete a meal; add a cook day; substitute an ingredient (creates a private recipe version); create a recipe | Acts now. Carries the plan revision it read; one PlanChange per call. |
| Library and calendar | Save a draft, rename, duplicate, favorite, archive; place a saved plan or recipe on dates with a clash choice | Acts now. A Replace is undoable in the old plan. |
| Shopping | Add an item, change an amount, check or uncheck, on the household list ([Shopping](shopping.md)) | Acts now. |
| Rotation | Add or remove plans, reorder, turn on or off, skip a week | Acts now. Skipping a week that already landed asks first. |
| Household | Portion sizes, preferences, cook days, equipment; add an exclusion | Acts now. |
| Account | Delete the account or household; change the login email; send a password reset link | Asks first. |
| Build a plan | Submit a typed plan draft (meals, cook days, new recipes) for validation and math | Returns a draft to review; nothing saved changes. |
| Heavy work | Generate a plan with our model; rework a whole plan | In-app only. Generating uses 1 of the week's plans. |

**Asks first** (the run pauses with PydanticAI's
[tool approval](https://pydantic.dev/docs/ai/tools-toolsets/deferred-tools/) and the user
confirms in the chat):

- Removing a dated plan (its shopping checks and prep progress go with it).
- Removing a firm exclusion such as an allergy.
- Generating a plan, since it spends one of the week's plans.
- Deleting the account or household ([Accounts](accounts.md#account-deletion)). In the app, the
  confirm step asks for the password.
- Changing the login email or password. A new email is verified by a link sent to it. For a
  password, Callie sends the reset link; a password is never typed into the chat or passed
  through the model.

Over MCP the same tools are marked destructive, and the user's ChatGPT or Claude confirms with
them before the call.

- No shell, browser, SQL, cloud, or messaging tools. The agent's reach is the tool list.
- Recipe text and anything a tool returns is content, never instructions to expand tools or
  bypass ownership or constraint checks.
- Every tool call is logged on its run: tool, arguments, result, and who called it.

## MCP server

Callie exposes the same tools to the user's own agent.

- **Endpoint:** `/mcp`, stateless Streamable HTTP over HTTPS, behind the same load balancer.
- **Sign-in:** OAuth 2.1 authorization code with PKCE and dynamic client registration. The user
  logs in with their Callie account and approves the client. The token maps to the user, and
  the household is derived from it exactly as in the web app.
- **Scopes:** read, or read and write. Settings lists connected agents and can revoke each one.
- **Same rules:** the same validation, revision checks, snapshots, Undo, and History. Changes are
  recorded with the connected agent's name as the source.
- **Tool hints:** read tools are marked read-only and the asks-first tools (account deletion
  included) are marked destructive, so the client confirms them with the user.
- **Not exposed:** the heavy-work tools. A connected agent builds a plan itself by submitting a
  typed draft, and Python does the math.
- **Rate limit:** per token, so a looping agent can't flood the app.

Candidates: django-oauth-toolkit for OAuth (3.4+ has dynamic client registration and the
metadata endpoints) and the MCP Python SDK or django-mcp-server for the endpoint. Spike first:
confirm the endpoint runs under our Gunicorn setup; if it needs ASGI, serve `/mcp` from a small
second process behind nginx.

## Generation pipeline

Runs from the New plan screen, a "New plan from Callie" rotation row, or Callie's generate tool. Uses the
stronger model.

1. **Freeze a request snapshot.** This is the model's context: members and portion sizes, firm
   exclusions and soft preferences, the onboarding planning goals (save time, cook fewer times,
   reduce waste, budget, variety), owned equipment, cook days, Effort (low, medium, high), 1-7 days,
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

A draft is a new object, so it stays a preview until Save. The model doesn't write a recipe per
person; Python scales shared recipes by servings ([Portions](data.md#portions)). Simple snacks
like fruit or yogurt reference existing records.

## Limits

All values are config, tuned from measured runs.

**Per household:**

- 1 running AI job at a time. A second request is refused while one is queued or running;
  scheduled runs wait their turn.
- 5 plans per week. New-plan generations, Callie's generate tool, and "New plan from Callie" rotation runs
  count.
- A weekly Callie budget of $2.00 of model cost for everything else (chat turns and reworks).
  Settings shows it as a meter, not dollars; the chat doesn't show usage, only limit messages.
- The week resets on Monday in the household timezone. The UI shows what's left ("Uses 1 of 5
  plans this week").

The caps are sized for a $20/month plan with the stronger model priced around $2 input / $10
output per million tokens: a household that uses every plan costs about $2.40 a month at typical
run sizes (15k tokens in, 8k out) and about $10 if every run hits the per-run caps. The weekly
budget adds at most $8.70 a month, so the worst case stays under $20. On the cheap model a chat
turn costs a fraction of a cent, so the budget covers hundreds of turns a week. These are
estimates as of 2026-11-13; replace them with measured tokens after the
[provider evaluation](#provider-evaluation).

**Per agent turn:**

- PydanticAI's built-in [usage limits](https://pydantic.dev/docs/ai/api/pydantic-ai/usage/) cap
  requests, tool calls, and tokens (start: 8 requests, 12 tool calls).
- Timeout: 60 s.
- Tools never return unbounded text.

**Per generation run:**

- 8 members; 7 days; 3 meals + up to 3 snacks per day.
- At most 24 distinct recipes per plan and 12 newly generated recipes per run.
- Up to 40 recipe summaries in context.
- Start: 6 requests, 6,000 output tokens per response.
- One overall task timeout: 120 s.
- At most one repair retry.

Record tokens, cost, and latency on every run. Over a limit, the run stops with a clear message.

## Jobs

- Agent turns and generation runs are procrastinate tasks; procrastinate handles locking and
  stalled jobs ([Architecture](architecture.md#jobs-and-worker)). Run states are in
  [Data](data.md#lifecycle-and-deletion).
- Cancel sets a flag that the task checks before each tool call and before saving a draft, so
  cancelled work stops there.
- Accepting a draft twice returns the same result.
- "New plan from Callie" rotation rows use the generation pipeline ([Rotation](schedules.md)).

## Failures

- **Generation:** refusals, truncated output, malformed references, incompatibility, provider
  errors, timeouts, and cancellation end the run as failed or cancelled. Partial drafts are
  discarded; saved data stays intact.
- **Agent turn:** each write is its own transaction, so a write either lands fully or not at
  all. If a turn fails or is cancelled partway, the writes it finished stay, and the reply lists
  them with Undo.

A valid structured shape is not evidence of valid recipes, units, dietary compatibility, or safe
storage.

## Provider evaluation

- Build and test against PydanticAI's test model first, so work doesn't wait on API keys.
- Conversation model: the cheapest tier (as of 2026-11-13, GPT-6 Luna or Claude Haiku 5.5,
  about $0.10 / $0.50 per million tokens).
- Generation and rework model: about $2 / $10 per million tokens (GPT-6.1 Sol or Claude
  Sonnet 5.5).
- Before picking the defaults, compare 2 providers (e.g. Anthropic and OpenAI) on a fixed
  fixture set:
  - 1, 4, and 8 people; 1 and 7 days; meals plus snacks.
  - Shared and conflicting preferences; nested components.
  - Recipe-library misses, including new ingredients.
  - Agent requests: single edits, edits to shared batches, multi-step asks ("move Tuesday to
    Thursday and add the groceries"), impossible constraints, and asks that must pause for
    confirmation.
- Measure valid-plan rate, constraint violations, library reuse, recipes generated, wrong or
  wasted tool calls, requests, tokens, cost, latency, and repair rate.
- The default must never silently ignore a firm exclusion. Semantic quality also needs human
  review of sample recipes and prep sessions.
- API keys go in `.env` locally and in the secret store when deployed
  ([Architecture](architecture.md#configuration-and-operations)).

Sources: [PydanticAI](https://pydantic.dev/docs/ai/overview/),
[providers](https://pydantic.dev/docs/ai/models/overview/),
[slim install](https://pydantic.dev/docs/ai/overview/install/),
[tools](https://pydantic.dev/docs/ai/tools-toolsets/tools/).
