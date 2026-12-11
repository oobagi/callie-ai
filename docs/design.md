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
- Signed-in desktop pages use the left Sidebar (88 px): logo, Planner, Shopping, Recipes,
  Rotation, Nutrition, and the account avatar at the bottom. The current section gets the green
  pill. Signed-out pages keep the top Navbar.
- A sticky footer reserves its own height below the content, plus the `screen` spacing tokens;
  an optional fade softens the transition.
- Onboarding headings: title1, centered. Supporting copy: body in secondary text color.
- Preserve the type hierarchy when labels wrap or text is enlarged.

## Components

Dimensions are in the tokens. Rules not captured there:

- Button variants share geometry. Primary: green fill. Secondary: surface fill with a 1 px
  border. Ghost: transparent with a readable accent label.
- Icon-only buttons are square at the button height (62/48/40 for lg/md/sm).
- Padding is even: 16 px (`space-lg`) on every side for inputs, rows, cards, banners, bubbles,
  and buttons. Labels, hints, and errors indent 16 px to line up with the text. Only pill-shaped
  chips, badges, and bars keep extra side padding so text clears the rounded ends; page margins
  and the calendar's narrow day columns are layout, not component padding.
- Calendars dim past days: the date in tertiary text and that day's meals at 50% opacity (on the
  phone week strip, the day's mark at 50%). They stay tappable.
- Ask Callie lives in one place: the dock at the bottom of every signed-in screen, on phone and
  desktop. No Callie buttons in page headers and no sticky bottom action bars on phones; page
  actions sit in the page under its header, and form buttons sit at the end of the form.
- The Callie mascot comes in four sizes only: 32 px inline (chat), 40 px in the Ask Callie dock
  and logos, 64 px next to a speech bubble, 160 x 136 px as an illustration (generating and
  onboarding only; empty and error states use an icon).
- Phone and desktop have the same content and abilities on every page; only the layout differs.
- Popups use three shared components: Dialog (desktop, centered over a scrim), Sheet (phone, from
  the bottom), and Menu (desktop popover; on phones its items go in a Sheet).
- Footnotes (a plain note under a section, like "Uses 1 plan. You'll have 2 of 5 left this week." or
  a data source) use the footnote style: `$text-footnote`, `$leading-footnote`, regular weight,
  `$text-secondary`, full sentences ending in a period, inset to line up with the text inside the
  card above (`$space-lg`). Caption size is only for overlines, field helper text, and field errors.
- Sections (any titled group on a page: You'll need, Storage, At a glance, Equipment, settings
  groups, and so on) use the Section Header above a card, styled like the Saved plans page
  header at a smaller size: a bold title in `$text-primary` with an optional one-line summary
  under it in footnote size, `$text-secondary` ("You have all 3"), and an optional action on the
  right (like the page header's buttons), aligned to the bottom of the title. The card below holds only the content (`$surface`, 1 px `$border`, `$radius-xl`, 16 px
  padding). No uppercase overline titles and no titles inside the card. Spacing: 2 px from title to
  summary, 12 px from the header to its card, 24 px between sections on the
  phone, 32 px on desktop. The title is `$text-title-2` bold so it reads clearly above the
  17 px row text. A summary says something
  the card doesn't already show ("You have all 3", a date), never a bare count like "3 items".
  Rows inside a section keep their dividers.
- Empty and error states are centered vertically in the space between the page header and the
  Ask Callie bar (or the bottom of the page when there's no bar), never pinned to the top: a small
  gray icon in a 48 px circle (no mascot), a short callout-size title, one subhead-size sentence on
  what happened and what's safe, then compact 36 px buttons side by side (never full width). Every one is on the States
  page of the design file.
- Toolbar controls stay compact: search fields and filter chips are 36 px tall, segmented tabs
  44 px. Don't stretch them to 16 px top and bottom.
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
| Clash (red) | A meal breaks a diet or allergen rule, or goes on slots that already have meals. | Calendar meals and plan placement; opening it shows the fix. |
| Draft (yellow) | A plan Callie made that isn't approved yet. | Saved plans and the planner header. |
| Draft waiting (yellow) | Callie made next week's draft for the rotation and it needs your OK before it goes in your planner. | Rotation and the planner. |
| Failed (red) | The rotation couldn't make this week's plan; retry or pick one. | Rotation. |
| In planner (green) | The saved plan is in your planner for specific dates. | Saved plans. |
| Dated (green) | The plan was made for specific dates. | Saved plans. |
| Skipped (gray) | This week is skipped in the rotation, so nothing lands. | Rotation. |
| Saved (gray) | It's in the library. | Meal cards and recipes. |

## Motion

Values are in `motion` in [design-tokens.json](design-tokens.json). Motion explains where
things come from and what changed; nothing is decorative.

- **No animation library.** CSS transitions and keyframes, htmx swap classes (`htmx-added`,
  `htmx-settling`), and the View Transitions API through htmx's `transition:true` (baseline in
  current Chrome, Safari, and Firefox; htmx falls back to a plain swap elsewhere). Only animate
  `transform` and `opacity`.
- **Callie panel.** Opens with a slide and fade from its side (`panel`). Minimizing shrinks it
  into the Ask Callie bar, and moving it slides it to the other side, both as view transitions so
  the eye follows it.
- **Turn progress.** Each step fades and rises in as it lands (`enter`), with a spinner on the
  step in progress; the reply and any confirm card follow the same way.
- **Live changes.** Page items a turn changed (meal cards, list items, recipe lines) get a
  `primaryMuted` tint that fades out (`highlight`), so you can see what Callie touched.
- **Minimized bar.** Spinner while a turn runs; a dot when a reply is waiting.
- **Reduced motion.** With `prefers-reduced-motion`, no slides or scaling: the panel and content
  appear in place, the spinner stays (slowed), and the change tint appears and disappears without
  a fade.

## Interaction and accessibility

- Keep one prominent next action. Footer controls never cover choices or validation messages.
- Radio groups for one choice, checkboxes for several, always with visible labels.
- Every control has keyboard focus, hover, pressed, selected, loading, error, and disabled states.
- Press feedback is restrained (selection rows scale slightly; nothing rotates). Honor
  reduced-motion preferences.
- Check readable color pairs in both themes, enlarged text, narrow layouts, and long labels. Content and
  actions stay available at every supported width.
