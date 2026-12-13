import { createContext } from "react";

export type WorkspaceStyle = "iris" | "inset";
export const WorkspaceStyleContext = createContext<WorkspaceStyle>("iris");
const key = "cellxplorer-workspace-style";

export function readWorkspaceStyle(): WorkspaceStyle {
  try {
    return window.localStorage.getItem(key) === "inset" ? "inset" : "iris";
  } catch {
    return "iris";
  }
}

export function saveWorkspaceStyle(style: WorkspaceStyle) {
  try {
    window.localStorage.setItem(key, style);
  } catch {
    // Keep the choice usable for this session when storage is disabled.
  }
}

const saturationKey = "cellxplorer-frame-saturation";
export function readFrameSaturation() {
  try {
    const raw = window.localStorage.getItem(saturationKey);
    const value = Number(raw);
    if (raw && Number.isFinite(value)) return Math.max(0, Math.min(100, value));
  } catch { /* Use the default when storage is disabled. */ }
  return 10;
}

export function saveFrameSaturation(value: number) {
  try { window.localStorage.setItem(saturationKey, String(value)); } catch { /* Session only. */ }
}

// Stored percentages are relative to the compact interface. CSS zoom uses the
// physical scale, including on portalled dialogs and the Plotly surfaces.
export const MIN_UI_ZOOM = 70;
export const MAX_UI_ZOOM = 160;
const zoomKey = "cellxplorer-ui-zoom-percent";
export function interfaceScale(percent: number) {
  return (percent * 0.9) / 100;
}

export function readZoomPercent() {
  try {
    const saved = Number(window.localStorage.getItem(zoomKey));
    if (saved >= MIN_UI_ZOOM && saved <= MAX_UI_ZOOM && saved % 10 === 0) return saved;
    // The old app persisted 1 even when the user never adjusted zoom.
    // Keep other explicit sizes as close as possible on the new scale.
    const previous = Number(window.localStorage.getItem("cellxplorer-ui-zoom"));
    if (previous >= 0.7 && previous <= 1.6 && previous !== 1) {
      return Math.min(MAX_UI_ZOOM, Math.round(previous / interfaceScale(10)) * 10);
    }
  } catch { /* Use the default when storage is disabled. */ }
  return 100;
}

export function saveZoomPercent(percent: number) {
  try { window.localStorage.setItem(zoomKey, String(percent)); } catch { /* Session only. */ }
}
