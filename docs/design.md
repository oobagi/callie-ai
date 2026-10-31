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

## Interaction and accessibility

- Keep one prominent next action. Footer controls never cover choices or validation messages.
- Radio groups for one choice, checkboxes for several, always with visible labels.
- Every control has keyboard focus, hover, pressed, selected, loading, error, and disabled states.
- Press feedback is restrained (selection rows scale slightly; nothing rotates). Honor
  reduced-motion preferences.
- Check readable color pairs in both themes, enlarged text, narrow layouts, and long labels. Content and
  actions stay available at every supported width.
