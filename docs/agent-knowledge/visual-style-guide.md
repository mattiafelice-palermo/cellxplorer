# CellXplorer visual style guide

## Purpose and authority

This is the canonical visual contract for CellXplorer. It applies to every new or modified
frontend surface: pages, analysis tabs, cards, tables, forms, modals, menus, empty states,
notifications, and loading states.

Use this order when visual instructions conflict:

1. an explicit user decision or a design decision marked **locked** in the active spec;
2. this guide;
3. the closest established shared component or neighbouring screen;
4. Mantine defaults.

An implementation spec may override this guide only when it names the exception and explains why.
Do not create a one-off visual language merely because a mockup omits details.

The authoritative implementation anchors are:

- `frontend/src/main.tsx` for the Mantine theme;
- `frontend/src/app.css` for global geometry and theme-safe CSS;
- `frontend/src/App.tsx` for the application shell;
- shared components under `frontend/src/components/`;
- `frontend/src/features/analyses/editor/AnalysisEditor.tsx` for editor composition and
  `frontend/src/features/analyses/editor/plotting/` for plot style and export behavior.

## Visual character

CellXplorer is a scientific desktop tool, not a marketing website. The interface should feel:

- quiet, compact, and information-dense;
- precise rather than decorative;
- consistent enough that repeated workflows become visually predictable;
- restrained in color, using emphasis only for state or action;
- stable while data loads, without flashing or rearranging controls;
- usable in both light and dark chrome at the system-selected UI zoom.

Prefer a small number of clearly grouped controls over large hero elements, oversized cards,
gradients, glass effects, heavy shadows, or decorative animation.

## UI stack and reusable primitives

- Use Mantine components and theme tokens before custom HTML/CSS.
- Use Tabler icons; do not mix icon families.
- Reuse an existing CellXplorer component when the interaction already exists. Important examples
  include plot headers/style panels, `RecognitionProgress`, `ProtocolStructureViewer`,
  `PlaceInFoldersModal`, `FolderTree`, `DestructiveImpactModal`, and shared export controls.
- Keep global CSS exceptional. Component-local layout belongs in props, `style`, or a CSS module.
- Do not add a second design-token system. Mantine spacing, radius, color, and typography tokens
  are the application tokens.

## Color system

### Chrome palette

`frontend/src/main.tsx` selects the application primary color from `APP_BRANDING`:

```ts
createTheme({
  primaryColor: APP_BRANDING.primaryColor, // Stable teal; Beta betaBlue; Alpha alphaPurple
  defaultRadius: "md",
});
```

Use colors by meaning:

| Meaning | Mantine color | Typical use |
|---|---|---|
| Primary / active | current theme primary (`teal`, `betaBlue`, or `alphaPurple`) | Main action, active eye, progress, selected state |
| Semantic success / running | `teal` | Success notification, completed operation, healthy/running state |
| Draft / unsaved attention | `yellow` | Draft plot, update-pending action, non-destructive attention |
| Changed / caution | `orange` | Changed source, caution alert, action needing review |
| Error / destructive / offline | `red` | Errors, destructive actions, failed jobs, unavailable data |
| Neutral / inactive / cached | `gray` or semantic defaults | Secondary metadata, inactive controls, cached status |

Do not assign a new hue to a state when one of these meanings already fits. Never rely on color
alone: pair it with a label, icon, pattern, weight, or disabled state.

Light blue (`ONLINE_ONLY_ICON_COLOR` in `cloudFiles.ts`) marks online-only cloud files, an owner
decision (Spec 129). Information notices in the import dialogs (similar-file notice, import and
source notes, the folder-selection summary) are therefore neutral `gray` with an info icon, never
blue; `frontend/tests/importNoticeColors.test.ts` guards this (Spec 131 F4).

### Theme-safe surface recipes

Use semantic tokens for ordinary chrome:

```tsx
bg="var(--mantine-color-body)"
bg="var(--mantine-color-default)"
borderColor="var(--mantine-color-default-border)"
```

Use these recipes when a numbered tint is needed:

```tsx
// Subtle raised or nested neutral surface
"light-dark(var(--mantine-color-gray-0), var(--mantine-color-dark-6))"

// Selected or active channel-primary surface
"var(--mantine-primary-color-light)"
```

Mantine numbered shades such as `gray.0`, `teal.0`, `--mantine-color-gray-0`, and
`--mantine-color-white` do not switch automatically in dark mode. Never use them alone for a
chrome background.

For text, prefer `c="dimmed"` and Mantine's inherited text color. For borders, prefer
`withBorder` or `--mantine-color-default-border`; do not hardcode pale gray borders that disappear
in dark mode.

Hardcoded hex colors are allowed only when they are persisted plot presentation data, part of an
explicit data-visualization palette, or required by a file/export format. They are not allowed for
ordinary application chrome.

### Plot palette

Plot colors are separate from chrome colors. The default CellXplorer plot palette is owned by
`PLOT_PALETTES.app` in `features/analyses/editor/plotting/plotStyle.ts`:

```text
#12b886, #2E86AB, #E63946, #43AA8B, #F4A261,
#7B2D8E, #588157, #BC4749, #3A0CA3, #FB8500
```

The plot system also provides Pastel, Publication, Presentation, Okabe-Ito, Tableau, Blues,
Viridis, Monochrome, and user-defined palettes. Build traces through `plotPalette`,
`custom_colors`, and the existing style helpers. Do not assign ad hoc series colors inside a new
analysis tab.

Default series appearance has one owner, `plotting/seriesBaseStyle.ts`. Trace builders, the Series
appearance list and fields, previews, sidebar swatches, thumbnails, portable figures and data export
all resolve from it. In Cycles and Time/Capacity a colour belongs to the sample's slot
(`plotting/colorSlots.ts`); C-rate uses the Cell's position among rate-tested Cells; Steps, DCIR and
Chargeability use the line's position. Every position comes from an unfiltered list. Never index a
palette by what is visible, and never call `paletteColorAt` from a tab: hiding one series would
recolour the others, and the editor would show styles the plot does not draw.
`seriesColourBaseline.test.ts` records what each family draws and `seriesColourParity.test.ts` compares
it with the editor. Re-record only for a reviewed change.

Color should identify the same entity consistently within one figure. When color already denotes
cell identity, distinguish another dimension with line dash, marker, or bar pattern rather than a
second unrelated color mapping.

## Typography

Use the existing Mantine font stack and the following hierarchy:

| Role | Preferred treatment |
|---|---|
| Main page heading | `Title order={2}` or `order={3}`, following neighbouring pages |
| Major card/modal heading | `Title order={4}` or `Text fw={700}` |
| Plot title | `Text size="lg" fw={800}` |
| Section/container heading | `Text size="sm" fw={700}` |
| Body and control-adjacent copy | `Text size="sm"` |
| Metadata/helper text | `Text size="xs" c="dimmed"` |
| Compact structural label | `Text size="xs" fw={700} tt="uppercase" c="dimmed"` |
| Dense protocol/index annotation | 10–11 px only where the established viewer already does so |

Use weight and spacing before introducing another text size. Avoid body text below `xs`; 10 px is
reserved for dense structural metadata, never instructions or error messages.

Use sentence case for headings, labels, menu items, and buttons. Preserve scientific
capitalization and units (`DCIR`, `SoC`, `C-rate`, `mAh/g`). Button labels should be short action
phrases such as “Add series”, “Export image”, or “Save plot”.

## Spacing, radius, borders, and elevation

- The global default radius is `md`. Use it for cards, modals, inputs, and ordinary grouped
  surfaces.
- Use `sm`/`xs` radius only for dense inner controls, pills, or plot internals that already use it.
- Prefer `withBorder` for cards and panels. Borders establish hierarchy more often than shadows.
- Keep shadows light and exceptional: popovers, menus, modals, and the segmented-control indicator.
- Standard page padding is Mantine `md`, established by `AppShell.Main`.
- Standard card padding is `sm` or `md`; use `xs` for dense nested cards.
- Standard control/group gaps are `xs` or 6–8 px. Use `sm` between related sections and `md`/`lg`
  only between major page regions.
- Avoid stacking several bordered cards with large padding when a divider or compact group would
  communicate the same hierarchy.

### Resizable table dividers

Use one visible divider per column boundary, aligned between header and body.
When a table/grid already draws its column border, pass `showDivider={false}`
to `ColumnResizeHandle`; its offset decorative border otherwise creates a second
parallel line. Keep the eight-pixel hit area, separator accessibility, keyboard
resizing and pointer capture even when the decorative line is omitted.

For tall horizontally overflowing Cell tables, `StickyTableScrollArea` keeps a
keyboard-accessible synchronized horizontal scrollbar at the visible bottom.
Its theme-colored fade softens overlapping rows. Reserve space at the natural
table end so totals remain readable; do not move the scientific rows into a
second independently scrolling vertical viewport. Pin the Cell Actions header
and cells to the right of that horizontal viewport with opaque theme-aware
backgrounds; preserve selected and hovered row colors behind the buttons.
While content is hidden on the right, fade columns out over about 28 px
before a pinned column, in that cell's own color, instead of cutting them at
its edge (`StickyTableScrollArea` marks the viewport `data-content-hidden-right`).

Replicate-table names and member lists must wrap even unbroken source names within
their column. Clamp long member lists to three lines with the complete list in a
hover/focus tooltip. Reserve at least 320 px for the three text actions, including when
restoring older saved column widths; keep the actions together and allow the
table viewport to scroll horizontally rather than clipping buttons.

## Buttons and icons

### Button sizing matrix

Keep controls in the same row at the same size.

| Context | Button size | Variant | Icon size |
|---|---|---|---|
| Global header utility | `compact-sm` | `subtle` | 14 px |
| Dense row/tree action | `compact-xs` or `compact-sm` | `subtle`/`light` | 12–14 px |
| Analysis plot header/export action | `xs` | usually `default`; primary save uses semantic color | 14 px |
| Standard page or modal action | Mantine default or `sm` | primary filled, secondary `default` | 16 px |
| Icon-only row action | `ActionIcon size="xs"` or `"sm"` | `subtle` | 13–14 px |
| Standalone icon action | default/`sm` ActionIcon | `subtle` | 16–18 px |

Do not introduce `lg` buttons into ordinary workflows. Larger controls are appropriate only for a
true empty-state call to action or accessibility need.

### Button hierarchy

- One primary action per local decision area: filled current channel primary.
- Secondary actions: `variant="default"`.
- Tertiary/navigation utilities: `variant="subtle"`.
- Low-emphasis semantic actions: `variant="light"` with the semantic color.
- Destructive actions: red. Use a filled red button only in the final destructive confirmation;
  routine delete icons remain subtle red.
- Draft/update actions use yellow; new/save actions use the channel primary, matching the analysis
  plot header.
- Split actions use `Button.Group` with identical size/height and a 12–14 px chevron.
- Disabled buttons must remain visible when they teach what action becomes available. Hide an
  action only when it is irrelevant, not merely unavailable.

Every icon-only action needs an `aria-label` and normally a `Tooltip`. Use icons as reinforcement,
not as a replacement for an unfamiliar action label.

## Forms and selectors

- Prefer Mantine `TextInput`, `NumberInput`, `Select`, `MultiSelect`, `Switch`, `Checkbox`, and
  `SegmentedControl`.
- Use normal Mantine input size for standard forms; use `xs` only inside established dense analysis
  sidebars or menus.
- Labels should state the quantity or decision. Put units in the label or input suffix, not in a
  detached paragraph.
- Helper text is `xs` and dimmed. Validation text is explicit and red; do not communicate invalid
  state with a border alone.
- Related controls belong in a bordered section with a `sm`, bold heading. Avoid one card per
  individual field.
- Use `SegmentedControl` only for a short, mutually exclusive choice. Its shared geometry is
  defined in `app.css`; do not override it per screen.
- Dropdowns should show available scientific values where applicable rather than accepting
  arbitrary text.

## Cards, lists, tables, and trees

- A standard card is `Paper withBorder radius="md" p="sm"` or `p="md"`.
- Selection uses the theme-safe teal tint, usually with a stronger text weight or selection icon.
- Hover uses Mantine's semantic hover surface. Do not mutate `event.currentTarget.style` to create
  hover effects; use CSS or declarative state so rerenders cannot erase them.
- Long names must use `minWidth: 0` plus `truncate`, `lineClamp`, or ellipsis. Expose the full value
  with `title` or a tooltip.
- Do not add a horizontal scrollbar to a card merely because a name is long. Horizontal scrolling
  is acceptable for genuinely wide data tables and plot canvases.
- Tables use compact `sm` text, clear column headers, and right alignment for comparable numeric
  values. Avoid decorative zebra striping unless it materially improves a dense table.
- Tree indentation, chevrons, selection, drag target, and action placement should reuse
  `FolderTree` patterns.
- Series lists use the series color/symbol, a truncated name, an explicit visibility control, and
  compact edit/delete actions.

## Page and analysis layout

The application shell is an invariant:

- The action row is 52 px before UI zoom. On a ready Windows desktop add a 46 px
  unscaled caption above it with just the sidebar toggle, drag area and window buttons.
  Fade the caption divider from full strength at the right to transparent on the left.
  Leave the restored window corners to Windows. Tao's undecorated shadow adds a
  non-client top inset on Windows 11 that can expose the native caption color.
  The divider below the action row starts at the sidebar offset and spans the whole window
  when collapsed. In browser mode keep the sidebar toggle in the action row.
- Preserve 46 × 46 px caption hit areas. Only the 36 × 32 px inset highlight
  should change on hover. Keep the 41 px open-analysis strip inclusive of its
  upper inset. The analysis family toolbar uses that exact offset. The active
  Frost tab joins the page with curved corners. In light mode, inset its 2 px
  accent from the corners. Forced colors use a system highlight.
  Transition only the tab fill with `background-color`. Animating the entire
  `background` moves the new underline from the top left to the bottom.
  Check its position on the first selected frame as well as after the fade.
  When testing after changing tabs, measure the visible editor. Retained
  hidden editors still have their own family toolbars in the DOM. Let controls inherit
  visibility when enabled. Setting `visibility: visible` overrides a retained editor's
  hidden ancestor and paints controls over the database. Close portalled menus on deactivation.
- The unzoomed `.cx-page-scroll` main area owns page scrolling below the full header.
  Listen and scroll there. The analysis title, actions and family tabs share one sticky
  header offset by the workspace tabs alone. Adding the app header height again leaves a gap.
  Keep multi-line sample notices below the sticky header so they scroll with the plot.
  Portals that need extra vertical scroll space must extend this viewport. Use
  fixed positioning here. Modal scroll lock positions the body, which can
  otherwise become a zero-height containing block and hide the workspace.
- The power menu stores Iris or Inset independently of light/dark appearance.
  Keep the main viewport anchored at x=0. The shell paints the paper behind it,
  and the clip follows the sidebar offset so sticky controls respect the corners.
  Use the inherited body color on sticky elements to match the paper in both modes.
  Full-width sticky bars can cover a border painted behind the scrollport.
  Paint the outline over it with a pointer-transparent layer and keep the
  paper behind it. Pin the textured shell to the viewport and suppress vertical
  overscroll on the main scrollport and root. Verify with extra wheel input at
  both limits of a long Cells table, including at 150% display scaling. Below
  the xs breakpoint, navigation overlays the page and needs an opaque background.
- Verify theme changes with the production bundle. The default CSS target
  lowered `light-dark()` to Lightning CSS variables that Mantine's runtime
  theme never defines. This can combine two colors into one invalid value
  and turn sticky cells transparent. Keep native `light-dark()` support in
  Vite's CSS target and test computed backgrounds, gradients and scrollbar colors.
- Cell summaries share one pending or visible preview. Arm hover on pointer
  movement only. Scrolling moves rows under a stationary cursor and can trigger
  pointer entry. A portaled preview must let wheel input through to the page.
  Inset uses an explicit info button in the Cell Database. Link the open summary
  to its button and keep Escape and focus dismissal available.
- Use the shared muted `--cx-scroll-thumb` for native scrollbars, Mantine thumbs
  and the sticky table scroll control. Preserve forced colors. Keep Mantine's
  native viewport at `scrollbar-width: none` so its managed thumbs never compete
  with a second set of native arrows.
- navigation width: 255 px before UI zoom. The three main links use 16 px labels and 20 px
  icons. Settings uses a 15 px label and an 18 px icon beside the interface zoom control;
- main content padding: `md`;
- The displayed 100% corresponds to a CSS zoom of 0.9. Use `interfaceScale` from
  `workspaceStyle.ts` for the conversion. The sidebar, keyboard and wheel share one
  remembered percentage. Keep scientific export dimensions independent of UI zoom.
- Mantine modals portal outside App's zoomed surfaces. Their shared `app.css` inner wrapper
  applies `--cellxplorer-ui-zoom` once; viewport dimensions and offsets are divided by that
  factor. Import-shell viewport height must use the same compensation. Do not increase loader
  fonts separately for development or scale the whole document: that would double-scale app
  chrome or make enlarged dialogs exceed the viewport. Verify nested dialogs at 70%, 100%,
  and 160% using Ctrl+-/Ctrl+0/Ctrl++ before changing this geometry.
- Standing explanations belong in compact info buttons beside the relevant heading/control,
  with hover and keyboard-focus help. Keep actionable errors and current status visible.
- SegmentedControl selection backgrounds use the checked label's CSS `::before`,
  not Mantine's measured FloatingIndicator. At 90% UI zoom the latter writes an
  already-scaled viewport width/offset into scaled layout coordinates: a measured
  558.92px label became a 503.02px highlight. Keep selection geometry local to the
  label, including during modal transitions. Channel colors, disabled selection
  and radio keyboard behavior remain Mantine-owned; custom selection shadow/border
  use `--cx-segmented-selected-shadow` / `--cx-segmented-selected-border` on the root.

Pages normally begin with a title/action row, followed by one main work surface. Keep primary
actions at the right side of the title row.

Analysis plots follow the established three-part layout:

- sample/settings sidebar: approximately 330 px;
- central plot card: flexible, minimum width about 520 px and minimum height about 590 px;
- collapsible style panel: approximately 310 px.

Tab-specific analysis logic belongs in a separate component when it would materially grow
`AnalysisEditor.tsx`. Match the neighbouring plot tabs: automatic-identification/settings section,
series and axes, full export header, plot surface, style panel, and saved plots.

Long modal workflows may use `lg`/`xl` or a deliberate rem width. Small confirmation and naming
dialogs should not be oversized. For scrollable workflow modals, keep the decision header/footer
visible with sticky positioning; the user should not need to scroll back to find Save, Done, or
Cancel. Four actions is the practical maximum in one modal footer.

## Plot surfaces and exports

Plot chrome follows the application theme; Plotly paper does not. Plot backgrounds are persisted
presentation settings and default to white so figures and exports remain publication-ready in
both light and dark UI modes.

Use `defaultPlotStyleForTab` in `features/analyses/editor/plotting/plotStyle.ts` for new
analysis plots. Apply the user's preset on top. Keep `DEFAULT_PLOT_STYLE` as the legacy
normalization base for partial styles in saved plots, drafts and imported reports.

- white paper and plot background;
- 2.5 px solid lines;
- markers hidden by default, 5 px when enabled;
- new full-size plots use a 2 px #616161 frame, no grid, zero line or legend by default,
  18 px ticks, 14 px legend text and 20 px axis titles;
- use Plotly automatic margins through `tickLayout` and `plotAxisStyle`. Fixed margins
  alone cause Plotly to reduce the configured title gap, which can overlap wide tick labels.
  Keep the configured gap and measure the rendered text when testing changes;
- legacy normalization retains 12 px ticks and legend text and 14 px axis titles;
- no automatic dark-mode recoloring of traces or paper.

Every analysis plot must use the shared plot-style, axis, export, and filename helpers. The live
plot, thumbnail, image export, portable figure, and CSV/XLSX export must describe the same final
figure and visibility state. A new plot tab is incomplete if only its on-screen Plotly figure
works.

Full-size editor plots and image exports use `legendPlan.ts` and `legendSvg.ts` for wrapping,
placement and keys. Reserve the outside legend once. Use full names without scrollbars or
actions on the figure. Measure the card with `clientWidth` and the family's base layout height.
The bounding rectangle includes app zoom and the rendered height may already include extra
legend space. Applying either again in export changes wrapping or counts the extension twice.
Use the same measured layout for Current view. Preserve explicit Legend settings when the
aspect ratio changes. A tall outside key can extend the live figure and Current view up to
4096 logical px high. Offer review outside the figure for unresolved conflicts. Exact image
sizes require a choice before expansion. Compact previews and standalone HTML retain native
Plotly legends.

PNG transparency belongs to the export copy. Preserve the paper and plot colours on screen
and in vector files. For slide layers, keep each scientific series' identity on all auxiliary
traces, independent of the label and legend visibility. Freeze axes and margins from the whole
figure before rendering any layer. Keep zero-opacity peers for grouped bars or Plotly will
recalculate the category grid, bar widths and positions. See `pngLayers.ts` and the
[Spec 135.1 verification cases](../specs/reviews/135.1-presentation-pngs-and-legends-review.md).

Simple single-axis families (DCIR, C-rate, chargeability, and steps) use
`plotting/plotLayout.ts:simpleCartesianLayout` and pass the final rendered traces into it. This
keeps manual ranges, tick modes, title standoffs, legend placement, dynamic margins, exports, and
saved previews on the same path. Numeric X controls should be hidden when a family deliberately
uses categorical X positions.

### Plot toolbar, navigation and editing

Spec 133 fixes one interaction model for every analysis plot; a new plot family must use it
through the shared modules rather than configure Plotly's mode bar itself.

- **Toolbar** (`plotting/plotToolbar.ts`, `usePlotToolbar.ts`): Zoom, Pan | Zoom in, Zoom out,
  Fit to data, Back to my axis ranges | the family's own buttons. Back to my axis ranges shows
  only when the style sets a manual bound. Export lives in the card's Export menu, not in the
  mode bar. Plotly's own buttons keep Plotly's look; their tooltips are renamed through
  `config.locales` ("Zoom — drag a box", "Pan — or Shift + drag").
- **Navigation** (`plotting/plotNavigation.ts`, `plotNavigationRuntime.ts`): pass
  `ANALYSIS_PLOT_NAVIGATION` to analysis cards (plain wheel zooms where the pointer is: plot
  area both axes, tick band one axis) and `PREVIEW_PLOT_NAVIGATION` to small previews embedded in
  scrolling pages (only Ctrl + wheel zooms; a plain wheel scrolls and shows a short
  "Ctrl + wheel to zoom" hint drawn like a Mantine tooltip). Shift + drag pans in Zoom mode and
  Alt + drag locks the pan to one axis. Plain box zoom stays in the starting panel and
  honors both nonzero dimensions. Escape removes the preview before any ranges change. One relayout per animation frame; never move data less
  smoothly than the pointer.
- **Double-click to edit** (`plotting/plotEditTargets.ts`, `plotEditRuntime.ts`,
  `usePlotEditing.ts`): the title, an axis, the legend, a series or a reference line opens its
  place in the style panel or its editor. Hover draws a 1 px outline at 45% of the primary
  colour; the element being edited keeps a 2 px primary outline until the editor closes. The
  outlines are page overlays: they never enter the figure, a thumbnail or an export. A
  double-click on empty plot area still resets the zoom.
- The app's CSS zoom (`.cellxplorer-scaled-surface`) means Plotly's own pixels and screen pixels
  differ; anything that maps a pointer onto a plot divides by `cssZoomScale`.

### Sample folders in Analysis samples

- The panel header is one row: chevron, "Samples", count badge, a spacer, then the icon-only
  search, order, select-mode and new-folder buttons and the filled "+" (Add samples). The search
  icon opens a field from the spacer to the row's right edge, over the buttons, with a primary
  border, an X and a dimmed "N of M" count. Esc or the X clears and closes it and focus returns to
  the icon; an active query never closes (owner choice over an always-visible faded field). The order button shows a 6 px primary dot when the order is not
  Panel order. (`SamplePanelControls.tsx`)
- Samples starts with the first ten visible entries in display order. A replicate stays together
  as one entry. Closed folders and folder headers use no slots. A partial folder shows the visible
  count and total. Its eye still acts on every member. **+N more** and **Show first 10** change
  only the list length. The header chevron folds the panel and remembers the chosen length.
  Search and bulk selection temporarily lift the limit. Keep the preview out of the analysis
  selection, saved folder state, visibility, plot inputs and export.
- The selection bar is one `nowrap` line: All, Show, Hide, Move to as text-only `compact-xs`
  default buttons that never shrink, then Delete pushed right in light red with its trash icon
  (owner decision, 2026-12-11, over the "no red for removal from a view" rule).
- Folder rows reuse the `FolderTree` vocabulary: chevron, folder icon (open/closed), truncated
  name, a dimmed count badge, then the row's eye and a `IconDots` menu (Rename, Delete folder —
  which keeps its samples). Members are indented under a 1 px default-border rule.
- The folder's eye uses the plain eye when every member is shown, `IconEyeOff` when every member
  is hidden, and a gray eye for a mixed folder; its label says what a click does.
- Drop indicators are a 2 px primary line above or below a row, or a 2 px primary outline
  around a folder for "into". Dragging is offered only where a drop has one meaning (Panel
  order, no search, no selection mode); Move to in the selection bar is the keyboard route.
- Long panels draw only rows near the screen (`SampleDragRow`); keep any new row content inside
  the row's render function so a row off screen builds nothing.

### Cycle shading in Series appearance

Time/Capacity offers Cycle shading only for Voltage/Capacity. The optional
`PlotStyle.cycle_shading` is presentation state: default settings plus stable
`cN`/`gN` sample exceptions. Resolve normal palette, rule, sample and channel
colors first, then vary HSL lightness/saturation while preserving that resolved
hue (and alpha). Gray colors remain neutral. Current/time/derivative curves keep
their ordinary colors; switching views retains dormant shading settings.

Automatic bounds freeze `1..maxAvailableCycle` from the selected samples' full
scientific summaries. Never derive them from rows, source-local labels, displayed
cycle windows or decimated traces. Unknown full bounds require explicit manual
bounds before enabling. New source data does not rebalance stored bounds; only
the explicit Update full range action does. Canonical-cycle capacity segments
already split by phase, so reuse their traces and share each cycle's shade across
charge/discharge. Unknown and display-only cycles keep their base color.

The editor owns a local preview with explicit Apply/reset. Scoped style updates
must preserve reference lines and other concurrent presentation fields. Keep
the last scientific/legend preview through the modal's close transition. The
shared layout adds a bounded multiline mapping annotation, preserving existing
reference annotations/shapes and adding no legend traces. Production trace
regressions compare scientific export columns unchanged and exported/interactive
colors equal. `cycleShading.ts` owns normalization and color/key policy.

### Cell preview figures

The Analysis sample picker and import previews share `components/CellPreviewPlot.tsx` for the
surface controls and `components/cellPreviewPlotModel.ts` for figure geometry and trace conventions.
Keep these previews on the same layout path rather than copying Plotly options into each screen.
The explicit cell-preview background default follows the current UI theme, as chosen by the user;
the light, gray, and dark surface buttons remain available for inspection.

The shared figure is 352 px high with margins `{ l: 76, r: 24, t: 8, b: 58 }` and 17 px axis/tick
typography. Voltage and Current use y-domains `[0.30, 1]` and `[0, 0.23]`, with a 0.07 gap. Capacity
and CE use `[0, 0.72]` and `[0.77, 1]`, with CE on the left. Both figures use one four-sided outer
frame; capacity/CE also draws the CE lower edge. Hide x-axis grids and zero lines, retain horizontal
y grids, and suppress Plotly's individual axis frames. Place the cycle range inputs below the
figure. The Add sample Voltage preview and a new Time/Capacity plot open on the last 30 available
cycles. An individual import Voltage preview opens on the last 20. Cycles opens on the full range.
When a surface supports
both views, retain a fixed-height control slot and independent ranges so switching views does not
shift the plot or change the other view's selection.

The multi-file **All sources (combined)** import preview opens on the whole chain. Request the
overview without cycle bounds so neutral and unnumbered measurements are included. Reserve a
40 px top margin for source numbers. Anchor each badge to the visible extent of its plotted
measurements, keep the chain number when filtering, and spread crowded badges with leaders.
Draw dashed joins on sequential time and cycle axes. The voltage/capacity overlay uses each
file's own capacity coordinates. Both voltage and current take their file's source-chain color,
and the badge and trace hovers identify the filename.

Capacity traces use filled circles for Charge and filled squares for Discharge; CE is a filled red
circle at 4.5 px and 30% opacity with 15% padding around its finite min/max. Mass normalization
changes only capacity values and its axis label. The external voltage/current legend stays in its
reserved row below the figure. Use `paddedEfficiencyRange` and the shared trace/layout builders so
preview surfaces preserve the same axes, borders, spacing, markers, and CE behavior.

## Feedback and state

### Loading

- Preserve the last valid content during background refresh and dim it when appropriate.
- Avoid loader flashes for fast startup paths; use the existing delayed-loader patterns.
- Show one loader for one operation. A page-level loader and a plot-level loader must not visually
  stack for the same work.
- Use a realistic progress bar for multi-cell or multi-stage recognition when progress is known.
- Do not invent percentage progress from elapsed time.

### Empty, error, and success

- Empty states explain what is missing and offer the next relevant action.
- Inline errors use red `Alert`; mutation failures also use a concise notification.
- Warnings use yellow or orange according to the color meanings above.
- Success mutations use teal notifications.
- Do not show “No data” while a request is still loading or has failed.
- Keep notifications concise; detailed recovery instructions belong inline near the affected
  workflow.

### Unsaved and destructive state

- Unsaved/draft state is yellow and remains visually distinct from a saved teal state.
- Destructive actions require an impact-aware confirmation when they affect analyses, sources, or
  other durable state.
- Never use alarming red styling for reversible visibility toggles or ordinary removal from a
  view.

## Interaction, accessibility, and motion

- All controls must be keyboard reachable using the native Mantine element.
- Every icon-only control needs an accessible name.
- Preserve `Ctrl+A` in inputs and existing application shortcuts.
- Use `nowrap` deliberately and give flexible text children `minWidth: 0`.
- Do not make hover the only way to discover a necessary action.
- Keep motion functional and short. The established 160 ms plot-refresh fade, spinners, progress
  animation, menu transitions, and modal transitions are sufficient. Do not add decorative
  bouncing, pulsing, or long easing sequences.
- **Owner exception (spec 122, 2026-12-02):** the live plot of an analysis family card fades in on
  its first draw (160 ms). It runs only when that plot surface mounts, never for refreshes,
  navigation, zoom, thumbnails, exports or previews, and never with reduced motion. Use
  `<Plot entrance>` for it; do not add other entrance effects. A per-series fade was tried and
  removed by the owner: it was not visible enough.
- **Owner exception (spec 132.6, 2026-12-10):** a saved-plot thumbnail being redrawn keeps its
  previous image, desaturated and dimmed, with a slow low-contrast breathing of its opacity
  (`cx-plot-thumbnail-waiting`); the colour fades back (240 ms) when the new image replaces it. With
  reduced motion it is only desaturated. It is never shown for a failed drawing. Do not reuse it for
  other loading states.
- Maintain usable contrast in Auto, Light, and Dark. Selected, disabled, warning, and error states
  all need to remain legible in both schemes.

## Implementation recipes

Theme-safe nested card:

```tsx
<Paper
  withBorder
  radius="md"
  p="sm"
  bg="light-dark(var(--mantine-color-gray-0), var(--mantine-color-dark-6))"
>
  ...
</Paper>
```

Compact section header:

```tsx
<Group justify="space-between" gap="xs" wrap="nowrap">
  <Text size="sm" fw={700} truncate>
    Step series
  </Text>
  <Button size="compact-xs" leftSection={<IconPlus size={12} />}>
    Add series
  </Button>
</Group>
```

Icon row action:

```tsx
<Tooltip label="Hide series">
  <ActionIcon
    size="sm"
    variant="subtle"
    color="teal"
    aria-label="Hide series"
  >
    <IconEye size={14} />
  </ActionIcon>
</Tooltip>
```

## UI implementation checklist

Before considering UI work complete, check:

1. The closest existing component was reused or intentionally matched.
2. Button sizes, variants, icon sizes, typography, spacing, and radius follow this guide.
3. Chrome uses semantic or `light-dark(...)` colors; no new chrome hex literals or bare pale
   numbered backgrounds were introduced.
4. Light, Dark, and Auto states are accounted for. Plot paper remains independent.
5. Long labels truncate without adding accidental horizontal scrolling.
6. Loading, empty, error, disabled, unsaved, and success states are distinct.
7. Icon-only controls have tooltips/accessible labels and actions remain keyboard reachable.
8. Analysis plots support the shared live, thumbnail, image, portable, and data-export paths.
9. TypeScript/build checks pass; visual browser verification is performed when requested or
   required by the active spec.

When a new durable visual pattern is intentionally introduced, update this guide and its shared
component in the same change. Do not document one-off exceptions as general rules.

### Indexed filter controls and result ordering

Use consistent `sm` inputs and menus in the filter panel. Its Select menus are
portalled outside the modal CSS zoom: `FilterSelect` scopes option font size and
padding to the UI zoom, leaving Floating UI positioning unscaled. Check both
100% and increased zoom; scaling the entire dropdown can misalign its anchor.

Applied filter chips separate editing, ascending/descending sorting and removal.
Only one global result order is active; unknown values stay last in either
direction. Bound the chip area with an independently scrolling
`cx-vertical-scroll` container so many chips cannot consume the results viewport.
Avoid `ScrollArea.Autosize` for wrapping chip rows: its content sizing can create
horizontal overflow. In the file picker, keep the selection count and review
button inside the file-list pane. The indexed picker omits the strip for an
empty selection. Reviewing whole folders resolves them to screened, individually selected files.
Use the shared import folder tree to retain subfolders and source roots. Continue submits the reviewed
paths so removing a descendant cannot reintroduce it by scanning its parent. Keep full
filenames readable there, and put browsing instructions in the title help popup.

Field discovery uses the explicit vocabulary in `filterDiscovery.ts`, not section
names or generic comparison verbs. Hide unrelated controls and open matching
sections without changing active filters. Use separated Accordion panels. Bold
literal matched words; explain synonyms, plural forms and option matches beside
the field. Only use conservative fuzzy matches when direct matching finds none,
and show the closest term below the discovery input. Dynamic option vocabularies
must come from the actual offered values, including configured formats.

Saved-search actions live beside the source query in `SavedSearchMenu`. Its
dropdown scales its contents, not its positioning box, and traps/returns focus.
The loader explicitly disables its Escape handler while this nested popup is
open. Mantine's window capture listener can otherwise run before a popup's own
listener: stopping propagation alone is not sufficient. Escape closes Select
choices first, then the saved-search popup, leaving the loader open.

### What's new and the file-search guide

`ReleaseIntroduction` owns one sequence. The five feature cards have direct dots.
The last feature leads to Performance, then Bug fixes, where Done closes the tour.
Keep all three section shortcuts visible. The approved Tide treatment uses an
accent wash, a larger feature heading and a moving wave on feature cards only.
Apply 40% opacity to the composited wave, not to the dialog or individual strokes.
Freeze it for reduced motion and suspend drawing while the page is hidden.
Keep the current page visible beneath the tour with a 32% backdrop and a 1.5 px
blur. Verify this in the full app. The standalone preview has no workspace.

Keep the examples local. `ReleaseExample` draws synthetic traces with the production
Plot wrapper and shared axis styling. A sample import, prompt or export must never
call an API or navigate to a real Cell. Keep example legends outside the axes.
Use `frontend/tests/fixtures/releaseIntroductionPreview.html` without a backend
to check that default cards fit at desktop size and larger UI zoom scrolls only
the content. When replacing the introduction, change the channel-scoped dismissal
identity in `whatsNew.ts` and set the baseline to the preceding build.

`SearchIntroduction` remains the file-search guide inside the release tour, with
its static example, requested local walkthrough and expandable guide.
`WhatsNewCoordinator` owns eligibility and dismissal. Mount the view only while
opened so playback and guide state reset on close. The
illustration is native HTML/CSS and clearly labelled as an example, never a
catalog result or editable input. Keep the video toggle mounted while changing
the stage so keyboard focus remains on the same button. The dialog header and
action footer stay visible while its main region/guide scrolls. Use a container
query for the folder/search layout so it follows actual dialog width at UI zoom,
not just the physical viewport. The setup CTA opens Settings → File search.
