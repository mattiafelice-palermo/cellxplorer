import {
  equation,
  frac,
  mi,
  mn,
  mo,
  mtext,
  row,
  sub,
  type EquationNode,
  type PlotEquation,
} from "./plotEquations.ts";

export interface PlotExplainer {
  title: string;
  /** Plain-text formula or definition; shown when there is no `equation`. */
  formula: string;
  /** Rendered as MathML in place of `formula` when the formula is an equation. */
  equation?: PlotEquation;
  /** Prose that adds to `equation` (symbol meanings, starting point). */
  formulaNote?: string;
  secondaryFormula?: string;
  secondaryEquation?: PlotEquation;
  secondaryFormulaNote?: string;
  requires: string[];
  notes: string[];
}

/** A unit suffix such as ` (%)`; the no-break space survives MathML whitespace trimming. */
const unitSuffix = (value: string): EquationNode => mtext(`\u00a0(${value})`);
const withUnit = (name: string, units: string): EquationNode => row(mtext(name), unitSuffix(units));
const percentOf = (numerator: EquationNode, denominator: EquationNode): EquationNode =>
  row(frac(numerator, denominator), mo("×"), mn(100));

/** `Name (out) = name (in) / active material mass (g)` as text and as an equation. */
function massNormalized(name: string, lower: string, outUnits: string, inUnits: string) {
  const formula = `${name} (${outUnits}) = ${lower} (${inUnits}) / active material mass (g).`;
  return {
    formula,
    equation: equation(
      formula,
      withUnit(name, outUnits),
      frac(withUnit(lower, inUnits), withUnit("active material mass", "g")),
    ),
  };
}

const CYCLE_EXPLAINERS: Record<string, PlotExplainer> = {
  discharge_capacity: {
    title: "Discharge capacity",
    formula: "Sum of discharge capacity increments across the cycle’s discharge steps, in mAh.",
    requires: ["discharge_capacity_mah"],
    notes: [
      "For step-based counters each discharge step contributes its maximum minus its minimum.",
    ],
  },
  charge_capacity: {
    title: "Charge capacity",
    formula: "Sum of charge capacity increments across the cycle’s charge steps, in mAh.",
    requires: ["charge_capacity_mah"],
    notes: [
      "For step-based counters each charge step contributes its maximum minus its minimum.",
    ],
  },
  coulombic_efficiency: {
    title: "Coulombic efficiency",
    formula: "CE (%) = discharge capacity / charge capacity x 100.",
    equation: equation(
      "CE (%) = discharge capacity / charge capacity × 100",
      row(mi("CE"), unitSuffix("%")),
      percentOf(mtext("discharge capacity"), mtext("charge capacity")),
    ),
    requires: ["charge_capacity_mah", "discharge_capacity_mah"],
    notes: ["Undefined values are left empty when the charge capacity is zero or missing."],
  },
  discharge_energy: {
    title: "Discharge energy",
    formula: "Integrated discharge energy per cycle, in mWh.",
    requires: ["discharge_energy_mwh"],
    notes: ["Native energy takes precedence. Verified GCPL without a discharge energy column uses signed voltage integrated over measured capacity increments. A higher plateau can outweigh a brief voltage dip."],
  },
  charge_energy: {
    title: "Charge energy",
    formula: "Integrated charge energy per cycle, in mWh.",
    requires: ["charge_energy_mwh"],
    notes: ["Native energy takes precedence. Verified GCPL without a charge energy column uses signed voltage integrated over measured capacity increments."],
  },
  energy_efficiency: {
    title: "Energy efficiency",
    formula: "EE (%) = discharge energy / charge energy x 100.",
    equation: equation(
      "EE (%) = discharge energy / charge energy × 100",
      row(mi("EE"), unitSuffix("%")),
      percentOf(mtext("discharge energy"), mtext("charge energy")),
    ),
    requires: ["charge_energy_mwh", "discharge_energy_mwh"],
    notes: ["Undefined values are left empty when the charge energy is zero or missing."],
  },
  voltaic_efficiency: {
    title: "Voltaic efficiency",
    formula: "VE (%) = mean discharge voltage / mean charge voltage x 100.",
    equation: equation(
      "VE (%) = mean discharge voltage / mean charge voltage × 100",
      row(mi("VE"), unitSuffix("%")),
      percentOf(mtext("mean discharge voltage"), mtext("mean charge voltage")),
    ),
    requires: ["mean_discharge_voltage_v", "mean_charge_voltage_v"],
    notes: ["Each voltage sample has equal weight. The ratio can differ from energy efficiency divided by coulombic efficiency."],
  },
  mean_charge_voltage: {
    title: "Mean charge voltage",
    formula: "Arithmetic mean of voltage samples during charge steps in each cycle.",
    requires: ["voltage_v", "status"],
    notes: ["Charge rows are identified from the Neware step/status labels."],
  },
  mean_discharge_voltage: {
    title: "Mean discharge voltage",
    formula: "Arithmetic mean of voltage samples during discharge steps in each cycle.",
    requires: ["voltage_v", "status"],
    notes: ["Discharge rows are identified from the Neware step/status labels."],
  },
  polarization: {
    title: "Polarization (DeltaV)",
    formula: "DeltaV = selected charge voltage - selected discharge voltage.",
    equation: equation(
      "ΔV = V charge − V discharge",
      mi("ΔV"),
      row(sub(mi("V"), mtext("charge")), mo("−"), sub(mi("V"), mtext("discharge"))),
    ),
    formulaNote: "V charge and V discharge are the voltages selected in the Polarization settings.",
    requires: ["voltage_v", "status"],
    notes: [
      "The voltage-pair definition is controlled by the Polarization settings.",
      "The sign can be charge minus discharge or discharge minus charge.",
    ],
  },
  polarization_pct: {
    title: "Polarization (% DeltaV)",
    formula: "% DeltaV = DeltaV / selected reference voltage x 100.",
    equation: equation(
      "%ΔV = ΔV / V ref × 100",
      mi("%ΔV"),
      percentOf(mi("ΔV"), sub(mi("V"), mtext("ref"))),
    ),
    formulaNote: "V ref is the subtracted voltage for the selected direction.",
    requires: ["voltage_v", "status"],
    notes: [
      "DeltaV is calculated from charge and discharge voltages in the same cycle.",
      "The exact voltage pair and sign follow the Polarization settings.",
    ],
  },
  capacity_retention: {
    title: "Capacity retention / SoH",
    formula: "SoH (%) = discharge capacity / selected reference discharge capacity x 100.",
    equation: equation(
      "SoH (%) = discharge capacity / reference discharge capacity × 100",
      row(mi("SoH"), unitSuffix("%")),
      percentOf(mtext("discharge capacity"), mtext("reference discharge capacity")),
    ),
    requires: ["discharge_capacity_mah"],
    notes: [
      "The reference is either the maximum within the first N cycles or a specific reference cycle.",
    ],
  },
  discharge_capacity_loss: {
    title: "Discharge capacity loss",
    formula: "Loss (mAh/cycle) = previous discharge capacity - current discharge capacity.",
    equation: equation(
      "Loss (mAh/cycle) = previous discharge capacity − current discharge capacity",
      withUnit("Loss", "mAh/cycle"),
      row(mtext("previous discharge capacity"), mo("−"), mtext("current discharge capacity")),
    ),
    requires: ["discharge_capacity_mah"],
    notes: ["The first cycle has no previous comparison. Negative values indicate a capacity gain."],
  },
  charge_capacity_loss: {
    title: "Charge capacity loss",
    formula: "Loss (mAh/cycle) = previous charge capacity - current charge capacity.",
    equation: equation(
      "Loss (mAh/cycle) = previous charge capacity − current charge capacity",
      withUnit("Loss", "mAh/cycle"),
      row(mtext("previous charge capacity"), mo("−"), mtext("current charge capacity")),
    ),
    requires: ["charge_capacity_mah"],
    notes: ["The first cycle has no previous comparison. Negative values indicate a capacity gain."],
  },
  cycle_duration: {
    title: "Cycle duration",
    formula: "Cycle duration (h) = last recorded time minus first recorded time in the cycle.",
    equation: equation(
      "Cycle duration (h) = t last − t first",
      withUnit("Cycle duration", "h"),
      row(sub(mi("t"), mtext("last")), mo("−"), sub(mi("t"), mtext("first"))),
    ),
    formulaNote: "The recorded span includes rests within the cycle. A recording that ends early has a shorter observed span.",
    requires: ["timestamp or verified elapsed time", "cycle"],
    notes: ["When calendar timestamps are missing, a verified GCPL cycle can use its contiguous elapsed clock within one source."],
  },
  charge_time: {
    title: "Charge time",
    formula: "Sum of charge step durations in hours, excluding rest steps.",
    requires: ["time_s", "step", "status"],
    notes: ["Reported in hours from the cached per-cycle summary."],
  },
  discharge_time: {
    title: "Discharge time",
    formula: "Sum of discharge step durations in hours, excluding rest steps.",
    requires: ["time_s", "step", "status"],
    notes: ["Reported in hours from the cached per-cycle summary."],
  },
  cv_charge_time: {
    title: "CV charge time",
    formula: "CV charge time is the summed duration of charge records in the constant-voltage region of each cycle.",
    requires: ["status", "time_s", "voltage_v", "current_ma"],
    notes: [
      "Explicit CV charge steps are measured directly.",
      "For combined CCCV steps, CV begins when the terminal voltage plateau is reached and current tapers.",
    ],
  },
  cv_charge_capacity: {
    title: "CV charge capacity",
    formula: "CV charge capacity is the charge transferred during the detected CV region, in mAh.",
    requires: ["charge_capacity_mah", "status", "voltage_v", "current_ma"],
    notes: ["This is charge transferred in CV, not the instantaneous current during CV."],
  },
  cv_charge_fraction: {
    title: "CV charge fraction",
    formula: "CV fraction (%) = CV charge capacity / total charge capacity x 100.",
    equation: equation(
      "CV fraction (%) = CV charge capacity / total charge capacity × 100",
      withUnit("CV fraction", "%"),
      percentOf(mtext("CV charge capacity"), mtext("total charge capacity")),
    ),
    requires: ["cv_charge_capacity_mah", "charge_capacity_mah"],
    notes: ["Undefined when total charge capacity is zero or missing."],
  },
  cv_charge_events: {
    title: "CV charge events",
    formula: "Count of explicit or detected CV charge regions in each cycle.",
    requires: ["status", "voltage_v", "current_ma"],
    notes: ["A cycle can contain more than one CV event when the protocol has multiple charge steps."],
  },
  cv_reached: {
    title: "CV reached",
    formula: "1 when at least one CV charge region is reached in the cycle; otherwise 0.",
    requires: ["status", "voltage_v", "current_ma"],
    notes: ["For CCCV steps, a voltage plateau and current taper are required."],
  },
};

const NORMALIZED: Record<string, { formula: string; equation: PlotEquation }> = {
  discharge_capacity: massNormalized("Discharge capacity", "discharge capacity", "mAh/g", "mAh"),
  charge_capacity: massNormalized("Charge capacity", "charge capacity", "mAh/g", "mAh"),
  discharge_energy: massNormalized("Discharge energy", "discharge energy", "mWh/g", "mWh"),
  charge_energy: massNormalized("Charge energy", "charge energy", "mWh/g", "mWh"),
  discharge_capacity_loss: massNormalized(
    "Discharge capacity loss", "discharge capacity loss", "mAh/g/cycle", "mAh/cycle",
  ),
  charge_capacity_loss: massNormalized(
    "Charge capacity loss", "charge capacity loss", "mAh/g/cycle", "mAh/cycle",
  ),
  cv_charge_capacity: massNormalized("CV charge capacity", "CV charge capacity", "mAh/g", "mAh"),
};

/**
 * Every Cycles quantity `getCycleQuantityExplainer` describes by name, in a fixed
 * order. The MCP explainer export (frontend/scripts/export_explainers.mjs, Spec
 * 126.7) walks this list; a quantity missing here has no entry in
 * backend/app/assets/mcp_explainers.json (a backend test names it).
 */
export const CYCLE_EXPLAINER_QUANTITIES: readonly string[] = [
  ...Object.keys(CYCLE_EXPLAINERS),
  "cumulative_charge_capacity",
  "cumulative_discharge_capacity",
  "capacity_throughput",
  "net_coulomb_imbalance",
  "cumulative_charge_energy",
  "cumulative_discharge_energy",
  "energy_throughput",
  "net_energy_imbalance",
  "fec",
];

export function getCycleQuantityExplainer(quantity: string, normalizeByMass: boolean, fecConvention = "combined_throughput"): PlotExplainer {
  const fullHistoryNotes = [
    "Includes every recorded cycle in the ordered Cell source chain before range, protocol or diagnostic filtering.",
    "A missing required increment makes this and all later dependent totals unavailable. Replicate totals require every included member.",
  ];
  if (quantity === "fec") return {
    title: "Equivalent full cycles (FEC)",
    formula: fecConvention === "discharge"
      ? "FEC = cumulative discharge capacity / effective nominal capacity."
      : "FEC = cumulative (charge + discharge) capacity / (2 × effective nominal capacity).",
    equation: fecConvention === "discharge"
      ? equation(
          "FEC = cumulative discharge capacity / effective nominal capacity",
          mi("FEC"),
          frac(mtext("cumulative discharge capacity"), mtext("effective nominal capacity")),
        )
      : equation(
          "FEC = cumulative (charge + discharge) capacity / (2 × effective nominal capacity)",
          mi("FEC"),
          frac(
            mtext("cumulative (charge + discharge) capacity"),
            row(mn(2), mo("×"), mtext("effective nominal capacity")),
          ),
        ),
    requires: ["nominal_capacity_mah", "discharge_capacity_mah", ...(fecConvention === "discharge" ? [] : ["charge_capacity_mah"])],
    notes: [...fullHistoryNotes, "The positive nominal reference is fixed per Cell. Missing references disable FEC only. Group FEC uses the member mean at indexed-cycle alignment."],
  };
  if (/^(cumulative_|capacity_throughput|energy_throughput|net_coulomb_imbalance|net_energy_imbalance)/.test(quantity)) {
    const dimension = quantity.includes("energy") ? "energy" : "capacity";
    const operation = quantity.includes("throughput") ? "charge + discharge"
      : quantity.includes("imbalance") ? "charge − discharge"
      : quantity.includes("discharge") ? "discharge" : "charge";
    return {
      title: quantity.replace(/_/g, " "),
      formula: `Prefix sum of ${operation} ${dimension}, using positive directional magnitudes.${normalizeByMass ? " Divide the Cell total by its active mass in grams." : ""}`,
      requires: [dimension, ...(normalizeByMass ? ["active_material_mg"] : [])],
      notes: fullHistoryNotes,
    };
  }
  const base = CYCLE_EXPLAINERS[quantity] ?? {
    title: quantity.replace(/_/g, " "),
    formula: "This quantity is read from the cached per-cycle table.",
    requires: [],
    notes: [],
  };
  if (!normalizeByMass || !(quantity in NORMALIZED)) return base;
  return {
    ...base,
    formula: NORMALIZED[quantity].formula,
    equation: NORMALIZED[quantity].equation,
    formulaNote: undefined,
    requires: Array.from(new Set([...base.requires, "active_material_mg"])),
    notes: [
      ...base.notes,
      "Cells without active material mass cannot contribute normalized values.",
    ],
  };
}

export function getTimeCapacityExplainer(
  xAxis: "time" | "capacity_mah" | "capacity_mah_g" | "capacity_mah_cm2",
  currentAxis: "none" | "current_ma" | "current_density" | "c_rate",
  view: "voltage_current" | "dqdv" | "dvdq" | "charge_balance" = "voltage_current",
  derivativeSpecific = false,
  smoothingWindow = 7,
): PlotExplainer {
  if (view === "charge_balance") return {
    title: "Charge balance and estimated SOC",
    formula: "Charge balance = recorded charge in − recorded charge out, starting at the first sample.",
    equation: equation(
      "Charge balance = recorded charge in − recorded charge out",
      mtext("Charge balance"),
      row(mtext("recorded charge in"), mo("−"), mtext("recorded charge out")),
    ),
    formulaNote: "Both are accumulated from the first sample.",
    secondaryFormula: "Estimated SOC (%) = starting SOC + 100 × charge balance / reference capacity.",
    secondaryEquation: equation(
      "Estimated SOC (%) = starting SOC + 100 × charge balance / reference capacity",
      withUnit("Estimated SOC", "%"),
      row(
        mtext("starting SOC"),
        mo("+"),
        mn(100),
        mo("×"),
        frac(mtext("charge balance"), mtext("reference capacity")),
      ),
    ),
    requires: ["charge_capacity_mah", "discharge_capacity_mah"],
    notes: [
      "Capacity on the horizontal axis counts both charge and discharge as positive throughput. Choosing another cycle window preserves the accumulated balance.",
      "Mass-based SOC uses the initial active mass and the material’s specific capacity. Side reactions and self-discharge can separate this estimate from the recoverable charge. Values can extend below 0% or above 100%.",
    ],
  };
  if (view === "dqdv") {
    return {
      title: "Incremental capacity analysis (ICA)",
      formula: derivativeSpecific ? "dQ/dV from specific capacity (mAh/g) versus voltage." : "dQ/dV from capacity (mAh) versus voltage.",
      requires: ["voltage_v", "charge_capacity_mah", "discharge_capacity_mah"],
      notes: [
        `Voltage and capacity are centered-smoothed over ${smoothingWindow} points before numerical differentiation.`,
        "Charge and discharge can be plotted separately; discharge can retain its sign or be shown as an absolute derivative.",
      ],
    };
  }
  if (view === "dvdq") {
    return {
      title: "Differential voltage analysis (DVA)",
      formula: derivativeSpecific ? "dV/dQ versus specific capacity (mAh/g)." : "dV/dQ versus capacity (mAh).",
      requires: ["voltage_v", "charge_capacity_mah", "discharge_capacity_mah"],
      notes: [
        `Voltage and capacity are centered-smoothed over ${smoothingWindow} points before numerical differentiation.`,
        "Charge and discharge can be plotted separately; discharge can retain its sign or be shown as an absolute derivative.",
      ],
    };
  }
  const xInfo =
    xAxis === "time"
      ? {
          title: "Voltage/current vs time",
          formula: "Time is the elapsed raw-record time within the selected cycle window.",
          requires: ["time_s", "voltage_v", "current_ma"],
        }
      : xAxis === "capacity_mah"
        ? {
            title: "Voltage/current vs capacity",
            formula: "Capacity is the raw cumulative capacity reported during each half-cycle, in mAh.",
            requires: ["capacity_mah", "voltage_v", "current_ma"],
          }
        : xAxis === "capacity_mah_cm2"
          ? {
              title: "Voltage/current vs areal capacity",
              formula: "Areal capacity (mAh/cm2) = capacity (mAh) / electrode area (cm2).",
              requires: ["capacity_mah", "electrode_area_cm2", "voltage_v", "current_ma"],
            }
          : {
              title: "Voltage/current vs specific capacity",
              formula: "Specific capacity (mAh/g) = capacity (mAh) / active material mass (g).",
              requires: ["capacity_mah", "active_material_mg", "voltage_v", "current_ma"],
            };
  const xEquation =
    xAxis === "capacity_mah_cm2"
      ? equation(
          "Areal capacity (mAh/cm²) = capacity (mAh) / electrode area (cm²)",
          withUnit("Areal capacity", "mAh/cm²"),
          frac(withUnit("capacity", "mAh"), withUnit("electrode area", "cm²")),
        )
      : xAxis === "capacity_mah_g"
        ? equation(
            "Specific capacity (mAh/g) = capacity (mAh) / active material mass (g)",
            withUnit("Specific capacity", "mAh/g"),
            frac(withUnit("capacity", "mAh"), withUnit("active material mass", "g")),
          )
        : undefined;

  const currentFormula =
    currentAxis === "current_density"
      ? "Current density (mA/cm2) = current (mA) / electrode area (cm2)."
      : currentAxis === "c_rate"
        ? "C-rate (C) = current (mA) / nominal capacity (mAh)."
        : undefined;
  const currentEquation =
    currentAxis === "current_density"
      ? equation(
          "Current density (mA/cm²) = current (mA) / electrode area (cm²)",
          withUnit("Current density", "mA/cm²"),
          frac(withUnit("current", "mA"), withUnit("electrode area", "cm²")),
        )
      : currentAxis === "c_rate"
        ? equation(
            "C-rate (C) = current (mA) / nominal capacity (mAh)",
            withUnit("C-rate", "C"),
            frac(withUnit("current", "mA"), withUnit("nominal capacity", "mAh")),
          )
        : undefined;

  return {
    ...xInfo,
    equation: xEquation,
    secondaryFormula: currentFormula,
    secondaryEquation: currentEquation,
    requires:
      currentAxis === "current_density"
        ? Array.from(new Set([...xInfo.requires, "electrode_area_cm2"]))
        : currentAxis === "c_rate"
          ? Array.from(new Set([...xInfo.requires, "nominal_capacity_mah"]))
          : xInfo.requires,
    notes: [
      "Reset starts each half-cycle at zero. Mirrored discharge starts at the end of the charge assigned by Cycle pairing and runs left by its measured time or capacity.",
      "The current panel is optional and can use current, current density, or C-rate.",
    ],
  };
}

/** DCIR tab explainer; the unit is display-only (Spec 123 D4). */
export function getDcirExplainer(
  quantity: "absolute" | "relative",
  unit: "mohm" | "ohm",
): PlotExplainer {
  const symbol = unit === "ohm" ? "Ω" : "mΩ";
  const requires = ["voltage_v", "current_ma", "status"];
  const pairing = "Each point pairs a rest step with the charge or discharge pulse that immediately follows it.";
  if (quantity === "relative") {
    const first = sub(mi("DCIR"), mtext("first"));
    return {
      title: "DCIR change from first",
      formula: "DCIR change (%) = (DCIR − first DCIR) / first DCIR × 100.",
      equation: equation(
        "DCIR change (%) = (DCIR − DCIR first) / DCIR first × 100",
        withUnit("DCIR change", "%"),
        percentOf(row(mi("DCIR"), mo("−"), first), first),
      ),
      formulaNote: "DCIR first is the first valid measurement of the same line.",
      requires,
      notes: [pairing],
    };
  }
  return {
    title: "Direct-current internal resistance (DCIR)",
    formula: `DCIR (${symbol}) = ΔV / I pulse.`,
    equation: equation(
      `DCIR (${symbol}) = ΔV / I pulse`,
      withUnit("DCIR", symbol),
      frac(mi("ΔV"), sub(mi("I"), mtext("pulse"))),
    ),
    formulaNote:
      "ΔV is the change from the final rest voltage to the final pulse voltage, signed by the pulse " +
      "direction; I pulse is the median absolute pulse current.",
    requires,
    notes: [
      pairing,
      "The unit only changes the display. Computed values and data exports stay in mΩ.",
    ],
  };
}
