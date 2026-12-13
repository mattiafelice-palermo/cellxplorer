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
