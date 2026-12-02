// Spec 123 D2: show where an incomplete charge balance stops.
//
// The backend reports the display x of the last supported sample on each
// `charge_balance_incomplete` badge (`stop_x`), only when that sample is inside
// the shown window. The marker is a thin dotted vertical line in the Cell's
// colour; a stop outside the window draws nothing and is explained by the notice.

export interface BalanceStopBadge {
  cell_id?: number;
  cell_name?: string;
  stop_x?: number | null;
}

export const BALANCE_STOP_FALLBACK_COLOR = "#868e96";

export function balanceStopShapes(
  badges: readonly BalanceStopBadge[],
  colorForCell: (cellId: number) => string | undefined,
): Record<string, unknown>[] {
  const shapes: Record<string, unknown>[] = [];
  for (const badge of badges) {
    if (badge.cell_id == null || typeof badge.stop_x !== "number" || !Number.isFinite(badge.stop_x)) continue;
    const color = colorForCell(badge.cell_id) ?? BALANCE_STOP_FALLBACK_COLOR;
    shapes.push({
      type: "line",
      xref: "x",
      yref: "paper",
      x0: badge.stop_x,
      x1: badge.stop_x,
      y0: 0,
      y1: 1,
      layer: "above",
      opacity: 0.85,
      line: { color, width: 1.5, dash: "dot" },
      label: {
        text: "Balance ends",
        textposition: "end",
        font: { size: 10, color },
      },
      cellxplorer_balance_stop: badge.cell_id,
    });
  }
  return shapes;
}
