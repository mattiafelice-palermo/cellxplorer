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
