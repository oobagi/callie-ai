# Accounts and settings

One authenticated owner manages one household and its eater profiles. Profiles have no
credentials of their own.

## Account flows

Accounts use django-allauth (email login, reset, rate limits). `/join/`, `/login/`, and `/logout/`
map to its views so the assignment's page names work.

| Flow | Behavior |
| --- | --- |
| Join | Email/password signup with validation, then household onboarding. |
| Login | Resume incomplete setup or open the planner. Honor only safe local return paths. |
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
ID (recipe, profile, plan, batch, shopping, schedule) against that household, for server and
AI-assisted actions alike. Another household's ID returns no private details and cannot be used
to build a mixed-ownership draft.

## Settings

Account details, password, household defaults, eater profiles and portion sizes, timezone,
display units, and theme. Show current values and clear save success/failure.

- **Units:** metric or US. Display only; storage stays metric
  ([units](data.md#quantities-and-units)).
- **Theme:** a light/dark toggle ([Design](design.md#look)).
- Changing constraints follows [Onboarding](onboarding.md#saving-and-later-changes).
- A timezone change affects dates from then on; placed meals keep their dates.

## Account deletion

- Requires confirmation and recent authentication.
- Explain the effect on the household, saved plans/recipes, progress, and schedules.
- Cancel pending jobs, pause schedules, revoke sessions, then delete household-private records
  per their foreign-key policy. Shared seed recipes stay.
- In-flight work rechecks that its actor and household still exist before saving, so delayed
  jobs cannot recreate deleted data.

Sessions, cookies, logging, and email delivery are configured in [Architecture](architecture.md).
