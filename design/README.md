# Design file

`callie.pen` is the Callie AI design, opened with [pen.dev](https://pen.dev). Images it uses live
next to it in `assets/` (mascot, equipment icons) and `research/` (reference screenshots), so keep the folder
together. One person edits at a time; commit the file when you finish a session.

## Layout

The canvas is one board, split into numbered sections from top to bottom:

1. Brand and foundations: colors, type, spacing, radius, mascot states.
2. Components: the shared component library, light and dark, plus mobile parts.
3. Onboarding: mobile and desktop, light row above the dark row.
4. Mobile app: every app screen, light row above the dark row.
5. Widgets: page-level building blocks, light and dark.
6. Desktop app: every app screen, light row above the dark row.
7. Research: competitor teardowns. Reference only.

## Conventions

- Edit the light screen. Each `· Dark` screen is a live copy of its light screen with the dark
  theme applied, so it updates on its own. Override on the dark copy only for dark-only changes.
- Use variables, not raw values. Colors, spacing, radius, type size, weight, and line height all
  have variables that match [`docs/design-tokens.json`](../docs/design-tokens.json):
  `text-*`, `leading-*`, `weight-*`, `space-*`, `radius-*`.
- Build screens from the components in section 2 instead of copying layers.

## Values not yet in design-tokens.json

The design uses these; add them to the tokens or design them out:

- `space-xxs` (2px): gap between a title and its subtitle.
- `space-row` (20px): horizontal inset of rows and list items inside cards.
- `radius-sm` (4px) and `radius-md` (8px): small tags and bars. The tokens file dropped them;
  `radius-xxl` (30px) is unused and can go.
- `page-gutter-narrow` (360), `page-bottom` (128), `shadow-md`, `static-white`, and
  `static-white-muted`.
- Type sizes off the scale: 9 to 11px all-caps labels on calendars and the landing page, and
  56/64px display numbers on Landing and Nutrition.
