/**
 * Load app modules that Node cannot import directly (TSX, CSS, browser-only packages) for a test
 * (Spec 134 Part G).
 *
 * The modules are bundled once with Rolldown, Vite's own bundler, into one ES module under
 * `node_modules/.cache/cellxplorer-tests/`. A manifest beside it records the content hash of every
 * file that went into the bundle, so a later run imports the cached bundle when nothing changed and
 * rebuilds it when any input did. This replaced a Vite dev server per test file, which transformed
 * the same module graph again in every process (10–20 s each).
 *
 * React and most packages from `node_modules` stay external and load through Node, as Vite's SSR
 * loader left them, unless a stub replaces them. Mantine, Tabler icons and dnd-kit are bundled
 * tree-shaken, because importing them whole costs seconds.
 */
import { createHash } from "node:crypto";
import { existsSync, mkdirSync, readdirSync, readFileSync, renameSync, rmSync, writeFileSync } from "node:fs";
import { basename, dirname, isAbsolute, join, resolve } from "node:path";
import { fileURLToPath, pathToFileURL } from "node:url";

const FRONTEND = fileURLToPath(new URL("../../", import.meta.url));
const CACHE = join(FRONTEND, "node_modules", ".cache", "cellxplorer-tests");
// A path inside `frontend/` (never written), so imports in the entry resolve from there.
const ENTRY = join(FRONTEND, "__cellxplorer_test_entry__.ts");
const STUB = "\0cellxplorer-test-stub:";
// What Vite's dev server gave `import.meta.env` under `ssrLoadModule`.
const ENV = { DEV: true, PROD: false, SSR: true, MODE: "development", BASE_URL: "/" };

export interface BundleOptions {
  /** A short label for the cache file. */
  name: string;
  /** Export name -> module path relative to `frontend/`, such as `src/pages/X.tsx`. */
  entries: Record<string, string>;
  /** Exact import specifier -> stub module source. */
  stubs?: Record<string, string>;
  /** Import path ending (after `\` → `/`) -> stub module source, for relative imports. */
  suffixStubs?: Record<string, string>;
  /** Package -> names re-exported at the bundle's top level, from the bundle's own copy. */
  reexports?: Record<string, string[]>;
}

/** Plotly and the Plot component are browser-only; most loaders replace them with these. */
export const BROWSER_STUBS: Pick<BundleOptions, "stubs" | "suffixStubs"> = {
  stubs: { "plotly.js-dist-min": "export default {};" },
  suffixStubs: { "/components/Plot": "export default ()=>null;" },
};

const loads = new Map<string, Promise<Record<string, any>>>();

function sha(text: string | Buffer): string {
  return createHash("sha256").update(text).digest("hex");
}

function stubFor(id: string, options: BundleOptions): string | undefined {
  if (options.stubs && Object.prototype.hasOwnProperty.call(options.stubs, id)) return STUB + "id:" + id;
  const normalized = id.replaceAll("\\", "/").replace(/\.(tsx?|jsx?)$/, "");
  for (const suffix of Object.keys(options.suffixStubs ?? {})) {
    if (normalized.endsWith(suffix)) return STUB + "suffix:" + suffix;
  }
  return undefined;
}

function stubSource(id: string, options: BundleOptions): string {
  const key = id.slice(STUB.length);
  if (key.startsWith("id:")) return options.stubs![key.slice(3)];
  return options.suffixStubs![key.slice(7)];
}

function isBare(id: string): boolean {
  return !id.startsWith(".") && !id.startsWith("/") && !id.startsWith("\0") && !isAbsolute(id);
}

// Bundled, tree-shaken, instead of loaded through Node: importing all of `@mantine/core` takes
// seconds, the few components a module uses take milliseconds. React stays one external copy.
const BUNDLED_PACKAGES = ["@mantine/", "@tabler/icons-react", "@dnd-kit/"];

function external(id: string, options: BundleOptions): boolean {
  if (!isBare(id) || stubFor(id, options) !== undefined) return false;
  return !BUNDLED_PACKAGES.some((prefix) => id.startsWith(prefix));
}

function inputsUnchanged(inputs: Record<string, string>): boolean {
  for (const [path, digest] of Object.entries(inputs)) {
    if (!existsSync(path) || sha(readFileSync(path)) !== digest) return false;
  }
  return true;
}

async function build(options: BundleOptions, file: string, manifest: string, key: string) {
  const { rolldown } = await import("rolldown");
  const entrySource = [
    ...Object.entries(options.entries)
      .map(([name, path]) => `export * as ${name} from ${JSON.stringify(resolve(FRONTEND, path))};`),
    ...Object.entries(options.reexports ?? {})
      .map(([from, names]) => `export { ${names.join(", ")} } from ${JSON.stringify(from)};`),
  ].join("\n");
  const bundle = await rolldown({
    input: ENTRY,
    platform: "node",
    logLevel: "silent",
    // Vite's order. On Windows `recognitionProgress` also matches `RecognitionProgress.tsx`, so
    // `.ts` must be tried first, as Vite does.
    resolve: { extensions: [".mjs", ".js", ".mts", ".ts", ".jsx", ".tsx", ".json"] },
    transform: { jsx: "react-jsx", define: { "import.meta.env": JSON.stringify(ENV) } },
    external: (id: string) => external(id, options),
    treeshake: true,
    // As under Vite's SSR loader, a name a stub does not define reads as undefined.
    shimMissingExports: true,
    plugins: [{
      name: "cellxplorer-test-bundle",
      resolveId(id: string) {
        if (id === ENTRY || id.replaceAll("\\", "/") === ENTRY.replaceAll("\\", "/")) return ENTRY;
        const stub = stubFor(id, options);
        if (stub) return stub;
        if (id.endsWith(".css")) return STUB + "css";
        return undefined;
      },
      load(id: string) {
        if (id === ENTRY) return entrySource;
        if (id === STUB + "css") return "export default {};";
        if (id.startsWith(STUB)) return stubSource(id, options);
        return undefined;
      },
    }],
  });
  try {
    const { output } = await bundle.generate({ format: "esm", codeSplitting: false });
    const chunk = output.find((item) => item.type === "chunk")!;
    const inputs: Record<string, string> = {};
    for (const id of chunk.moduleIds) {
      // Package files change only with the lockfile, which is hashed instead.
      if (id.startsWith("\0") || !isAbsolute(id) || id.includes("node_modules")) continue;
      if (existsSync(id)) inputs[id] = sha(readFileSync(id));
    }
    inputs[join(FRONTEND, "package-lock.json")] = sha(readFileSync(join(FRONTEND, "package-lock.json")));
    mkdirSync(dirname(file), { recursive: true });
    const unique = `.${process.pid}.${Date.now()}.tmp`;
    writeFileSync(file + unique, chunk.code);
    renameSync(file + unique, file);
    writeFileSync(manifest + unique, JSON.stringify({ key, inputs }));
    renameSync(manifest + unique, manifest);
    // Older bundles of the same name are never read again.
    const current = new Set([basename(file), basename(manifest)]);
    for (const name of readdirSync(CACHE)) {
      if (name.startsWith(options.name + "-") && !current.has(name) && !name.endsWith(".tmp")) {
        rmSync(join(CACHE, name), { force: true });
      }
    }
  } finally {
    await bundle.close();
  }
}

/** The entry modules of `options`, from the cached bundle when no input changed. */
export function loadBundled(options: BundleOptions): Promise<Record<string, any>> {
  const key = sha(JSON.stringify(options) + readFileSync(fileURLToPath(import.meta.url), "utf8")
    + readFileSync(join(FRONTEND, "node_modules", "rolldown", "package.json"), "utf8"));
  const cached = loads.get(key);
  if (cached) return cached;
  const promise = (async () => {
    const stem = join(CACHE, `${options.name}-${key.slice(0, 16)}`);
    const file = stem + ".mjs";
    const manifest = stem + ".json";
    let fresh = false;
    if (existsSync(file) && existsSync(manifest)) {
      try {
        const recorded = JSON.parse(readFileSync(manifest, "utf8"));
        fresh = recorded.key === key && inputsUnchanged(recorded.inputs);
      } catch {
        fresh = false;
      }
    }
    if (!fresh || process.env.CELLXPLORER_TEST_BUNDLE_REBUILD === "1") await build(options, file, manifest, key);
    // A query per content keeps Node from reusing an older import of a rebuilt file in this process.
    const version = sha(readFileSync(file)).slice(0, 12);
    return await import(pathToFileURL(file).href + "?v=" + version);
  })();
  loads.set(key, promise);
  return promise;
}
