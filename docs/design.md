# Design rules

How Inspector Watt looks and why. Read this before you change the frontend or draw a mockup.
The tokens live in `frontend/src/app.css`. This file says what they mean and how to use them.

> **Status, 2026-11-29.** The brand direction below was agreed with the user. The code does not use it yet.
> Today `app.css` still has the older GitHub-like palette and 16 font sizes. The switch is planned as its own branch
> (see [Moving the code over](#moving-the-code-over)). Until then, new code uses the existing token names.
> Map them with the table at the end.

## The brand

- **Name:** Inspector Watt, the same as the public repo `mcpijnappel/inspector-watt`.
- **Mark:** a magnifier with a current trace inside (`docs/img/logo.svg`). The ring and handle use the text colour,
  and the trace uses the current colour. The mark stays as it is. Use the same SVG in the top bar and the favicon. Never put it in a box or a badge.
- **Wordmark:** "Inspector Watt" in Space Grotesk 600, next to the mark. On phones the top bar shows only the mark.
- **The idea:** *current is the colour.* The interface is grey and neutral, so the eye goes to the trace first.
  One strong blue accent marks what you can click or have selected. Everything else is a status colour that only shows up when there is a state to show.

## Colour

### 60 / 30 / 10

| Share | What | Tokens |
|---|---|---|
| 60 % | Ground: page and panels | `--bg`, `--panel` |
| 30 % | Ink: text, lines, raised surfaces | `--raised`, `--line`, `--text`, `--muted`, `--faint` |
| 10 % | Signal: measured current and the accent | `--current`, `--accent` |

Status colours (`--rec`, `--ok`, `--warn`, `--firmware`) sit outside the rule. They only appear where there is state:
a dot, a pill, a banner. A screen with nothing going wrong is grey, blue and amber.

### Tokens

There are 13 colours to choose, plus 2 paired colours and 6 category colours. Dark is the default theme, and the app follows the system setting
(`theme.svelte.ts` sets `data-theme` on `<html>`; the user can pin dark or light).

| Token | Means | Where | Dark | Light |
|---|---|---|---|---|
| `--bg` | Page background | Behind everything; inputs | `#0e0e10` | `#f7f7f8` |
| `--panel` | Panels and the top bar | Cards, chart panels, popovers | `#161618` | `#ffffff` |
| `--raised` | Raised surface | Default buttons, active tab or segment, hover | `#202023` | `#efeff1` |
| `--line` | Borders and dividers | Panel edges, table rules; the chart grid is mixed from it | `#2f2f34` | `#dadade` |
| `--text` | Main text and the logo ring | Headings, values | `#f2f2f0` | `#141416` |
| `--muted` | Secondary text | Labels, inactive tabs, chip text | `#a4a4a9` | `#54545b` |
| `--faint` | Least important text | Hints, axis labels, timestamps | `#8e8e94` | `#6b6b72` |
| `--current` | Measured current | The trace and its band, the logo's trace, cycle A in Compare, "uses more" | `#ffb020` | `#b34d00` |
| `--accent` | Something you can click or have selected | Primary button, links, focus ring, selection, log markers, cycle B in Compare, "uses less" | `#4c8dff` | `#1a56f0` |
| `--rec` | Recording, error, offline | REC pill, error text, a red dot | `#ff5f57` | `#c0282a` |
| `--ok` | Connected, on, done | Green dots, "Saved" | `#4cc38a` | `#1a7a4a` |
| `--warn` | Needs attention | Warnings, alerts on the chart, low battery | `#e8c547` | `#856500` |
| `--firmware` | Firmware and flashing | Version tags (`.fw`), the flash banner, USB flashing | `#b08cff` | `#7a4ad1` |

Paired colours, only used together with their partner:

| Token | Used for | Dark | Light |
|---|---|---|---|
| `--on-accent` | Text on an accent fill | `#0b0d12` | `#ffffff` |
| `--rec-strong` | Fill of the Record button (white text) | `#d8352e` | `#c0282a` |

**Category colours** `--cat-1` … `--cat-6` tell things apart: phases and cycle types, bus lanes, rules, chip lanes.
They are never orange, red or blue, so a phase never looks like current, recording or a selection.
Pick them in order, and use `--cat-6` (grey) for "other".

| | 1 | 2 | 3 | 4 | 5 | 6 |
|---|---|---|---|---|---|---|
| Dark | `#4fc3d0` | `#8fd17a` | `#e48ac6` | `#d9c04a` | `#9fb4c8` | `#a4a4a9` |
| Light | `#08808f` | `#3f7d1a` | `#b0398a` | `#7a6a00` | `#56708a` | `#6b6b72` |

### Mixed colours

Soft backgrounds are not separate choices. Mix them from the base colour:

| Use | Mix |
|---|---|
| Soft status background (`ok`, `warn`, `rec`, `firmware`) | base at 12 % (dark), 9 % (light) |
| Current band on the chart | `--current` at 18 % (dark), 14 % (light) |
| Selection and highlighted rows | `--accent` at 16 % (dark), 10 % (light) |
| Chart grid | `--line` at 70 % |
| Phase wash on the chart | the category colour at 12 % (dark), 9 % (light) |

In CSS use `color-mix(in srgb, var(--ok) 12%, transparent)`. Charts read tokens from JavaScript
(`css('--current')`) and give them to a canvas, so the tokens a chart reads must be plain colours. Work out
the mixed ones in `app.css` as `rgba()` values, or mix them in the chart code.

### Rules

- **Never** use a raw hex colour in a component. Add or reuse a token.
- **One meaning per colour.** Amber is only current. Purple is only firmware. Red is recording or something wrong.
  If a new thing needs a colour, take a category colour, not one of these.
- **Do not use colour alone.** A state always also has a word, an icon or a shape: a dot next to "Offline",
  or "REC" in the pill.
- **The trace wins.** Nothing else on a chart is as bright or as thick as the current trace.

## Type

| Role | Font | Notes |
|---|---|---|
| Display | Space Grotesk 600 | The wordmark, page titles, dialog titles. Never body text. |
| Text | Inter 400 / 500 / 600 | Everything else. |
| Numbers | JetBrains Mono 400 / 600 | Values with units, the log, chips, firmware versions, axis labels. Always `tabular-nums`. |

The fonts ship with the app as files. The app runs on a bench PC with no internet, so it must not load fonts from a CDN.

### Scale, 6 steps

| Token | Size | Use |
|---|---|---|
| `--fs-caption` | 11 px | Hints, axis labels, tiny tags |
| `--fs-small` | 12 px | Chips, tables, the log, small buttons, KPI labels |
| `--fs-body` | 13 px | The default: text, buttons, form fields |
| `--fs-heading` | 15 px | Panel titles (`.panel-head h2`), the wordmark |
| `--fs-title` | 18 px | Page and dialog titles (Space Grotesk) |
| `--fs-number` | 22 px | KPI values (mono) |

No sizes between the steps: no 11.5, 12.5 or 13.5. Weights are 400, 500 and 600, with 700 only for the wordmark if needed.
Line height is 1.45 for text and 1.2 for titles and numbers.

## Spacing, corners, shadow

- **Spacing steps:** 4, 8, 12, 16, 24, 32 px. Use `gap` on flex or grid, not margins between siblings.
  Panel padding is 12 × 14 px (head) and 12–16 px (body). The page gutter is 24 px on desktop and 12 px on phones.
- **Corners:**

  | Radius | For |
  |---|---|
  | 4 px | Tags inside text (`.fw`), small swatches |
  | 8 px | Controls: buttons, inputs, `.seg`, tooltips |
  | 10 px | Panels, KPI tiles |
  | 12 px | Popovers and dialogs |
  | 999 px | Pills: `.chip`, the REC pill |

- **Shadow:** only things that float above the page get a shadow: popovers, dialogs, chart tooltips (`--shadow`).
  Panels have a border and no shadow.

## Components

Shared classes live in `app.css`. Use them before you write a new style.

| Class | What | Rules |
|---|---|---|
| `.panel`, `.panel-head` | The main container: `--panel` with a `--line` border, 10 px corners | One title (`h2`, heading size) on the left; actions on the right after a `.spacer` |
| `.btn` | Default button: `--raised` fill, `--line` border, 36 px high (44 px on phones) | Label in sentence case, says what happens ("Start recording", not "OK") |
| `.btn.primary` | The one main action on a panel: `--accent` fill, `--on-accent` text | At most one per panel |
| `.btn.record` | Start recording: `--rec-strong` fill, white text | Only for recording |
| `.btn.ghost` | Low-weight action: no fill | Cancel, close, toolbar icons |
| `.btn.icon` | Square icon button | Needs `aria-label` and `title` |
| `.btn.small` | 30 px high, small text | Inside tables and dense rows; not on phones |
| `.seg` | Segmented switch (Log/Lin, time ranges) | The selected button has `aria-pressed="true"` and a `--raised` fill |
| `.chip` + `.dot` | A pill that shows the state of a device or source | The dot is `ok`, `bad` (rec), `warn`, `flash` (firmware) or grey; the text always says the state too. A `button.chip` opens a menu. |
| `.field`, `.input`, `.input-unit`, `.hint` | Form fields: label on top, input, hint below | Units sit inside the field (`.input-unit`); numbers are mono |
| `.kpi` | A number tile: label, value, sub-line | The value is mono at number size; a current value may use `--current` |
| `.popover` | Floating menu | 12 px corners and `--shadow`; closes on Escape and on a click outside |
| `.fw` | A firmware version tag | `--firmware` on its soft background |

## Icons

- Inline SVG, `viewBox="0 0 24 24"`, `fill="none"`, `stroke="currentColor"`, `stroke-width="2"`, round caps and joins.
- 16 px inside buttons, 12 px inside chips. They take the text colour of their parent, never their own colour.
- Decorative icons get `aria-hidden="true"`. An icon-only button gets an `aria-label`.
- No icon font and no emoji.

## Charts

- **Current trace:** `--current`, 1.5 px line for the average, the min/max band in the current band mix (see Mixed colours).
  Log scale by default, with ticks on whole decades (10 µA, 1 mA, 100 mA).
- **Phases:** a category-colour wash over the chart plus a thin strip along the bottom. Sleep and idle get a grey strip
  (`--faint` at 35 %) and no wash.
- **Markers** (log lines on the chart): 1 px dashed `--accent` line, with the label in a `--raised` box.
- **Selection:** the selection mix with a 1 px `--accent` edge.
- **Alerts:** `--warn`.
- **Compare:** cycle A in `--current`, cycle B in `--accent`. "Uses more" in `--current`, "uses less" in `--accent`.
- **Axis text:** `--faint`, mono, caption size. The grid is the chart grid mix.
- **Tooltips:** `--raised` box, `--line` border, 8 px corners, `--shadow`.

## Layout

- **Desktop:** the top bar, then the page. On Live and Session the log sits to the right of the chart. Wide pages stop at 1680 px.
- **Phone (below 720 px):** one column. The log goes below the chart, the top bar shows only the mark, and chips wrap.
- **Theme:** follow the system dark/light setting. The user can pin dark or light with the theme button. Design every screen in both themes.
- **The Live view is for a quick look.** The value of the app is analysing afterwards, so Session and Compare may be dense, but Live shows a few big things.

## Accessibility

- **Contrast:** text at least 4.5 : 1 on its background, including `--faint` on `--raised`. Large numbers (22 px, 600) and
  chart lines need at least 3 : 1. The token values above meet this in both themes.
- **Touch:** on phones every tap target is at least 44 × 44 px (`@media (pointer: coarse)` raises `.btn`, `.seg button`,
  `button.chip` and nav links).
- **Focus:** a visible 2 px `--accent` outline on `:focus-visible`. Never remove it without a replacement.
- **Motion:** pulsing dots and other animation stop under `prefers-reduced-motion: reduce`.
- **State is never colour only** (see Colour rules).
- Icon-only buttons have `aria-label`. Toggles use `aria-pressed`. The current page in the nav has `aria-current="page"`.

## Wording

- Say **board**, **controller**, **project**, **revision**, **sensor**. Never "DUT".
- Sentence case everywhere: "Start recording", "Battery life". Only names and units keep their capitals: PPK2, UART, USB, mA, µA.
- Short, plain English. Say what happens ("Saved", "Flashing… 42 %"), and say how to fix an error ("PPK2 not found. Plug it in and press Retry.").
- Numbers always come with their unit and a space: `1.84 mA`, `3.70 V`, `41 d`.
- No private firmware or product names in the UI, the docs or screenshots. The repo is public.

## Moving the code over

This is planned as its own branch, after the navigation branch is merged. It is not started yet.

1. **Tokens in `app.css`:** put in the new values. Rename `--panel2` → `--raised`, `--trace` → `--current`, `--flash` → `--firmware`.
   Merge `--cmp-a`/`--more` into `--current`, merge `--cmp-b`/`--less` into `--accent`, and drop `--hl` (use `--sel`).
   Add `--cat-1…6`, the `--fs-*` scale and the radius tokens. Keep the mixed colours (`--trace-fill`, `--sel`, `--*-bg`, `--grid`) as plain `rgba()` so the charts can read them.
2. **One category list:** replace `CHIP_COLORS` (`lib/lanes.ts`), `PALETTE` (`RulesEditor.svelte`) and `COLORS`
   (`CycleTypesEditor.svelte`) with the category tokens. Saved colours in the database stay as they are; only new picks use the new list.
   Move the soak badge off its raw purple.
3. **Fonts:** ship Inter, Space Grotesk and JetBrains Mono as variable font files (the `@fontsource-variable/*` packages) and load them in `main.ts`.
4. **Font sizes:** replace the 16 sizes with the 6 scale tokens, and the 13 radii with the 5 above.
5. **Logo and favicon:** the mark stays. Use the new colours in `docs/img/logo.svg`, the favicon in `index.html` and the
   top bar, and set the wordmark in Space Grotesk.
6. **Touch targets:** add the `pointer: coarse` rule for 44 px.
7. **Check:** both themes on Live, Session, Compare, Projects and Settings, at desktop and phone width, and update the README screenshots.

### Old names to new names

| Today | New |
|---|---|
| `--panel2` | `--raised` |
| `--trace` | `--current` |
| `--trace-fill` | current band mix (keep the name) |
| `--flash`, `--flash-bg` | `--firmware`, `--firmware-bg` |
| `--cmp-a`, `--more` | `--current` |
| `--cmp-b`, `--less` | `--accent` |
| `--hl` | `--sel` |
| `--grid`, `--sel`, `--ok-bg`, `--warn-bg`, `--rec-bg` | mixed colours (keep the names) |
