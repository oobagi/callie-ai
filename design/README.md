# Design file

The Callie AI design lives in [Penpot](https://design.penpot.app/#/workspace?team-id=5b5434ad-cdfe-80c3-8009-0dee48e7c116&file-id=7d5e2cb5-c062-80eb-8009-0f50126c0091) (file "Callie" in the Callie team). Images the
app uses live in `assets/` (mascot, equipment icons) and `research/` (reference screenshots).

Agents read the file through the Penpot MCP server (`https://design.penpot.app/mcp/stream`) and
never edit it.

## Pages

1. Foundations: colors, type, spacing, radius, mascot states.
2. Components: the shared component library, light and dark, plus mobile parts.
3. Mobile app: every app screen, each dark copy right below its light screen.
4. Desktop app: every app screen, with landing, sign up and log in further down.
5. States: every empty and error state.
6. Popups: every dialog, sheet, and menu.
7. Settings: every settings and account screen.
8. App map.
9. Research: competitor teardowns. Reference only.

## Conventions

- Edit the light screen. Each `· Dark` screen is a component copy of its light screen with dark
  colors, so layout changes flow to it on their own. Override on the dark copy only for
  dark-only changes.
- Use tokens, not raw values. The Tokens panel has sets `base` (spacing, radius, type),
  `light` and `dark` (theme colors, switched by the Light/Dark theme), and `screens`, which holds
  `dark.*` colors that the dark screens use so they stay dark whichever theme is active. Names
  match [`docs/design-tokens.json`](../docs/design-tokens.json): `text-*`, `leading-*`,
  `weight-*`, `space-*`, `radius-*`.
- Build screens from the components on the Components page (Assets panel) instead of copying
  layers.

## Token names that differ from `design-tokens.json`

`space-row` is `spacing.row`, `page-gutter` and `page-gutter-narrow` are `layout.desktopGutter`
and `desktopGutterNarrow` (the narrow page column centered at 1440), `page-bottom` is
`layout.pageBottom` (room for the Ask Callie bar), `static-white` is `colors.static.white`, and
`text-overline` is `typography.overline`.
