// Runs the app's diagnostic-cycle detector over cases read from stdin so a backend
// test can compare it with the Python twin (Spec 126.7).
//
//   input:  {"cases": [{"series": {"x": [...], "quantities": {...}}, "tolerance": 0.25, "formation_cycles": 0}]}
//   output: {"marks": [[cycle, ...], ...]}   one sorted list per case
import { readFileSync } from "node:fs";

import { findDiagnosticCyclesInSeries } from "../src/features/analyses/editor/families/cycles/diagnosticCycles.ts";

const { cases } = JSON.parse(readFileSync(0, "utf8"));
const marks = cases.map(({ series, tolerance, formation_cycles }) =>
  [
    ...findDiagnosticCyclesInSeries(series, {
      ...(tolerance === undefined ? {} : { tolerance }),
      ...(formation_cycles === undefined ? {} : { formationCycles: formation_cycles }),
    }),
  ].sort((a, b) => a - b),
);
process.stdout.write(JSON.stringify({ marks }));
