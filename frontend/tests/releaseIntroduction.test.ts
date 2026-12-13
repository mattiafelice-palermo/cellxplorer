import assert from "node:assert/strict";
import { fileURLToPath } from "node:url";
import { runInNewContext } from "node:vm";
import test from "node:test";
import { build } from "rolldown";

type Node = { type: any; props: Record<string, any> };

// Compile each entry once with Vite's bundler. Each VM still has independent mocks and state.
const compiled = new Map<string, string>();
for (const path of ["../src/components/releaseContent.ts", "../src/components/ReleaseExample.tsx", "../src/components/ReleaseIntroduction.tsx"]) {
  const { output: [chunk] } = await build({
    input: fileURLToPath(new URL(path, import.meta.url)),
    external: (_, importer) => Boolean(importer),
    write: false, output: { format: "cjs", exports: "named" },
  });
  compiled.set(path, chunk.code);
}

function harness() {
  const slots: any[] = [];
  let cursor = 0, closes = 0, choices = 0;
  const jsx = (type: any, props: any): Node => ({ type, props });
  const modules: Record<string, any> = {
    "react/jsx-runtime": { jsx, jsxs: jsx, Fragment: "Fragment" },
    react: {
      useState: (initial: any) => {
        const i = cursor++;
        if (!(i in slots)) slots[i] = initial;
        return [slots[i], (value: any) => { slots[i] = value; }];
      },
      useMemo: (fn: () => any) => fn(),
    },
    "@mantine/core": new Proxy({
      useComputedColorScheme: () => "light", useMantineTheme: () => ({ colors: { gray: [] } }),
    }, { get: (obj: any, key) => obj[key] ?? key }),
    "@tabler/icons-react": new Proxy({}, { get: (_, key) => key }),
    "./Plot": "Plot",
    "./SearchIntroduction": { SearchIntroduction: "SearchIntroduction" },
    "./ReleaseTide": { ReleaseTide: "ReleaseTide" },
    "../features/analyses/editor/plotting/plotStyle": { DEFAULT_PLOT_STYLE: {}, PALETTE: ["a","b","c","d","e"] },
    "../features/analyses/editor/plotting/plotLayout": { plotAxisStyle: () => ({}) },
    "./ReleaseIntroduction.module.css": new Proxy({}, { get: (_, key) => key }),
  };
  function load(file: string) {
    const exports: any = {};
    runInNewContext(compiled.get("../src/components/" + file)!, {
      exports, require: (name: string) => {
        assert.ok(name in modules, "No API or native dependency: " + name);
        return modules[name];
      },
    });
    return exports;
  }
  modules["./releaseContent"] = load("releaseContent.ts");
  modules["./ReleaseExample"] = load("ReleaseExample.tsx");
  const { ReleaseIntroduction } = load("ReleaseIntroduction.tsx");
  const all = (node: any): Node[] =>
    !node || typeof node !== "object" ? [] : Array.isArray(node) ? node.flatMap(all) :
      typeof node.type === "function" ? all(node.type(node.props)) : [node, ...all(node.props?.children)];
  function render() {
    cursor = 0;
    return all(ReleaseIntroduction({
      onClose: () => closes++, onChooseFolders: () => choices++, reducedMotion: true,
    }));
  }
  function find(type: string, label?: string) {
    const item = render().find(node => node.type === type &&
      (!label || node.props.children === label || node.props["aria-label"] === label));
    assert.ok(item, "Expected " + type + " " + label);
    return item.props;
  }
  return { render, find, click: (label: string) => find("Button", label).onClick(),
    counts: () => ({ closes, choices }) };
}

test("Tide advances through all five features, Performance and Bug fixes before Done", () => {
  const app = harness();
  const features = ["Ask a question", "Zoom in", "See how", "Go straight", "Build a figure"];
  for (const [i, title] of features.entries()) {
    assert.ok(app.find("Title").children.startsWith(title));
    assert.ok(app.find("VisuallyHidden").children.startsWith(`Card ${i + 1} of 7. ${title}`));
    assert.equal(app.find("ReleaseTide").reducedMotion, true);
    assert.equal(app.render().filter(n => n.props["aria-current"] === "step").length, 1);
    app.click(i === 4 ? "Performance" : "Next");
  }
  assert.equal(app.find("UnstyledButton", "Performance")["aria-current"], "page");
  assert.equal(app.find("VisuallyHidden").children, "Card 6 of 7. Performance");
  assert.equal(app.render().filter(n => n.type === "details").length, 2);
  assert.ok(app.render().some(n => n.props.children === "Import 283 files"));
  app.click("Bug fixes");
  assert.equal(app.find("UnstyledButton", "Bug fixes")["aria-current"], "page");
  assert.equal(app.find("VisuallyHidden").children, "Card 7 of 7. Bug fixes");
  assert.equal(app.render().filter(n => n.type === "details").length, 3);
  assert.ok(!app.render().some(n => n.type === "ReleaseTide"));
  app.find("ActionIcon", "Previous").onClick();
  app.find("ActionIcon", "Previous").onClick();
  assert.match(app.find("Title").children, /Build a figure/);
  app.find("UnstyledButton", "Bug fixes").onClick();
  assert.deepEqual(app.counts(), { closes: 0, choices: 0 });
  app.click("Done");
  assert.equal(app.counts().closes, 1);
});

test("direct navigation and bundled search guide preserve the selected card", () => {
  const app = harness();
  app.find("UnstyledButton", "Zoom in on the cycle that matters").onClick();
  app.find("ActionIcon", "File search guide").onClick();
  const guide = app.find("SearchIntroduction");
  assert.equal(guide.reducedMotion, true);
  guide.onChooseFolders();
  assert.equal(app.counts().choices, 1);
  app.click("Back to release cards");
  assert.match(app.find("Title").children, /^Zoom in/);
  app.find("UnstyledButton", "New features").onClick();
  assert.ok(app.find("Title").children.startsWith("Ask a question"));
});

test("examples are isolated and use the same production Plot data across zoom and reveals", () => {
  const app = harness();
  assert.equal(app.find("Plot").data.length, 6);
  assert.equal(app.find("Plot").config.staticPlot, true);
  app.click("Full prompt");
  app.click("Short prompt");
  app.click("Next");
  const full = app.find("Plot");
  app.click("Zoom in");
  assert.deepEqual(Array.from(app.find("Plot").layout.xaxis.range), [8, 12]);
  assert.deepEqual(app.find("Plot").data, full.data);
  app.click("Fit all");
  app.click("Next");
  assert.equal(new Set(app.find("Plot").data.map((t: any) => t.line.color)).size, 7);
  app.click("Single color");
  assert.equal(new Set(app.find("Plot").data.map((t: any) => t.line.color)).size, 1);
  app.click("Shade by cycle");
  app.click("Next");
  app.click("Import & open analysis");
  app.click("Hide Batch B");
  app.click("Reset example");
  app.click("Next");
  const base = app.find("Plot");
  for (const [index, label] of ["Add Cell A", "Add Cell B", "Show legend", "Restart"].entries()) {
    assert.equal(app.find("Plot").data.length, Math.min(2, index));
    assert.deepEqual(app.find("Plot").layout, base.layout);
    app.click(label);
  }
  assert.equal(app.find("Plot").data.length, 0);
  assert.deepEqual(app.counts(), { closes: 0, choices: 0 });
});
