# Acceptance

End-to-end demo scenarios for release. Run each locally and on the deployed site. Together they
cover the [course requirements](assignment.md#requirement-map) and the main flows.

## Scenarios

| # | Scenario and expected result | Spec |
| --- | --- | --- |
| 1 | **Accounts:** open About; join, log out, log in, and reset the password by email. Saved work is still there. | [Accounts](accounts.md) |
| 2 | **Onboarding:** set up three people with different portion sizes, a firm allergy, a dislike, planning goals, and equipment. Leave midway and resume in the same browser; no answers are lost. The account is created at the last step. | [Onboarding](onboarding.md) |
| 3 | **Generate:** ask for a 7-day plan with snacks and watch progress. The preview shows shared components, servings, prep, and groceries; no meal breaks the allergy or needs missing equipment. Save it. | [Library](library.md#generate-and-preview) |
| 4 | **Math:** one rice batch feeds two meals and raw rice is counted once; servings follow eaters and portion sizes; switching to US units changes display only. | [Data](data.md) |
| 5 | **Edit:** change a meal's eaters by hand; ask Callie "make Tuesday vegetarian" and it changes the plan and says what changed; asking it to undo restores it. Ask Callie to remove a dated plan; it asks before doing it. Add an exclusion in Settings; affected meals get a badge. | [Library](library.md#editing) |
| 6 | **Calendar:** place the saved plan in two weeks, each with its own shopping lines and prep. Place a recipe on a taken slot and try Keep existing, Replace, and Keep both; Undo brings back the replaced meal. | [Library](library.md#calendar-placement) |
| 7 | **Shopping:** lines are combined and grouped by category. Two overlapping plans that both need rice show one rice line. The week picker moves between calendar weeks; each cook date in the week is its own section and shows only what that date needs. Edit a quantity, add an item, check items off; edit the plan; checks and edits stay on lines that still exist. Check and edit Sunday’s rice, rebuild and sign back in. Wednesday’s rice retains its own quantity and check, as in the [cook-day example](shopping.md#checks-edits-and-recalculation). | [Shopping](shopping.md) |
| 8 | **Prep:** check off steps on a cook day, log out and back in; progress is kept. A meal past fridge life is frozen automatically with a thaw step the day before; one that can't be frozen warns with "add a cook day". | [Prep](prep.md) |
| 9 | **Rotation:** a rotation A, A, B lands 7 days ahead; add a plan from a saved plan in one tap; skip a week; turn it off and on; a "New plan from Callie" row shows "draft waiting" until approved; running the daily task twice places each week once. | [Rotation](schedules.md) |
| 10 | **Ownership and limits:** another household's IDs reveal and change nothing; a second AI run while one is running is refused; a free-trial household's 2nd plan is refused, and so is a demo household's 6th plan of the week. | [Accounts](accounts.md#household-ownership), [AI](ai.md#limits) |
| 11 | **Own agent:** connect an MCP client by logging in to Callie, read the week's plan, and change a meal; the change shows in History under the agent's name and Undo restores it. Revoke it in Settings and the next call fails. | [AI](ai.md#mcp-server) |
| 12 | **Deployment:** two app servers behind the load balancer over HTTPS; `/server_info/` shows non-secret config; after a redeploy, accounts, plans, progress, and rotation results are intact. | [Architecture](architecture.md#deployment) |

## Running them

Browser scripts live in `tests/acceptance/`, one file per scenario. Plain `pytest` and CI skip
them. Each test makes its own throwaway accounts (`callie+accept-<time>-<n>@example.com`).

```sh
ACCEPTANCE=1 .venv/bin/pytest tests/acceptance          # local live server, AI_MODEL=test
ACCEPTANCE_STRICT=1 ACCEPTANCE_COSTLY=1 .venv/bin/pytest tests/acceptance \
  --base-url=https://callie-web-704484046063.us-central1.run.app
```

- `ACCEPTANCE_BASE_URL` works in place of `--base-url`. `--headed` shows the browser.
- Locally, tests that need a plan load the `sample_plan` fixture ([rice example](data.md#components))
  and log in as its owner, then place it through the UI. On the live site they onboard and
  generate instead.
- `costly` tests start a real generation or Callie turn on the live site: 24 of them, about one
  generation each, plus a few Callie turns. They skip there unless `ACCEPTANCE_COSTLY=1`, and the
  run ends with how many were skipped. `hosted_only` tests need a real model and skip locally.
- Tests for pages not on main yet are `xfail` with "waits on PR #N" (or the issue, when no PR
  exists) and turn green as those merge. `ACCEPTANCE_STRICT=1` drops the marks, so a failure
  reads as a failure.
- Locally the tests play the worker: they run queued AI jobs and the daily rotation task
  in-process.

## Hosted run

Latest results: [Hosted acceptance](acceptance-hosted.md).

What a script can't do on the live site. `SITE` is
`https://callie-web-704484046063.us-central1.run.app`.

1. **Accounts:** About, join, log out, log in, and the generic reset answer are scripted. The
   emailed reset (with saved work kept) is scripted locally; live, use the team test inbox and
   follow [Check a live reset](deploy.md#check-a-live-reset).
2. **Onboarding:** fully scripted.
3. **Generate:** scripted. The allergy and equipment check uses the app's own warnings (allergen
   tags, owned equipment), so it runs locally only; on the live site, open the saved plan and
   confirm it shows no diet or equipment warning. Shared components are checked against the
   saved plan's batches locally; on the live site, confirm a "Shared:" line when the plan reuses
   a component. Each dish's servings show on the preview's Prep tab.
4. **Math:** scripted. Locally it checks the raw rice on the list equals what the one rice batch
   needs (330 g) and that the batch feeds two meals. Live it checks one rice line and that the
   rice prep step says "Feeds 2 meals" or more.
5. **Edit:** manual eaters, Undo, History, and the exclusion badge are scripted. The Callie
   steps ("make Tuesday vegetarian", "undo that", removing a dated plan) run only on the live site
   and need a real model there. They check Tuesday's meals, not the reply.
6. **Calendar:** scripted.
7. **Shopping:** scripted. The cook-day example uses two Sundays a week apart: checking and editing
   one Sunday's rice leaves the other Sunday's at its own amount, unchecked.
8. **Prep:** scripted.
9. **Rotation:** the daily task's "places each week once, 7 days ahead" is scripted locally. Live,
   run it twice; the second run prints `0`:

   ```sh
   scripts/prod-manage.sh shell -c "from rotation.services.placement import place_rotation_weeks as p; print(len(p()))"
   ```

   The "New plan from Callie" row needs a day for its draft: after the task runs, open
   `SITE/rotation/` and confirm "Draft waiting" until you approve it.
10. **Ownership and limits:** scripted. Hosted, the trial check spends 1 real generation. The
    6th-plan check runs locally only: it needs a demo household and 5 generations.
11. **Own agent:** the scripts register a client, approve it on the Connect agent page, change a
    meal over MCP, check History and Undo, and check a revoked token is refused, including
    Revoke in Settings. With a real client:

    ```sh
    claude mcp add --transport http callie SITE/mcp
    ```

    Log in when it asks, ask it to read this week's plan, then to change one meal's servings.
    Open the plan's History: the change shows under the agent's name, and Undo restores it.
    Revoke the agent in `SITE/settings/`; the next call fails with 401.
12. **Deployment:** `/server_info/` and HTTPS are scripted. The two-instance check reads
    `instance` from `/server_info/` over up to 40 fresh connections and passes once it sees two
    different names (#167). If it fails, check by hand that `minScale` is 2:

    ```sh
    CLOUDSDK_ACTIVE_CONFIG_NAME=csci565 gcloud run services describe callie-web \
      --region=us-central1 --format='value(spec.template.metadata.annotations)' | grep -o 'minScale[^;]*'
    ```

    Before a redeploy, make an account, place a plan, check two prep steps and a shopping line,
    and add a rotation row. After `scripts/deploy.sh`, log in and confirm all of it is still
    there.

AI provider comparison uses its own fixture set: [AI](ai.md#provider-evaluation).
Course submission checks: [Assignment](assignment.md#final-deliverables).
