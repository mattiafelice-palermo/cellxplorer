// Spec 138 D4: what the built index.html may load before the first screen.
// `vite build` runs this on the emitted page and fails when it is broken
// (vite.config.ts), so a stray static import cannot bring Plotly back.

/** Scripts and module preloads the page loads before the first screen, in order. */
export function bootReferences(html: string): string[] {
  const references: string[] = [];
  for (const match of html.matchAll(/<(script|link)\b[^>]*>/gi)) {
    const tag = match[0];
    const attribute = (name: string) => tag.match(new RegExp(`\\s${name}\\s*=\\s*["']([^"']*)["']`, "i"))?.[1];
    if (match[1].toLowerCase() === "script") {
      const source = attribute("src");
      if (source) references.push(source);
    } else if (attribute("rel")?.toLowerCase() === "modulepreload") {
      const href = attribute("href");
      if (href) references.push(href);
    }
  }
  return references;
}

/** Chunks that must arrive only when used: plots, the analysis editor and closed dialogs. */
export const LAZY_ONLY_CHUNKS: readonly RegExp[] = [
  /plotly/i,
  /StepsPlotCard/,
  /(^|\/)Plot-/,
  /AnalysisEditor/,
  /DiagnosticsModal/,
  /CommandPalette/,
  /ActivityCenter/,
  /AppUpdateModal/,
  /BetaInstallModal/,
  /LinkedAnalysisModal/,
  /PluginInstallModal/,
];

/** JavaScript loaded before the first screen, in bytes (was 6.2 MB before Spec 138). */
export const BOOT_JS_LIMIT_BYTES = 1_800_000;

const grouped = (bytes: number) => String(bytes).replace(/\B(?=(\d{3})+(?!\d))/g, ",");

export interface BootBundleReport {
  references: string[];
  totalBytes: number;
  problems: string[];
}

/**
 * Check the page against the budget. `sizeOf` returns a referenced file's size,
 * or null when the build did not emit it (itself a problem).
 */
export function checkBootBundle(html: string, sizeOf: (reference: string) => number | null): BootBundleReport {
  const references = bootReferences(html);
  const problems: string[] = [];
  let totalBytes = 0;
  if (!references.some((reference) => reference.endsWith(".js"))) {
    problems.push("index.html loads no script; the check cannot see the boot bundle.");
  }
  for (const reference of references) {
    const lazy = LAZY_ONLY_CHUNKS.find((pattern) => pattern.test(reference));
    if (lazy) problems.push(`${reference} is loaded before the first screen; it must stay lazy (${lazy}).`);
    const size = sizeOf(reference);
    if (size === null) problems.push(`${reference} is referenced by index.html but was not built.`);
    else if (reference.endsWith(".js")) totalBytes += size;
  }
  if (totalBytes >= BOOT_JS_LIMIT_BYTES) {
    problems.push(`index.html loads ${grouped(totalBytes)} bytes of JavaScript; the limit is ${grouped(BOOT_JS_LIMIT_BYTES)}.`);
  }
  return { references, totalBytes, problems };
}
