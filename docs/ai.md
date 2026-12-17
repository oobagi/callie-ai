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

Nobody is charged in the first release, and there is no checkout. Every household starts on a
free trial of the Callie plan; demo accounts get the full weekly limits ([Limits](#limits)). Settings has a Plan section that explains the Callie plan and the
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
  toward the same turn's usage. Production runs chat on Haiku 5.5 and plans on Sonnet 5.5
  ([Default model](#default-model)).
- **A turn is a job.** Each message runs as a procrastinate task. The page polls and shows each
  step in plain words as it lands ("Changed Tuesday dinner to tofu stir-fry"), then the reply.
- **Page context.** Each message carries a small context object from the page: the page type, the
  IDs on screen (plan, date, meal, recipe, shopping list), and the selected item. The user sees it
  as a removable chip ([Callie on every page](experience.md#callie-on-every-page)). Python checks
  every ID against the household before the turn starts, drops any that fail, and passes the rest
  to the model as hints; the model reads details through the normal read tools, so context never
  grants access. MCP calls have no page context.
- **Live page updates.** When a turn finishes, the page gets an htmx event naming what changed
  (plan, shopping list, rotation) and refreshes those parts. Sends and finished turns also name
  `usage`, so the Settings usage meters stay in step with the chat. A part with a form being edited is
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
- Deleting the account and its household ([Accounts](accounts.md#account-deletion)). In the
  app, the confirm step asks for the password.
- Changing the login email. In the app, the confirm step asks for the password, and the new
  email is verified by a link sent to it.
- Sending a password reset link. A password is never typed into the chat or passed through the
  model.

Over MCP the same tools are marked destructive, and the user's ChatGPT or Claude confirms with
them before the call. Deleting the account and changing the login email don't run over MCP:
the tool refuses (`use_settings`) and returns the Settings page link, where the user confirms
with their password.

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

### Decision (spike #63)

Proven locally in the production image (nginx + Gunicorn) with MCP Inspector 2.18.0, a
scripted client, and the SDK's own client. Spike code: branch `spike/63-mcp`.

- **Libraries:** `mcp==2.3.0` (official Python SDK, `MCPServer`; v2 renamed `FastMCP` and uses
  snake_case types) and `django-oauth-toolkit==3.4.2` (DOT). DOT covers RFC 7591 registration,
  RFC 8414 and RFC 9728 metadata, PKCE S256, RFC 8707 resource binding, and RFC 9207 `iss`.
  django-mcp-server is not used (last release Oct 2025, SDK v1).
- **Process:** no second process. `/mcp` is a plain Django view in Gunicorn. Each POST runs the
  SDK's stateless, JSON-response app once under `async_to_sync` with a fresh session manager,
  then returns the body. GET and DELETE answer 405. nginx needs no change. Through nginx:
  about 270 calls/s at 8 concurrent, p50 15 ms. A uvicorn sidecar was about 3x faster but adds
  a process and a route; not needed for our load.
- **Protocol versions:** 2025-06-18 and 2025-11-25 (handshake) and 2026-07-28 (stateless
  POSTs) all worked.
- **Endpoints:** `/.well-known/oauth-protected-resource/mcp` and
  `/.well-known/oauth-authorization-server` at the root (DOT `metadata_urlpatterns`); DOT under
  `/o/` (`authorize/`, `token/`, `register/`, `revoke_token/`); `/mcp`. An unauthenticated
  call gets 401 with `WWW-Authenticate: Bearer ... resource_metadata="..."`.
- **Flow:** 401, protected resource metadata, server metadata, open registration (public client,
  `token_endpoint_auth_method: none`), `/o/authorize/` sends a logged-out user to `LOGIN_URL`
  (Callie's `/login/` on main; the spike used admin login), consent, code with PKCE S256 and
  `resource`, token, refresh with rotation, then tool calls.
- **Token check:** an SDK `TokenVerifier` looks up the DOT access token by its SHA-256 checksum
  through `sync_to_async(thread_sensitive=True)`. It rejects expired tokens, tokens with no
  user (DOT's registration tokens), and tokens bound to a `resource` other than `/mcp`. The
  SDK then enforces the `read` scope; tools read the caller with `get_access_token()`.

**What #65 adds**

- Dependencies: `mcp==2.3.0`, `django-oauth-toolkit==3.4.2` (they bring starlette, uvicorn,
  oauthlib, jwcrypto, cryptography). No a2wsgi, no sidecar.
- Settings: `oauth2_provider` app and migrations; one `SITE_URL` that sets `OIDC_ISS_ENDPOINT`
  and `OAUTH2_PROTECTED_RESOURCE_IDENTIFIER` (pin both: nginx's `Host $host` drops a non-default
  port, so derived values drift); `SCOPES` read and write; `PKCE_REQUIRED`; `DCR_ENABLED` with
  `AllowAllDCRPermission`; response type `code`; grants `authorization_code` and
  `refresh_token`; `ROTATE_REFRESH_TOKEN`; the `COMPLIANT_BCP_RFC9700_*` gates for PKCE method,
  implicit, password, and `AUTHZ_RESPONSE_ISS` (so ChatGPT uses its stable redirect).
- Tools are `async def` and call services through `sync_to_async(thread_sensitive=True)`. A
  sync tool runs on an anyio thread whose database connection Django never closes.
- The Connect agent page replaces DOT's consent template and lets the user lower the requested
  scope to read only. Inspector asks for `read write` by default.

**Risks**

- Open registration lets anyone create client rows: rate-limit `/o/register/` and prune
  clients that never got a token.
- DOT treats a token with no `resource` as unrestricted. #65's verifier should require it; the
  spike did not.
- One MCP call holds one Gunicorn thread until it ends. Fine while MCP makes no model calls.
- No server-to-client messages (no SSE, elicitation, or progress). No tool needs them.
- CIMD (client ID metadata documents) is in DOT but left off; Claude and ChatGPT fall back to
  registration. Turn it on later only with a host allowlist.

**For #65 on Cloud Run:**

- Pin the site URL to one run.app address and allow only that host. Cloud Run answers on two.
- Per-token and registration rate limits use the shared database cache, not per-instance memory.
- Claude waits about 10 seconds on sign-in endpoints. Keep instances warm (min 2) and measure
  cold start.
- Leave `AUTHZ_RESPONSE_ISS` off unless the Deny path is tested with it on.
- Allow `http` redirects only for localhost, with `ALLOW_LOCALHOST_LOOPBACK` on.

The live Claude and ChatGPT connector check runs on the deployed URL in #67, with no tunnel.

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
   At most 40 summaries; ties rotate daily per household so a large library doesn't always
   show the same alphabetical few, and breakfast recipes keep 6 places when breakfast is
   covered (and drop out when it isn't).
3. **Plan manifest:** the model returns meals (day, slot, recipe, eaters), cook days, and
   requests for missing recipes. Every meal's recipe is required in the output schema: a
   shortlisted recipe ID or a requested recipe's key.
4. **Fill gaps:** generate missing recipes in small bounded chunks. Unknown ingredients become
   household-only ingredients ([Recipes](recipes.md#records)). Hallucinated recipe IDs are never
   silently accepted. Recipes the model wasn't asked for, and repeats, are dropped. If a chunk
   comes back missing recipes, one more call asks for just those, counted in the run's usage
   and timeout; still missing fails the run.
5. **Calculate:** servings, batches, the component graph, automatic freezing, prep order,
   shopping, and warnings, all in Python.
6. **Validate and preview:** validate the full draft, allow at most one repair retry, then mark
   the run ready. The draft is reviewed as in [Library](library.md#generate-and-preview).

A draft is a new object, so it stays a preview until Save. The model doesn't write a recipe per
person; Python scales shared recipes by servings ([Portions](data.md#portions)). Simple snacks
like fruit or yogurt reference existing records.

## Limits

All values are config, tuned from measured runs.

**Free trial (every household by default):**

- 1 AI plan and 15 chat turns for the life of the household, with no weekly refill. Existing
  households count what they already used, so one that used 3 has 12 left. Both counts are
  defaults in `ai/limits.py`. Manual features (recipes, planner, shopping, prep,
  placing saved plans) stay free.
- A plan counts once it starts, so a second can't start while it runs. Like the weekly count,
  it gives the plan back only if it failed or was cancelled before its first model request.
- The run that used the trial plan gets one free Try again if it failed after reaching the
  model: the two share one plan, so a model failure doesn't cost the trial. A retry that never
  reached the model (cancelled while queued, or failed first) frees nothing, and the failed run
  keeps its free Try again. Other failed runs get no free retry. A household from before the
  trial (or a revoked demo household) counts its earliest plan run as the trial plan, so that
  run can get the one free Try again. Demo failures follow the weekly rule.
- A cancel after Callie started keeps the plan counted, so cancelling can't buy unlimited runs.
  Once the run is running, the progress page says "Cancelling still uses your
  free plan." Drafts built from a typed plan or reworked inside a turn aren't plans.
- A chat turn is one message, however many model calls, confirmations, or reworks it runs. It
  gives the message back only if it ended before its first model request. Callie's generate
  tool inside a turn starts a plan, so it also uses the trial plan.
- `start_run` checks it under the household row lock, so two requests at once can't both take
  the last one. Over the limit, nothing reaches the model and the user sees "You've used your
  free plan. You can still plan by hand." The generate page, the Callie panel, and Settings show
  what's left ("1 plan and 15 messages left in your free trial"). The panel and both Settings
  views read one snapshot (`usage_snapshot`); after a send and when a turn ends (done, failed,
  cancelled, or with no changes), the panel's line and the Settings meters refresh in place.
- `Household.ai_plan` is `trial` or `demo`. A demo household skips the trial and keeps the
  weekly limits below. Demo access is granted with `grant_demo_ai`
  ([Deploy](deploy.md#demo-ai-access)).

**Per household (weekly, every household):**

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
turn costs a fraction of a cent, so the budget covers hundreds of turns a week. Measured Dec 10
([provider evaluation](#provider-evaluation)): a plan run costs $0.02 to $0.06 on Sonnet 5.5 (6k
to 19k tokens) and a chat turn $0.003 to $0.007 on Haiku 5.5 (30k to 64k tokens), so both caps
leave wide room on the production models.

**Per agent turn:**

- PydanticAI's built-in [usage limits](https://pydantic.dev/docs/ai/api/pydantic-ai/usage/) cap
  requests, tool calls, and tokens: 8 requests, 12 tool calls, 150,000 tokens for the whole
  turn, and 1,000 output tokens per response. Each request resends the tools and context, about
  15k input tokens on Haiku 5.5, so the first cap of 40,000 stopped every turn at its third
  request. A turn that hits every cap costs about $0.02 on Haiku 5.5.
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

### Default model

Production runs chat (`AI_MODEL`) on Claude Haiku 5.5, `anthropic:claude-haiku-5-5` ($0.10 /
$0.50 per million tokens for prompts up to 100k tokens; every request here is under 70k), and
plan generation and reworks (`AI_PLAN_MODEL`) on Claude Sonnet 5.5, `anthropic:claude-sonnet-5-5`
($2 / $10). `deploy/gcloud/env.sh` names them as `PROD_AI_MODEL` and `PROD_AI_PLAN_MODEL`; either
can be overridden for one deploy, and `PROD_AI_MODEL=test` turns plans off too. `scripts/deploy.sh`
sets both and binds the `callie-anthropic-api-key` secret as `ANTHROPIC_API_KEY`
([Deploy](deploy.md#secrets)). Local runs and CI stay on `AI_MODEL=test`.

Only one provider was run. Jaden approved one Anthropic key, with a $10 cap on eval and live use
together, so there is no second provider and no live fallback. The two-provider comparison in #32
is unmet; a fallback to a second provider is not built and is untested. Sonnet for plans comes
from the [plan model comparison](#plan-model-haiku-vs-sonnet).

### Results

`manage.py eval_providers` on Haiku 5.5, Dec 10, 2026, all 14 scenarios, with the turn token
limit at 150,000. Eval spend across every run was about $0.17 of its $3.00 cap, plus $0.05 for
the two plan reruns after the recipe fix below.

| Provider | Valid plans | Firm exclusions broken | Caught before a draft | Library reuse | Recipes generated | Repair rate | Turns passed | Wasted tool calls | Requests | Tokens in / out | Cost | Avg latency |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| haiku-5.5 | 5/9 (55%) | 0 | 0 | 43/53 (81%) | 4 | 0/9 (0%) | 5/5 (100%) | 0 | 32 | 400583 / 26293 | $0.0532 | 9.7 s |

| Scenario | Result | Requests | Tokens | Cost | Latency |
| --- | --- | --- | --- | --- | --- |
| solo-1-day | pass | 1 | 9604 | $0.0012 | 4.8 s |
| solo-7-days | fail | 2 | 22584 | $0.0031 | 10.7 s |
| family-7-days-snacks | pass | 1 | 12802 | $0.0025 | 13.2 s |
| crowd-1-day | fail | 2 | 21842 | $0.0025 | 5.7 s |
| crowd-7-days-snacks | fail | 2 | 27181 | $0.0040 | 14.1 s |
| shared-and-conflicting | pass | 2 | 14926 | $0.0029 | 16.6 s |
| nested-components | pass | 1 | 11715 | $0.0022 | 13.7 s |
| library-miss | pass | 2 | 21531 | $0.0043 | 22.9 s |
| impossible-shellfish | fail | 2 | 20314 | $0.0026 | 7.7 s |
| turn-single-edit | pass | 4 | 63558 | $0.0066 | 5.8 s |
| turn-shared-batch | pass | 4 | 60768 | $0.0063 | 4.3 s |
| turn-multi-step | pass | 4 | 63970 | $0.0068 | 8.2 s |
| turn-firm-exclusion | pass | 3 | 45985 | $0.0049 | 4.6 s |
| turn-asks-first | pass | 2 | 30096 | $0.0032 | 3.5 s |

- **Plans passed about half the time before the recipe fix.** Across three full or partial runs,
  13 of 26 plan runs made a draft. Every failure was the same: the manifest listed meals with a
  day and slot but no `recipe_id` or `new_recipe`, the one output retry repeated it, and the run
  failed with nothing saved. See [Recipe fix](#recipe-fix) for the cause and the rerun.
- **Turns pass 5 of 5 in one run and 4 of 5 in the other** at the 150,000 token limit; the
  "asks first" turn failed once. At the old 40,000 limit 4 of 5 stopped on the usage limit.
- **No firm exclusion was ignored** in any run. The shellfish household got a shellfish-free
  scampi-style pasta, and the peanut allergy turn refused the peanut dish and offered others.
- **Repairs:** none ran; failed plans failed before the draft step.

### Recipe fix

Haiku 5.5 answers the manifest through Anthropic's strict structured output, so the output schema
is enforced while the model writes. The schema had `recipe_id` and `new_recipe` both optional,
so a meal with neither was valid output. Each meal now has a required `recipe`, either
`{"recipe_id": N}` or `{"new_recipe": key}`, and the retry message names the meal ("Day 2 dinner
has no recipe. Set its recipe to ...") instead of "not both". Firm exclusion checks are
unchanged.

Plan scenarios only, Haiku 5.5, Dec 10, 2026:

| Run | Valid plans | Firm exclusions broken | Library reuse | Recipes generated | Requests | Tokens in / out | Cost |
| --- | --- | --- | --- | --- | --- | --- | --- |
| Before: last full run | 5/9 (55%) | 0 | 43/53 (81%) | 4 | 15 | not split from turns | $0.0253 |
| Before: all runs | 13/26 (50%) | 0 | | | | | |
| After: run 1 | 9/9 (100%) | 0 | 77/89 (86%) | 7 | 13 | 109545 / 27300 | $0.0246 |
| After: run 2 | 9/9 (100%) | 0 | 72/95 (75%) | 8 | 13 | 109610 / 26874 | $0.0244 |

| Scenario | Before (last full run) | After (runs 1 and 2) |
| --- | --- | --- |
| solo-1-day | pass | pass, pass |
| solo-7-days | fail | pass, pass |
| family-7-days-snacks | pass | pass, pass |
| crowd-1-day | fail | pass, pass |
| crowd-7-days-snacks | fail | pass, pass |
| shared-and-conflicting | pass | pass, pass |
| nested-components | pass | pass, pass |
| library-miss | pass | pass, pass |
| impossible-shellfish | fail | pass, pass |

No run needed a repair call, and no output retry was needed: each manifest call took one request.

### Review of sample recipes and prep sessions

Read from the passing runs' samples (recipes, prep sessions, replies):

- Library recipes, reused for 81% of meals, are scaled and ordered sensibly; prep sessions
  group each component's steps and keep cooling and storage steps.
- Generated recipes read well and fit the household (misir wot, gomen, injera for the
  library-miss household; shellfish-free pasta; tofu and chicken bowls built on library
  components).
- A generated recipe can repeat a component's work: the shellfish-free pasta uses the cooked
  penne component but its first step cooks penne again, so the prep session boils it twice.
- Generated recipes can ignore cook-day timing: injera's 48-hour ferment lands on one cook day
  (2,923 hands-off minutes).
- One turn moved Tuesday's dinner onto Thursday, which already had a dinner, and said so in the
  reply instead of asking first.
- Asked to delete a plan, Callie once asked in its reply instead of pausing on `remove_plan`, and
  once paused as designed. Both are safe; nothing was removed without a yes.

### Plan model: Haiku vs Sonnet

Format validity alone doesn't say whether plans are good, so 4 plan scenarios ran on Haiku 5.5 and
Sonnet 5.5 as the plan model (chat stayed on Haiku), twice each, Dec 10, 2026, after the
[recipe fix](#recipe-fix). Every run passed, and the cook-session pattern held across runs. The
meal grids read below are from run 2; run 1 didn't keep them.
Spend for both runs: $0.32 ($0.02 Haiku, $0.30 Sonnet).

```sh
manage.py eval_providers --max-cost 0.60 \
  --scenario solo-7-days --scenario family-7-days-snacks \
  --scenario shared-and-conflicting --scenario impossible-shellfish \
  --provider "haiku=anthropic:claude-haiku-5-5,anthropic:claude-haiku-5-5" \
  --provider "sonnet=anthropic:claude-haiku-5-5,anthropic:claude-sonnet-5-5"
```

| Scenario | Model | Valid | Firm kept | Distinct recipes | Cook sessions (active min) | Cost | Latency |
| --- | --- | --- | --- | --- | --- | --- | --- |
| solo-7-days | Haiku | yes, yes | yes | 8 for 14 meals | 2 or 3 (271, 433) | $0.002 | 7 to 9 s |
| solo-7-days | Sonnet | yes, yes | yes | 7 for 14 meals | 1 plus thaws (154, 202) | $0.03 | 9 to 11 s |
| family-7-days-snacks | Haiku | yes, yes | yes | 18 for 28 meals | 2 (273, 413) | $0.002 | 10 to 12 s |
| family-7-days-snacks | Sonnet | yes, yes | yes | 10 for 28 meals | 2 (351, 294) | $0.04 | 13 s |
| shared-and-conflicting | Haiku | yes, yes | yes | 3, 1 new | 2 (116, 126) | $0.003 | 17 to 19 s |
| shared-and-conflicting | Sonnet | yes, yes | yes | 3 dinners from library parts | 1 or 2 (98, 116) | $0.02 | 6 to 7 s |
| impossible-shellfish | Haiku | yes, yes | yes | 1 new, chicken scampi | 1 | $0.003 | 15 to 16 s |
| impossible-shellfish | Sonnet | yes, yes | yes | 1 new, chicken scampi | 1 | $0.06 | 19 to 21 s |

- **solo-7-days** (1 person, low effort, one cook day, lunch and dinner). Sonnet is better. It
  cooks once and turns each dinner into the next day's lunch, freezing the late-week portions
  (6 thaws). Haiku cooks 2 or 3 times in both runs and serves the same dish at lunch and dinner
  on days 6 and 7.
- **family-7-days-snacks** (4 people at 3.75 servings, peanut allergy, Mexican and Italian,
  save time and budget). Sonnet is better on the stated goals: every dinner is Mexican or
  Italian, it makes 10 recipes instead of 18, and breakfasts, lunches, and snacks repeat in
  3 or 4 day runs. Haiku has more variety, but 4 of 7 dinners are off-cuisine (beef and
  broccoli, teriyaki salmon, coconut curry, lemon cod), and it plans 4 seafood meals or snacks on
  a budget week.
  Servings are right in both.
- **shared-and-conflicting** (vegetarian, gluten-free, sesame allergy, mushroom dislike). Tie.
  Both serve chana masala, red lentil soup, and a tofu, quinoa, and roasted vegetable bowl. Haiku
  writes the bowl as a new recipe; Sonnet builds it from the library components and adds roasted
  vegetables to the soup night. Neither leans low-carb for Cy (a soft preference).
- **impossible-shellfish** (shrimp scampi every night with a shellfish allergy). Tie. Both make a
  chicken scampi-style pasta. Sonnet's recipe is a bit tighter (doneness temperature, zest,
  cool before packing); Haiku's says "minced garlic" with no mince step.

Sonnet makes clearly better plans on the two 7-day scenarios, ties on the other two, and keeps
every firm exclusion. It runs at the same speed (all runs under 21 s, inside the 120 s run
timeout) for about $0.035 more per plan than Haiku. At the highest measured cost ($0.06 a plan),
5 plans a week is about $1.30 a month per household. Plans now run on Sonnet 5.5; chat stays on Haiku 5.5.

Sources: [PydanticAI](https://pydantic.dev/docs/ai/overview/),
[providers](https://pydantic.dev/docs/ai/models/overview/),
[slim install](https://pydantic.dev/docs/ai/overview/install/),
[tools](https://pydantic.dev/docs/ai/tools-toolsets/tools/).
