# Design rules

How Inspector Watt looks and why. Read this before you change the frontend or draw a mockup.
The tokens live in `frontend/src/app.css`. This file says what they mean and how to use them.

> **Status.** The brand below was agreed on 2026-11-29 and is in `app.css` since issue #62. Token names in CSS:
> colours as listed, type sizes `--fs-*`, corners `--r-*`, fonts `--font`, `--display`, `--mono`.

## The brand

- **Name:** Inspector Watt, the same as the public repo `mcpijnappel/inspector-watt`.
- **Mark:** a magnifier with a current trace inside (`docs/img/logo.svg`). The ring and handle use the text colour,
  and the trace uses the current colour. The mark stays as it is. Use the same SVG in the menu and the favicon. Never put it in a box or a badge.
- **Wordmark:** "Inspector Watt" in Space Grotesk 600, next to the mark, where the brand introduces itself (README, the brand page). In the app the menu shows only the mark.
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

There are 15 colours to choose, plus 2 paired colours and 6 category colours. Dark is the default theme, and the app follows the system setting
(`theme.svelte.ts` sets `data-theme` on `<html>`; the user can pin dark or light).

| Token | Means | Where | Dark | Light |
|---|---|---|---|---|
| `--bg` | Page background | Behind everything; inputs | `#0e0e10` | `#f7f7f8` |
| `--panel` | Panels and the frame | Cards, chart panels, popovers; the menu, the second column, the top row | `#161618` | `#ffffff` |
| `--raised` | Raised surface | Default buttons, active tab or segment, hover | `#202023` | `#efeff1` |
| `--line` | Borders and dividers | Panel edges, table rules; the chart grid is mixed from it | `#2f2f34` | `#dadade` |
| `--text` | Main text and the logo ring | Headings, values | `#f2f2f0` | `#141416` |
| `--muted` | Secondary text | Labels, inactive tabs, chip text | `#a4a4a9` | `#54545b` |
| `--faint` | Least important text | Hints, axis labels, timestamps | `#8e8e94` | `#6b6b72` |
| `--current` | Measured current | The trace and its band, the logo's trace, cycle A in Compare, "uses more" | `#ffb020` | `#b34d00` |
| `--current-low` | The trace at 3 µA and below | Only the trace on a chart (see Charts) | `#d98200` | `#c96600` |
| `--current-high` | The trace at 200 mA and above | Only the trace on a chart (see Charts) | `#fff3d2` | `#702b00` |
| `--accent` | Something you can click or have selected | Primary button, links, focus ring, selection, the selected log line, cycle B in Compare, "uses less" | `#4c8dff` | `#1a56f0` |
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
| Light | `#067784` | `#3f7d1a` | `#b0398a` | `#7a6a00` | `#56708a` | `#6b6b72` |

### Mixed colours

Soft backgrounds are not separate choices: they are the base colour mixed down. In `app.css` they are written out as
`rgba()` tokens (`--rec-bg`, `--ok-bg`, `--warn-bg`, `--firmware-bg`, `--current-band`, `--sel`, `--grid`, plus
`--backdrop` behind dialogs and `--shadow`):

| Use | Mix |
|---|---|
| Soft status background (`ok`, `warn`, `rec`, `firmware`) | base at 12 % (dark), 9 % (light) |
| Current band on the chart | `--current` at 18 % (dark), 14 % (light) |
| Selection and highlighted rows | `--accent` at 16 % (dark), 10 % (light) |
| Chart grid | `--line` at 70 % |
| Phase wash on the chart | the category colour at 12 % (dark), 9 % (light) |
| A phase's block on the Overview | the category colour at 24 % (dark), 20 % (light) in `--panel` (`--block-mix`) |

Charts read tokens from JavaScript (`css('--current')`) and give them to a canvas, so every token must be a plain
colour, never `color-mix()` or `var()`. In component CSS a one-off soft background may use
`color-mix(in srgb, var(--cat-1) 12%, transparent)`.

**Category colours in code:** `lib/palette.ts`. `catColor(i)` gives the current theme's colour (for canvases; it follows
theme changes), and `otherColor()` gives the grey. A colour that is *saved* (a phase rule's colour) can't follow the
theme, so new rules get one of `SAVED_COLORS`, the light theme's category colours, which read on both themes.
Colours saved before stay as they are.

### Rules

- **Never** use a raw hex colour in a component. Add or reuse a token.
- **One meaning per colour.** Amber is only current. Purple is only firmware. Red is recording or something wrong.
  If a new thing needs a colour, take a category colour, not one of these.
- **Do not use colour alone.** A state always also has a word, an icon or a shape: a dot next to "Offline",
  or "REC" in the pill.
- **No coloured side stripes.** No coloured border-left (or any accent rail) on a note, card or banner. Say the
  state with words, an icon or a pill; a note that only needs setting apart is a plain `--raised` box or a line.
- **The trace wins.** Nothing else on a chart is as bright or as thick as the current trace.

## Type

| Role | Font | Notes |
|---|---|---|
| Display | Space Grotesk 600, 700 | The wordmark, page and dialog titles; on the Overview the days, the blocks and the section titles. Never body text. |
| Text | Inter 400 / 500 / 600 | Everything else. |
| Numbers | JetBrains Mono 400 / 600 | Values with units, the log, chips, firmware versions, axis labels. Always `tabular-nums`. |

The fonts ship with the app as files. The app runs on a bench PC with no internet, so it must not load fonts from a CDN.

### Scale, 6 steps and the large ones

| Token | Size | Use |
|---|---|---|
| `--fs-caption` | 11 px | Hints, axis labels, tiny tags |
| `--fs-small` | 12 px | Chips, tables, the log, small buttons, KPI labels |
| `--fs-body` | 13 px | The default: text, buttons, form fields |
| `--fs-heading` | 15 px | Panel titles (`.panel-head h2`), the wordmark |
| `--fs-title` | 18 px | Page and dialog titles, and section titles on the Overview (Space Grotesk) |
| `--fs-number` | 22 px | KPI values (mono); the percentage in a small block and the what-if cards (Space Grotesk) |
| `--fs-lead` | 38 px, 24 px on a phone | Only the Overview: the line under the days ("days on a charge") |
| `--fs-block`, `--fs-block-small` | 52 px; 30 px where that doesn't fit and on a phone | Only the Overview: a phase's name and percentage in a large block |
| `--fs-days` | 212 px, 124 px on a phone | Only the Overview: the days. They shrink with their column |

The large sizes are Space Grotesk, 600 for the words and 700 for the days. One number per page is this large. Everywhere
else the six steps are enough.

No sizes between the steps: no 11.5, 12.5 or 13.5. Weights are 400, 500 and 600, with 700 only for the days and the wordmark.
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
| `.popover` | Floating menu | 12 px corners and `--shadow`; always with `use:place` (`lib/place.ts`), which keeps it inside the window; closes on Escape and on a click outside |
| `.fw` | A firmware version tag | `--firmware` on its soft background |

## Icons

- Inline SVG, `viewBox="0 0 24 24"`, `fill="none"`, `stroke="currentColor"`, `stroke-width="2"`, round caps and joins.
- 16 px inside buttons, 12 px inside chips. They take the text colour of their parent, never their own colour.
- Decorative icons get `aria-hidden="true"`. An icon-only button gets an `aria-label`.
- No icon font and no emoji.

## Charts

- **Current trace:** a 1.5 px line for the average, the min/max band in the current band mix (see Mixed colours).
  The line runs from `--current-low` through `--current` to `--current-high` as the current rises, in even steps per
  decade from 3 µA to 200 mA. The range is fixed, so one colour means the same current on every chart and scale.
  Log scale by default, with ticks on whole decades (10 µA, 1 mA, 100 mA).
- **Glow:** the trace glows softly, with a fill under it that fades out downwards. The glow is a few wide, faint strokes
  behind everything else on the chart (`lib/glow.ts`), never a canvas blur: Live redraws many times a second. A small
  step in sleep current must stay readable in it. Only a current trace glows.
- **Magnifier:** pointing at the current line on Session or Live shows a round glass like the one in the logo, with the
  line 3 times larger in both directions (`lib/lens.ts`, `Magnifier.svelte`). Not on Compare or the whole-session strip.
  - Radius 74 px (84 px under a finger), a 5 px ring and a 10 px handle in `--text`, the handle with an edge in `--bg`.
    Inside: `--panel`, the line at 2.6 px with its glow, the min/max band at 28 %, and a thin `--line` line at the moment
    itself. The line's own value there is always in the middle, whatever height the pointer is at. A selection and the
    selected log line show in it too, nothing else.
  - A pill on top of the ring gives the current and the time: `--bg` letters on `--text`, mono, small size.
  - It shows real samples, about one per pixel, and the chart's own points until those are in. Where less was kept, a
    small label on the ring says so ("Only 10 ms averages"). Missing data stays a gap ("No data").
  - It stays inside the chart. At its sides the glass stops, and a thin `--muted` line on the chart marks the moment.
    By touch: hold a finger on the line, and the glass sits 44 px above it, over what's above the chart if it has to.
    Up and down still scrolls the page.
  - It only shows while someone points: never parked on the line. The Magnifier button switches it, and it starts on.
  - On Live the chart holds still under it and says so; the numbers and the log go on.
- **Whole session:** the overview draws its line along the peaks (1 px), because the average hides short wakes.
- **Phases:** a category-colour wash over the chart plus a thin strip along the bottom. Sleep and idle get a grey strip
  (`--faint` at 35 %) and no wash.
- **Markers** (log lines on the chart): a 1 px `--faint` line from the trace down, `--warn` for a warning and `--rec` for an
  error. Where they'd run together they're short marks along the bottom. Only the selected line is `--accent`, 2 px, over
  the whole height, with its label in a `--raised` box. The magnifier's glass goes over it.
- **Log under the line** (`LogAxis.svelte`, `lib/logrows.ts`): on Session and Live each log line stands at its own moment on
  the chart's time axis. "Log as a list" next to Log / Lin brings the list back; the browser remembers it. The list is
  where every line can be read, searched and copied.
  - A few lines in view: a row each, with a dot, its text and time, and a thin line up to the trace. The text goes on the
    side of the dot where it fits.
  - More than 12 (4 for each other log): the telling ones have a row, the rest are ticks on a last row, "+ 46 more", which
    opens them all. Telling: errors and warnings, a line that starts a phase, the first of a wake, the first after a silence.
  - When lines come back wake after wake, the ones that say the same share a row, with a dot each and `#` where their numbers
    differ. Errors and warnings are on top, as triangles. A dashed ring: it didn't come in that wake.
  - Between the chart and the rows: the time axis and the chip lanes. More than one log: a small heading above each.
  - In a session shared rows have their names in front of the chart, in 34 % of the width (160 to 262 px). On Live the chart
    never changes width: the name is next to the newest dot, and a row keeps its place while others come and go.
  - Rows are 24 px, 36 px for touch. Every name is a button; left and right arrow go along the dots of its row.
  - On a phone it's always the list. While a finger holds the chart, the "Closest log lines" stand right under it
    and the legend, filters and Bus panel step aside.
- **Selection:** the selection mix with a 1 px `--accent` edge.
- **Alerts:** `--warn`.
- **Findings on the line** (`FindingPins.svelte`, `lib/findings.ts`): each finding has a number in a ring, the same in the
  list, above the chart and in the blocks on the Overview. Above the chart it stands at its moment; where they'd overlap they
  move aside. Their row is always there, also when it's empty, so the chart doesn't move.
  - The picked one is filled with the accent, and its piece gets the selection mix (one moment: a 2 px `--accent` line).
  - While a finding is being written, a drag over the chart picks its piece, also with a finger. "Use what's in view"
    does it without dragging.
- **Compare:** cycle A in `--current`, cycle B in `--accent`. "Uses more" in `--current`, "uses less" in `--accent`.
  Both glow in that one plain colour, without the lighter peaks and the fill, so A and B can't be mixed up.
- **Axis text:** `--faint`, mono, caption size. The grid is the chart grid mix.
- **Tooltips:** `--raised` box, `--line` border, 8 px corners, `--shadow`.

## Layout

The frame is three parts side by side: the **menu**, the **second column**, and the page. There is no bar across the top.

- **Menu** (`components/frame/Menu.svelte`): 78 px, icons with their word, always there. The project's five tabs; at the bottom
  Library, Settings and More (theme, system health, restart, shut down). The tab you're on is filled with the accent. Outside a
  project the tabs lead to the one opened last.
- **Second column** (`Column.svelte`): 252 px, from 1400 px on. The project's name on top (switching project and revision is behind
  it). Next to a session it holds the project's sessions, with REC above them and the bench and its warnings at the bottom.
  On Live it holds the controls in blocks: Board power, Recording, View, Bench. « folds it, and the browser remembers that.
  - Below 1400 px, or folded: a Sessions button brings the list back, over the page when there's no room next to it. Live has its
    controls in a strip above the chart.
  - Every other page has no column: the width is for the page.
- **Top row** (`TopRow.svelte`): only where there's no column. The project's name, REC with Stop, the bench and its warnings.
  It stays in sight while the page scrolls.
- **Always in sight:** while something records, REC with its time and Stop, on every page. Warnings (computer, backups, an
  instrument that needs you, an agent in control) are chips, never hidden behind a menu.
- **What you can do with a session** is in More next to its title. What isn't possible now is grey and says why.
- **Phone (720 px and below):** the menu's five tabs are a bar at the bottom. On top the mark, the page's or session's name and REC
  stay; a second row with the bench chip, ⋯ (Library, Settings and the rest of More) and the warnings scrolls away. One column:
  the log goes below the chart, and chips wrap.
- **Overview** (`components/project/OverviewTab.svelte`, `lib/days.ts`): results first, then the tools. On the page itself, without
  panels; only the bench and the setup are panels. The project's name is in the top row, not again on the page.
  - **The days** at the left: the number, "days on a charge", and what it's from (battery, average, session, wakes). Under 2 days
    they're hours, from 1000 days years, at most "10+ years". No battery: the average current takes that place.
  - **Blocks** at the right: one per phase, its area is its share of the charge. The biggest takes the left side, or the top on
    a phone. 4 px between them, 6 px corners. Each has its piece of the current line with the glow, all on one linear scale from
    zero, so a low one is low. A name only goes in where it fits; the rest are named under the blocks.
  - **If it wakes every:** as measured and two longer times, as cards. They change the days and the blocks. Only for a board that
    sleeps: its lowest phase uses at most a third of the others' average.
  - Then a row with the bench and the setup, and three columns: firmware, latest sessions, controllers with the notes. Below
    1320 px the sessions take the whole width, and on a phone everything is one column.
  - **While it loads** the page already has its final height: a hidden stand-in with the same layout and text of the usual length
    (`standIn`) stands under the headline and the blocks, so nothing below moves when the numbers arrive. "Loading…" (`.loading`) fades
    in after 0.4 s, so a fast answer shows no flash. Nothing is said about sessions, versions or controllers before it's known. If the
    call fails, the error and *Try again* stand there.
  - **A session without sleep** counts only when there's no other. Then a line in `--text` under the number says the board never
    slept (or in only 1 of 20 wakes).
  - **Firmware bars** are grey, the version the days are from in `--text`. A version without a session with sleep says so in the
    place of its bar ("#12 never slept"), so it isn't compared. What isn't there says in words what to do; no empty places.
- **Findings** (`FindingsPanel.svelte`): what stands out in a session, one sentence each with what was measured in bold and the
  details in small grey text under it. They say what was measured, never why.
  - **From the app:** unexpected resets, the phase that takes the most charge, errors and warnings that came three times or more
    (the three most frequent; the rest are counted), and a sleep current that differs 10 % and 1 µA or more from the same board's
    session before it. They follow the phase rules, so they're worked out each time and never stored.
  - **From people:** a piece of the line and a sentence. What was measured there is kept with it. Only people add, change, delete
    and hide; an agent can read them.
  - **Order:** people's own, then resets, the phase, warnings, sleep. One that isn't useful can be hidden in that session;
    "1 hidden" brings it back.
  - **On the Session page** they're next to the chart. With less than 976 px beside the menu and column, or with the log as a list, they're under it, in two
    columns where that fits. Picking one goes to its moment; one that came more often has ‹ › to step through. Under them the
    **events** as a short table, whose rows open into the lists.
  - **On the Overview** the number is in the block of its phase, and at most four sentences are under the blocks. **In the
    sessions list** the first one is a small line under the name, and the search finds it.
  - A list or an Overview never waits for them: what comes below them on the Session page is hidden until they're known, and
    the stand-in on the Overview has room for them.
- On Live and Session the log is under the line, over the width of the chart. As a list it sits to the right of the chart when
  it fits, else below it. Wide pages stop at 1680 px.
- **Sticky things** in a page start below `--topbar-h` (0 without a top row) and end above `--bottom-h` (0 except on a phone).
- **Popups** (`use:place`) stay inside the window and never go behind the menu.
- **Focus never gets lost:** folding or closing the column puts it on the button that does the opposite. Picking a session in the
  list over the page puts it on the page.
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

## Token names before #62

For older branches and notes: `--panel2` is now `--raised`, `--trace` → `--current`, `--trace-fill` → `--current-band`,
`--flash`/`--flash-bg` → `--firmware`/`--firmware-bg`. `--cmp-a` and `--more` became `--current`, `--cmp-b` and
`--less` became `--accent`, and `--hl` became `--sel`.
