# Design system

All values (light/dark colors, spacing, radii, typography, shadows, component sizes, motion) live
in [design-tokens.json](design-tokens.json). This page holds the rules for using them. Build
shared controls with Django templates, django-bootstrap5, CSS, and JavaScript.

## Look

- Green accent (`#34C759`) on mostly neutral surfaces; rounded selection cards; pill buttons,
  inputs, and chips; generous spacing; system font stack.
- Two themes, light and dark, switched with a toggle in Settings (default: light). They share
  layout and hierarchy.
- Dark label (`onPrimary`) on bright green actions and selected chips.
- Selected choices use a green border/fill plus an explicit selected state.
- Borders show structure; border colors are never text colors. Supporting text stays readable on
  the page and inside controls.
- In dark mode, separate surfaces with borders and contrast rather than shadows.
- Nutrition accents (`macroDefaults`) only where nutrition data applies.

## Sizing and type

- Token values are CSS px. Implement spacing and type in rem so layout follows the user's text size.
- Center a readable onboarding column on desktop.
- A sticky footer reserves its own height below the content, plus the `screen` spacing tokens;
  an optional fade softens the transition.
- Onboarding headings: title1, centered. Supporting copy: body in secondary text color.
- Preserve the type hierarchy when labels wrap or text is enlarged.

## Components

Dimensions are in the tokens. Rules not captured there:

- Button variants share geometry. Primary: green fill. Secondary: surface fill with a 1 px
  border. Ghost: transparent with a readable accent label.
- Icon-only buttons are square at the button height (62/48/40 for lg/md/sm).
- Inputs always have a visible label and an error message slot. Text is start-aligned; center
  only short numeric or onboarding inputs.
- Loading blocks presses and shows a spinner. Disabled styling keeps labels readable.

## Status pills

Pills are status, never buttons, with at most one per row. Yellow means do something soon, red
means something is wrong, green means done, on the calendar, or running, and gray is plain info.

| Pill | Means | Shows up |
| --- | --- | --- |
| Thaw (yellow) | Meal was frozen after cook day; move it to the fridge the night before. | Planner meal rows, added automatically when a meal falls past its batch's fridge life ([Prep](prep.md#storage-guidance)). |
| Freezes Wed (gray) | This portion goes in the freezer that day, right after cooking. | Plan preview and plan pages. |
| Freezes (gray) | The recipe's storage rule allows freezing. | Recipe pages and cards. |
| 25 min (gray) | Total time, active plus hands-off. | Recipe pages and cards. |
| 10 min hands-off (gray) | Time you can walk away while it simmers or bakes. | Recipe pages. |
| 20 min over your limit (yellow) | A cook day runs past the cooking time set in onboarding. | Prep summary. |
| Clash (red) | A meal breaks a diet or allergen rule, or goes on slots that already have meals. | Calendar meals and plan placement; opening it shows the fix. |
| Draft (yellow) | A plan Callie made that isn't approved yet. | Saved plans and the planner header. |
| Draft waiting (yellow) | A schedule made next week's draft and it needs your OK before it goes in your planner. | Schedules and the planner. |
| Failed (red) | A schedule couldn't make this week's plan; retry or pick one. | Schedules. |
| In planner (green) | The saved plan is in your planner for specific dates. | Saved plans. |
| Dated (green) | The plan was made for specific dates. | Saved plans. |
| Skipped (gray) | This week is skipped in a schedule, so nothing is made. | Schedules. |
| Fixed rotation (green) | The schedule cycles through saved plans in order. | Schedule cards. |
| Active (gray) | The schedule is on and runs on its next date. | Schedule cards. |
| Saved (gray) | It's in the library. | Meal cards and recipes. |

## Interaction and accessibility

- Keep one prominent next action. Footer controls never cover choices or validation messages.
- Radio groups for one choice, checkboxes for several, always with visible labels.
- Every control has keyboard focus, hover, pressed, selected, loading, error, and disabled states.
- Press feedback is restrained (selection rows scale slightly; nothing rotates). Honor
  reduced-motion preferences.
- Check readable color pairs in both themes, enlarged text, narrow layouts, and long labels. Content and
  actions stay available at every supported width.
