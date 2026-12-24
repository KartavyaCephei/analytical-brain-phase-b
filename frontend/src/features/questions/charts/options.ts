import * as ec from "echarts/core";
import { colour, SERIES } from "../../../styles/theme";

export type Option = Record<string, unknown>;
/** The colours of theme.css as values, because a chart cannot read CSS names. */
export type Palette = { series: string[]; text: string; muted: string; border: string; surface: string };

export const palette = (): Palette => ({
  series: SERIES.map(colour),
  text: colour("text"),
  muted: colour("muted"),
  border: colour("border"),
  surface: colour("surface"),
});

/** Labels come from data: they are escaped before they go into a tooltip (BLD-9). */
export const escapeHtml = (text: string) => ec.format.encodeHTML(text);

export const tooltip = (colours: Palette): Option => ({
  confine: true,
  backgroundColor: colours.surface,
  borderColor: colours.border,
  textStyle: { fontSize: 12, color: colours.text },
});
