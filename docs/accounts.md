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
| Logout | CSRF-protected action that ends the server session; returns to the public landing page. Saved pantry, prep, and shopping progress stay. |
| Password reset | Django's expiring, single-use reset tokens; same generic response for unknown emails. |
| About | Public page describing the service and how meal prep works. |

- Use Django's password validation, hashing, sessions, and CSRF protection.
- Choose the user model and email-uniqueness strategy before the first migration. Normalize
  email consistently and enforce uniqueness in the database, not only in forms.
- Rate-limit repeated login/reset attempts; keep auth errors non-revealing.
- Duplicate form submits must not create duplicate accounts, purchase events, or calendar placements.
- Never expose provider credentials in client code or on account/settings pages.

## Household ownership

Every read and write derives the household from the authenticated owner. Validate every nested
ID (recipe, profile, plan, batch, shopping, schedule) against that household, for server and
AI-assisted actions alike. Another household's ID returns no private details and cannot be used
to build a mixed-ownership draft.

## Settings

Account details, password, household defaults, eater profiles, units, timezone, and
system/light/dark appearance. Show current values and clear save success/failure.

- Units and theme change presentation only. Quantities are stored in canonical units, dates in
  the household timezone, and accepted versions independently of display preferences.
- Changing constraints follows the review flow in [Onboarding](onboarding.md#saving-and-later-changes).
- A timezone change previews future calendar occurrences and shows each repeat rule's next
  occurrence. Past cooking and purchase timestamps keep their meaning; accepted meals are never
  silently duplicated or moved.

## Account deletion

- Requires confirmation and recent authentication.
- Explain the effect on the household, saved plans/recipes, pantry, progress, and schedules.
- Cancel pending jobs, disable repeat rules, revoke sessions, then delete household-private
  records per their foreign-key policy. Shared seed recipes stay.
- In-flight work rechecks that its actor and household still exist before saving, so delayed
  jobs cannot recreate deleted data.

Sessions, cookies, logging, and email delivery are configured in [Architecture](architecture.md).
