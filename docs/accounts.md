# Accounts and settings

One authenticated owner manages one household and its eater profiles. Profiles have no
credentials of their own.

## Account flows

Accounts use django-allauth (email login, reset, rate limits). `/join/`, `/login/`, and `/logout/`
map to its views so the assignment's page names work.

| Flow | Behavior |
| --- | --- |
| Join | `/join/` opens household onboarding with no account. Its last step, after the review, is the email/password signup with validation ([Onboarding](onboarding.md#flow)). |
| Login | Open the planner. Honor only safe local return paths. |
| Logout | CSRF-protected action that ends the server session; returns to the public landing page. Saved prep and shopping progress stay. |
| Password reset | Included on the live site. Django's expiring, single-use reset tokens, sent by a real email provider chosen in the deployment step ([open items](decisions.md#open-items)); same generic response for unknown emails. |
| About | Public page describing the service and how meal prep works. |

- Use Django's password validation, hashing, sessions, and CSRF protection.
- Choose the user model and email-uniqueness strategy before the first migration. Normalize
  email consistently and enforce uniqueness in the database, not only in forms.
- Rate-limit repeated login/reset attempts; keep auth errors non-revealing.
- Duplicate form submits must not create duplicate accounts or calendar placements.
- Never expose provider credentials in client code or on account/settings pages.

## Household ownership

Every read and write derives the household from the authenticated owner. Validate every nested
ID (recipe, profile, plan, batch, shopping, rotation) against that household, for server and
AI-assisted actions alike. Another household's ID returns no private details and cannot be used
to build a mixed-ownership draft.

## Settings

Account details, password, household defaults, eater profiles and portion sizes, timezone,
display units, theme, plan, and connected agents. Show current values and clear save
success/failure.

- **Units:** metric or US. Display only; storage stays metric
  ([units](data.md#quantities-and-units)).
- **Theme:** a light/dark toggle ([Design](design.md#look)).
- Changing constraints follows [Onboarding](onboarding.md#saving-and-later-changes).
- A timezone change affects dates from then on; placed meals keep their dates.
- **Plan:** what the Callie plan includes ($20/month sizing), this week's usage (plans left and
  the Callie meter), and the bring-your-own-agent option. No checkout; nobody is charged in the
  first release ([AI](ai.md#two-ways-in)).
- **Connected agents:** each MCP client the user approved, its scope (read, or read and write),
  and when it was last used, with Revoke ([AI](ai.md#mcp-server)).

## Account deletion

- Requires confirmation and recent authentication.
- Callie or a connected agent can start it when asked; it always asks first
  ([AI](ai.md#tools)). In the app the confirm step asks for the password. Over MCP the tool
  doesn't delete or change the login email; it returns the Settings page link, where the user
  confirms with their password.
- Explain the effect on the household, saved plans/recipes, progress, and the rotation.
- Cancel pending jobs, turn the rotation off, revoke sessions and connected agents, then delete household-private records
  per their foreign-key policy. Shared seed recipes stay.
- In-flight work rechecks that its actor and household still exist before saving, so delayed
  jobs cannot recreate deleted data.

Sessions, cookies, logging, and email delivery are configured in [Architecture](architecture.md).
