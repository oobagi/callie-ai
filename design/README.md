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

## Pen-only variable names

A few variables are named differently in the pen file than in the tokens: `space-row` is
`spacing.row`, `page-gutter` and `page-gutter-narrow` are `layout.desktopGutter` and
`desktopGutterNarrow` (the narrow page column centered at 1440), `page-bottom` is
`layout.pageBottom` (room for the Ask Callie bar), `static-white` is `colors.static.white`, and
`text-overline` is `typography.overline`.
