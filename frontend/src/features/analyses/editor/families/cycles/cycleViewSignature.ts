import type { AnalysisSpec } from "../../../../../api";
import { effectiveColorSlots } from "../../plotting/colorSlots.ts";
import { currentPlotStyle } from "../../plotting/plotStyle.ts";

/** Everything that changes the drawn Cycles figure. The plot card rebuilds its traces when this does. */
export function cycleViewSignature(spec: AnalysisSpec): string {
  return JSON.stringify({
    quantity: spec.presentation.quantity,
    normalize: spec.presentation.normalize_by_mass ?? false,
    cyclesXAxis: spec.presentation.cycles_x_axis ?? "cycle",
    fecConvention: spec.computation.fec?.convention ?? "combined_throughput",
    ce: spec.presentation.ce_overlay,
    individual: spec.presentation.show_individual_cells,
    legend: spec.presentation.legend,
    hideDiagnostics: spec.presentation.hide_diagnostic_cycles ?? false,
    reindexDiagnostics: spec.presentation.cycles_x_axis !== "fec" && (spec.presentation.reindex_diagnostic_cycles ?? false),
    diagnosticTolerance: spec.presentation.diagnostic_tolerance ?? null,
    formationCycles: spec.computation.formation_cycles,
    retentionReference: spec.computation.retention_reference,
    visibility: {
      exclusions: spec.selection.exclusions,
      hiddenReplicateGroups: spec.selection.hidden_replicate_group_ids ?? [],
      hiddenSeries: spec.presentation.hidden_series_ids ?? [],
    },
    colorSlots: effectiveColorSlots(spec),
    style: currentPlotStyle(spec, "cycles"),
  });
}
