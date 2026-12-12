import type { PlotAxisStyle, PlotStyle } from "../../../../api";

// Spec 125 D4: a preset, or another plot's style, is applied by groups.
// Applying the default groups gives exactly the result presets always gave:
// everything except axis ranges and tick spacing.

export type PlotStyleGroupId =
  | "text"
  | "axes_frame"
  | "backgrounds"
  | "legend"
  | "titles"
  | "series"
  | "reference_lines"
  | "export"
  | "ranges"
  | "ticks";

export const PLOT_STYLE_GROUPS: readonly { id: PlotStyleGroupId; label: string; description: string }[] = [
  { id: "text", label: "Text sizes", description: "Tick label, axis title and legend font sizes" },
  { id: "axes_frame", label: "Axes and frame", description: "Grid, zero line, frame, tick marks and label distances" },
  { id: "backgrounds", label: "Backgrounds", description: "Plot and page background colours" },
  { id: "legend", label: "Legend", description: "Legend position, orientation and entry width" },
  { id: "titles", label: "Titles", description: "Custom axis titles and the plot title" },
  { id: "series", label: "Series appearance", description: "Colours, lines, markers, CE overlay and per-series styles" },
  { id: "reference_lines", label: "Reference lines", description: "Threshold lines" },
  { id: "export", label: "Export settings", description: "Image size, resolution and data export format" },
  { id: "ranges", label: "Axis ranges", description: "Automatic or fixed minimum and maximum" },
  { id: "ticks", label: "Tick spacing", description: "Tick step or count" },
];

/** What a preset applied before groups existed: everything except ranges and ticks. */
export const DEFAULT_PLOT_STYLE_GROUPS: ReadonlySet<PlotStyleGroupId> = new Set(
  PLOT_STYLE_GROUPS.map((group) => group.id).filter((id) => id !== "ranges" && id !== "ticks"),
);

type FieldOwner = PlotStyleGroupId | "axis" | "series_order";

/**
 * The owner of every style field. Typed over every key of `PlotStyle`, so a
 * new style field does not compile until it is given a group.
 */
export const PLOT_STYLE_FIELD_GROUPS: { [K in keyof Required<PlotStyle>]: FieldOwner } = {
  tick_font_size: "text",
  axis_title_size: "text",
  legend_font_size: "text",
  show_grid: "axes_frame",
  show_zero_line: "axes_frame",
  show_frame: "axes_frame",
  frame_color: "axes_frame",
  frame_width: "axes_frame",
  tick_marks: "axes_frame",
  tick_length: "axes_frame",
  tick_width: "axes_frame",
  plot_bgcolor: "backgrounds",
  paper_bgcolor: "backgrounds",
  legend_position: "legend",
  legend_mode: "legend",
  legend_side: "legend",
  legend_inside_position: "legend",
  legend_orientation: "legend",
  legend_align: "legend",
  legend_columns: "legend",
  legend_row_gap: "legend",
  legend_gap: "legend",
  legend_bg: "legend",
  legend_opacity: "legend",
  legend_border: "legend",
  legend_padding: "legend",
  legend_entry_width: "legend",
  legend_custom_x: "legend",
  legend_custom_y: "legend",
  x_title: "titles",
  y_title: "titles",
  y2_title: "titles",
  plot_title: "titles",
  axis_scopes: "titles",
  shade_scales: "series",
  cycle_shading: "series",
  palette: "series",
  palette_id: "series",
  palette_colors: "series",
  palette_overflow_mode: "series",
  custom_colors: "series",
  line_width: "series",
  line_dash: "series",
  marker_mode: "series",
  marker_size: "series",
  marker_symbol: "series",
  marker_open: "series",
  individual_opacity: "series",
  band_opacity: "series",
  low_n_color: "series",
  low_n_marker_symbol: "series",
  low_n_marker_size: "series",
  ce_custom_colors: "series",
  ce_palette_mode: "series",
  ce_palette_id: "series",
  ce_palette_colors: "series",
  ce_single_color: "series",
  ce_line_width: "series",
  ce_line_dash: "series",
  ce_marker_mode: "series",
  ce_marker_size: "series",
  ce_marker_symbol: "series",
  ce_marker_open: "series",
  ce_opacity: "series",
  series_overrides: "series",
  series_rules: "series",
  link_secondary_colors: "series",
  secondary_name_mode: "series",
  secondary_name_suffix: "series",
  reference_lines: "reference_lines",
  data_export_format: "export",
  data_precision: "export",
  data_decimal_separator: "export",
  data_delimiter: "export",
  data_row_stride: "export",
  export_settings_version: "export",
  export_format: "export",
  export_transparent: "export",
  export_aspect_ratio: "export",
  export_ppi: "export",
  export_width: "export",
  export_height: "export",
  export_scale: "export",
  export_include_title: "export",
  x_axis: "axis",
  y_axis: "axis",
  y2_axis: "axis",
  series_order: "series_order",
};

/** The owner of every field inside `x_axis`, `y_axis` and `y2_axis`. */
export const PLOT_AXIS_FIELD_GROUPS: { [K in keyof Required<PlotAxisStyle>]: PlotStyleGroupId } = {
  // Log or linear depends on the data (a log axis cannot show zero), so it
  // travels with the ranges, which presets do not apply by default.
  type: "ranges",
  mode: "ranges",
  min: "ranges",
  max: "ranges",
  tick_mode: "ticks",
  dtick: "ticks",
  tick_count: "ticks",
  title_standoff: "axes_frame",
  tick_label_standoff: "axes_frame",
};

function applyAxis(
  source: PlotAxisStyle,
  current: PlotAxisStyle,
  groups: ReadonlySet<PlotStyleGroupId>,
): PlotAxisStyle {
  const next = { ...source } as Record<string, unknown>;
  for (const [field, group] of Object.entries(PLOT_AXIS_FIELD_GROUPS)) {
    if (groups.has(group)) continue;
    const kept = current as unknown as Record<string, unknown>;
    // An optional field the current axis lacks stays absent (a missing key is not `undefined`).
    if (field in kept) next[field] = kept[field];
    else delete next[field];
  }
  return next as unknown as PlotAxisStyle;
}

function copyField(value: unknown): unknown {
  if (Array.isArray(value)) return [...value];
  if (value && typeof value === "object") return { ...(value as Record<string, unknown>) };
  return value;
}

/**
 * Apply the chosen groups of `source` to `current`. Fields outside the chosen
 * groups keep the current plot's value. The plot's own series order always
 * wins, as it did for presets.
 */
export function applyPlotStyleGroups(
  current: PlotStyle,
  source: PlotStyle,
  groups: ReadonlySet<PlotStyleGroupId>,
): PlotStyle {
  // Start from the source so the key order, and with it the saved JSON, is
  // what applying a whole preset always produced.
  const next = { ...source } as Record<string, unknown>;
  const currentFields = current as unknown as Record<string, unknown>;
  const owners = PLOT_STYLE_FIELD_GROUPS as Record<string, FieldOwner>;
  const keys = new Set([...Object.keys(current), ...Object.keys(source)]);
  for (const key of keys) {
    const owner = owners[key];
    if (owner === undefined || owner === "axis" || owner === "series_order") continue;
    if (groups.has(owner)) continue;
    if (key in currentFields) next[key] = copyField(currentFields[key]);
    else delete next[key];
  }
  if (groups.has("series")) {
    next.custom_colors = { ...source.custom_colors };
    next.ce_custom_colors = { ...source.ce_custom_colors };
    next.palette_colors = [...(source.palette_colors ?? [])];
    next.ce_palette_colors = [...(source.ce_palette_colors ?? [])];
  }
  next.series_order = current.series_order
    ? [...current.series_order]
    : source.series_order
      ? [...source.series_order]
      : undefined;
  if (groups.has("titles")) next.axis_scopes = { ...(source.axis_scopes ?? {}) };
  next.x_axis = applyAxis(source.x_axis, current.x_axis, groups);
  next.y_axis = applyAxis(source.y_axis, current.y_axis, groups);
  next.y2_axis = applyAxis(source.y2_axis, current.y2_axis, groups);
  return next as unknown as PlotStyle;
}

function sameGroups(a: ReadonlySet<PlotStyleGroupId>, b: ReadonlySet<PlotStyleGroupId>): boolean {
  return a.size === b.size && [...a].every((id) => b.has(id));
}

/** A one-line description of what will be applied. */
export function plotStyleGroupsSummary(groups: ReadonlySet<PlotStyleGroupId>): string {
  const labels = (selected: boolean) =>
    PLOT_STYLE_GROUPS.filter((group) => groups.has(group.id) === selected).map((group) => group.label.toLowerCase());
  if (groups.size === 0) return "Nothing selected";
  if (groups.size === PLOT_STYLE_GROUPS.length) return "Everything";
  if (sameGroups(groups, DEFAULT_PLOT_STYLE_GROUPS)) return "Everything except axis ranges and tick spacing";
  const included = labels(true);
  const excluded = labels(false);
  const list = (items: string[]) =>
    items.length === 1 ? items[0] : `${items.slice(0, -1).join(", ")} and ${items[items.length - 1]}`;
  const only = `Only ${list(included)}`;
  const except = `Everything except ${list(excluded)}`;
  return only.length <= except.length ? only : except;
}
