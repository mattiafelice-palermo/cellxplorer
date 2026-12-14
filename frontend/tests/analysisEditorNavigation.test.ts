import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import test from "node:test";

const source = (relativePath: string) =>
  readFileSync(new URL(relativePath, import.meta.url), "utf8");

test("the shell scrolls below the header and analysis navigation uses that same viewport", () => {
  const css = source("../src/app.css");
  const page = css.match(/\.cx-page-scroll\s*\{([^}]+)\}/)?.[1] ?? "";
  assert.match(source("../src/App.tsx"), /<AppShell\.Main className="cx-page-scroll"/);
  assert.match(page, /inset: var\(--app-shell-header-offset,/);
  // Mantine modal scroll lock positions body, which has no in-flow height.
  assert.match(page, /position: fixed/);
  assert.match(page, /overflow: auto/);
  assert.match(page, /min-height: 0/);
  assert.match(page, /padding-top: 0/);
  assert.match(css, /\.cx-analysis-header\s*\{[^}]*position: sticky;[^}]*top: var\(--cx-workspace-tabs-height\)/);
  assert.match(css, /\.cx-analysis-header\[data-scrolled\]\s*\{[^}]*box-shadow:/);
  const editor = source("../src/features/analyses/editor/AnalysisEditor.tsx");
  const header = editor.slice(editor.indexOf("<AnalysisTabHeader "), editor.indexOf("</AnalysisTabHeader>"));
  assert.match(header, /aria-label="Analysis title"/);
  assert.match(header, /Duplicate/);
  assert.match(header, /<PortableReportFlow/);
  assert.match(header, /aria-label="Delete analysis"[\s\S]*modals\.openConfirmModal/);
  assert.doesNotMatch(header, /<BadgeBar|<Alert/);
  assert.match(editor, /page\.addEventListener\("scroll", schedule/);
  assert.match(editor, /page\.removeEventListener\("scroll", schedule/);
  assert.doesNotMatch(editor, /window\.scroll(To|Y)/);
});

test("retained editors inherit workspace visibility and dismiss the manual range menu", () => {
  const ranges = source("../src/features/analyses/editor/plotting/RangeActions.tsx");
  const editor = source("../src/features/analyses/editor/AnalysisEditor.tsx");
  assert.match(ranges, /activity\.enabled && !activity\.cacheOnly/);
  assert.match(ranges, /const visible = active && ranges\.length > 0/);
  assert.match(ranges, /if \(!visible && dialog\) close\(\)/);
  assert.match(ranges, /visibility: visible \? undefined : "hidden"/);
  assert.match(editor, /visibility: away \? undefined : "hidden"/);
});

test("the frame stays pinned and the workspace outline paints above full-width sticky bars", () => {
  const css = source("../src/app.css");
  assert.match(css, /\.cx-shell\s*\{[^}]*position: fixed;\s*inset: 0;/);
  assert.match(css, /html:has\(\.cx-shell\)\s*\{[^}]*overscroll-behavior-y: none/);
  assert.match(css, /\.cx-page-scroll\s*\{[^}]*overscroll-behavior-y: none/);
  assert.match(css, /\.cx-shell::after\s*\{[^}]*pointer-events: none/);
  assert.match(css, /\.cx-shell::after\s*\{[^}]*z-index: 1;[^}]*border:/);
  assert.match(css, /\[data-workspace-style="inset"\]::after\s*\{[^}]*border-width: 1px;/);
});

test("the selected analysis underline stays at the bottom throughout activation", () => {
  const css = source("../src/app.css");
  const tabs = source("../src/features/analyses/workspace/AnalysisWorkspaceTabs.tsx");
  assert.match(css, /\.cx-workspace-tab:is\([^)]*\)\s*\{[^}]*background-position: center bottom/);
  const rules = css.match(/\.cx-workspace-tab\b[^{]*\{[^}]*\}/g) ?? [];
  for (const rule of [...rules, tabs]) {
    assert.doesNotMatch(rule, /transition:\s*[^;\n]*(?:\ball\b|\bbackground(?!-color)\b)/);
  }
});

test("analysis editor delegates route destinations to its adapters", () => {
  const editor = source("../src/features/analyses/editor/AnalysisEditor.tsx");
  const page = source("../src/pages/AnalysisPage.tsx");
  const workspace = source("../src/features/analyses/workspace/AnalysisWorkspaceContent.tsx");

  assert.doesNotMatch(editor, /useNavigate/);
  assert.doesNotMatch(editor, /navigate\s*\(/);
  assert.doesNotMatch(editor, /["'`]\/analyses(?:\/|["'`])/);
  assert.match(editor, /onOpenAnalysis\(a\.id\)/);
  assert.match(editor, /onOpenAnalysisDatabase\(\)/);
  assert.match(editor, /onClick=\{onOpenAnalysisDatabase\}/);

  assert.match(page, /navigate\(`\/analyses\/\$\{id\}`\)/);
  assert.match(page, /navigate\("\/analyses"\)/);
  assert.match(page, /onOpenAnalysis=\{onOpenAnalysis\}/);
  assert.match(page, /onOpenAnalysisDatabase=\{onOpenAnalysisDatabase\}/);

  assert.match(workspace, /navigate\(`\/analyses\/\$\{analysisId\}`\)/);
  assert.match(workspace, /onOpenAnalysis=\{onOpenAnalysis\}/);
  assert.match(workspace, /onOpenAnalysisDatabase=\{onOpenAnalysisDatabase\}/);
});
