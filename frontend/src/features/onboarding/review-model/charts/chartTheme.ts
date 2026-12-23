/** Colours for charts and diagrams. ECharts and React Flow need the values of the design tokens themselves. */

/** --color-slate: the one series colour used on every screen. */
export const SERIES_COLOUR = "#54758b";
/** --color-slate-soft: the same series, faded (bars that are not the user's choice). */
export const SERIES_FADED = "#d5e2ea";
/** Axis labels (--color-muted). */
export const AXIS_TEXT = "#526773";
/** Grid lines (--color-border). */
export const GRID_LINE = "#d9e3e8";
/** Cut-off markers (--color-text-2). */
export const MARKER = "#324a58";
/** --color-terracotta: the highlighted point or the selected item in a diagram. */
export const ACCENT = "#28628c";
/** --color-err: a risky join. */
export const RISK = "#ad3326";
/** --color-faint: ordinary diagram lines. */
export const LINE = "#60747e";
/** Mini trend colours, one per card in turn: slate, terracotta, olive (--color-*). */
export const TREND_COLOURS = ["#54758b", "#28628c", "#7d9e91"] as const;
