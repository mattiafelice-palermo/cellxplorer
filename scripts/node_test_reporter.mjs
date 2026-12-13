// Spec 134: a Node test reporter that writes one JSON line per finished test with its file, so the
// runner keeps per-file results and timings when several files share one Node process
// (`--experimental-test-isolation=none`). Failures carry the error text the spec reporter would show.
import { inspect } from "node:util";

export default async function* jsonLines(source) {
  for await (const event of source) {
    if (event.type !== "test:pass" && event.type !== "test:fail") continue;
    const data = event.data;
    if (data.details?.type === "suite") continue;
    const line = {
      file: data.file ?? null,
      name: data.name,
      nesting: data.nesting,
      ms: data.details?.duration_ms ?? 0,
      outcome: event.type === "test:pass" ? (data.skip ? "skip" : data.todo ? "todo" : "ok") : "fail",
    };
    if (event.type === "test:fail") {
      const error = data.details?.error;
      line.error = error?.cause ? inspect(error.cause, { depth: 4 }) : inspect(error, { depth: 4 });
    }
    yield JSON.stringify(line) + "\n";
  }
}
