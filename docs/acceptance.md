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
| 7 | **Shopping:** lines are combined and grouped by category. Two overlapping plans that both need rice show one rice line. The This week and Next week tabs switch between the next cook days; each shows only what its cook day needs. Edit a quantity, add an item, check items off; edit the plan; checks and edits stay on lines that still exist. Check and edit Sunday’s rice, rebuild and sign back in. Wednesday’s rice retains its own quantity and check, as in the [cook-day example](shopping.md#checks-edits-and-recalculation). | [Shopping](shopping.md) |
| 8 | **Prep:** check off steps on a cook day, log out and back in; progress is kept. A meal past fridge life is frozen automatically with a thaw step the day before; one that can't be frozen warns with "add a cook day". | [Prep](prep.md) |
| 9 | **Rotation:** a rotation A, A, B lands 7 days ahead; add a plan from a saved plan in one tap; skip a week; turn it off and on; a "New plan from Callie" row shows "draft waiting" until approved; running the daily task twice places each week once. | [Rotation](schedules.md) |
| 10 | **Ownership and limits:** another household's IDs reveal and change nothing; a second AI run while one is running is refused, and so is the 6th plan of the week. | [Accounts](accounts.md#household-ownership), [AI](ai.md#limits) |
| 11 | **Own agent:** connect an MCP client by logging in to Callie, read the week's plan, and change a meal; the change shows in History under the agent's name and Undo restores it. Revoke it in Settings and the next call fails. | [AI](ai.md#mcp-server) |
| 12 | **Deployment:** two app servers behind the load balancer over HTTPS; `/server_info/` shows non-secret config; after a redeploy, accounts, plans, progress, and rotation results are intact. | [Architecture](architecture.md#deployment) |

AI provider comparison uses its own fixture set: [AI](ai.md#provider-evaluation).
Course submission checks: [Assignment](assignment.md#final-deliverables).
