import react from "@vitejs/plugin-react";
import { readFileSync } from "node:fs";
import { defineConfig, type Plugin } from "vite";
import { brandingForChannel, parseAppChannel } from "./src/appChannel";
import { bootAccentForChannel } from "./src/channelPalette";
import { checkBootBundle } from "./src/bootBundlePolicy";

const backendPort = process.env.VITE_BACKEND_PORT ?? "8642";
// Spec 126.14: start-webapp gives the backend a per-run token; the proxy adds it so the dev tab needs none.
// Without it (the isolated preview setups) the backend runs unprotected as before and nothing is added.
// Deliberately not VITE_-prefixed: Vite would embed that in the browser bundle.
const devApiToken = process.env.CELLXPLORER_DEV_API_TOKEN;

let bootBranding = brandingForChannel("stable");

function brandBootHtml(html: string) {
  const accent = bootAccentForChannel(bootBranding.channel);
  return html
    .replaceAll("__CX_BOOT_NAME__", bootBranding.productName)
    .replaceAll("__CX_BOOT_TITLE__", bootBranding.headerTitle)
    .replaceAll("__CX_BOOT_BADGE__", bootBranding.badgeLabel ?? "")
    .replaceAll("__CX_WAVE_DARK__", bootBranding.isAlpha ? "#a78eff" : accent.dark)
    .replaceAll("__CX_FLOW_LIGHT__", bootBranding.isAlpha ? "#708ce2" : accent.light)
    .replaceAll("__CX_FLOW_DARK__", bootBranding.isAlpha ? "#94a9ff" : accent.dark)
    .replaceAll("__CX_BOOT_ICON__", bootBranding.appIconPath)
    .replaceAll("__CX_BOOT_ACCENT_LIGHT__", accent.light)
    .replaceAll("__CX_BOOT_ACCENT_DARK__", accent.dark);
}

const bootSplashBranding: Plugin = {
  name: "cellxplorer-boot-branding",
  configResolved(config) {
    bootBranding = brandingForChannel(parseAppChannel(config.env.VITE_CELLXPLORER_CHANNEL));
  },
  transformIndexHtml: { order: "pre", handler: brandBootHtml },
  generateBundle() {
    // The small native window paints the same first frame without loading
    // React, creating a second query client, or running startup twice.
    const html = readFileSync(new URL("./index.html", import.meta.url), "utf8");
    const end = html.indexOf('<div id="root"');
    if (end < 0) this.error("Missing splash boundary in index.html");
    this.emitFile({ type: "asset", fileName: "splash.html",
      source: brandBootHtml(html.slice(0, end) + "</body></html>") });
  },
};

// Spec 138 D4: fail the build when index.html would load a lazy chunk (Plotly,
// the analysis editor, a closed dialog) or too much JavaScript before the first screen.
const bootBundleBudget: Plugin = {
  name: "cellxplorer-boot-bundle-budget",
  apply: "build",
  generateBundle: {
    order: "post",
    handler(_, bundle) {
      const page = bundle["index.html"];
      if (!page || page.type !== "asset") this.error("index.html was not emitted; the boot bundle check cannot run.");
      const sizeOf = (reference: string) => {
        const output = bundle[reference.replace(/^\.?\//, "")];
        if (!output) return null;
        const content = output.type === "chunk" ? output.code : output.source;
        return typeof content === "string" ? Buffer.byteLength(content) : content.byteLength;
      };
      const report = checkBootBundle(String(page.source), sizeOf);
      if (report.problems.length) this.error(`Boot bundle check failed:\n${report.problems.join("\n")}`);
    },
  },
};

export default defineConfig({
  plugins: [react(), bootSplashBranding, bootBundleBudget, {
    name: "cellxplorer-native-theme-colors",
    enforce: "post",
    generateBundle(_, bundle) {
      for (const asset of Object.values(bundle)) {
        if (asset.type !== "asset" || !asset.fileName.endsWith(".css")) continue;
        if (String(asset.source).includes("var(--lightningcss-light,")) {
          this.error(`Unresolved light-dark() fallback in ${asset.fileName}. Preserve native theme colors for WebView2.`);
        }
      }
    },
  }],
  server: {
    proxy: {
      "/api": {
        target: `http://127.0.0.1:${backendPort}`,
        headers: devApiToken ? { "X-CellXplorer-Token": devApiToken } : undefined,
      },
    },
  },
  build: {
    // The WebView uses Mantine's runtime color-scheme. Lowering light-dark()
    // to CSS variables loses both backgrounds and gradients in built CSS.
    cssTarget: "chrome123",
    chunkSizeWarningLimit: 5000,
    emptyOutDir: process.env.CELLXPLORER_PREFLIGHT_BUILD !== "1",
  },
});
