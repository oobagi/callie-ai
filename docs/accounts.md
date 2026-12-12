# Accounts and settings

An Owner login manages one household and its eater profiles. Other logins can join it as an
Adult or a Child ([Roles](#roles)). Eater profiles have no credentials of their own.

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

## Roles

A login is in one household at a time. The Owner is `Household.owner`; Adults and Children are
`Membership` rows. `accounts.scoping` resolves the household and role on every request.

| Role | Can | Can't |
| --- | --- | --- |
| Owner (one) | Everything below, plus invite, revoke invites, change roles, remove members, connect or revoke agents, delete the household | Transfer ownership (out of scope) or leave |
| Adult | Plans, recipes, shopping, prep, rotation, household settings, Callie chat and AI plans (counted against the household's allowance) | Invite, change roles, remove members, connect agents, delete the household |
| Child | See the plan, recipes, shopping list and prep; check off shopping items and prep steps; their own email, password, and Delete account | Edit anything, Callie chat or AI plans, household settings, the theme |

- Checked on the server in every view, htmx endpoint, AI path, and MCP tool. `get_household`
  needs View for reads and Edit for writes unless the view asks for Check (shopping and prep
  ticks) or Manage (owner-only). Services that recheck the actor in a transaction filter on
  `acting_households`. A denied role gets 403; an MCP agent gets a tool error.
- A connected agent acts with its connecting user's role in that user's current household. Only
  the Owner connects agents.
- Removing a member, a role change, or a revoked invite takes effect on the next request.
- AI limits stay per household: joining never grants or copies an allowance.

### Invites

1. The Owner enters an email and a role (Adult by default) in Settings > Members. Their own
   email must be verified first; until then the page offers allauth's confirm link instead. A
   pending invite for the same address is replaced. A household sends at most 10 invite emails
   a day, and one per address an hour. One address gets at most 3 an hour from all households,
   and one IP sends at most 20 an hour; past that the page says so and sends nothing.
2. The app's normal mail sender sends a link with a random token. Only its SHA-256 is stored.
   It works once, for 7 days, until revoked.
3. The link's page says who invited you, to what, and as what role.
   - A visitor logs in (and comes back) or makes a login for the invited address. That login
     has no household yet, and its email counts as verified, since the link went to it.
   - A signed-in login must have the invited email, verified. Otherwise the page says whose
     invite it is, or sends allauth's confirm link.
   - A login that owns a household joins only by choice: the page says its own household stays
     saved, untouched, while it is away. Leaving or being removed returns it there. If that
     household has other members, they are removed first, so it never runs without its Owner.
     Joining cancels its pending invites, and an invite from an Owner who is away no longer
     works. Its rotation keeps placing weeks meanwhile (scheduled writes act on the household
     itself).
   - A member of another household leaves it first.
4. Join household creates the membership and marks the invite used.

### Leaving and deletion

- Any member can Leave in Settings. The Owner removes members there. Deleting the household
  (the Owner's Delete account) deletes every membership and invite.
- A member who deletes their login removes only the login and membership, and cancels the AI
  runs they started; the shared household and its plans stay. A login left with no household sees "You're not in a household."

## Household ownership

Every read and write derives the household from the signed-in login (its own, or the one it
joined). Validate every nested
ID (recipe, profile, plan, batch, shopping, rotation) against that household, for server and
AI-assisted actions alike. Another household's ID returns no private details and cannot be used
to build a mixed-ownership draft.

## Settings

Account details, password, household defaults, eater profiles and portion sizes, timezone,
display units, theme, plan, members, and connected agents. What shows depends on the role
([Roles](#roles)). Show current values and clear save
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
