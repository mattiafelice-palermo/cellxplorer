// Spec 138 D4: dialogs that start closed, loaded on demand and prefetched at
// idle after the first screen (App.tsx) so the first open is instant.

import { notifications } from "@mantine/notifications";

import { addDebugEvent } from "./debug";
import { openAfterMount, preloadable } from "./preloadableLazy";

function reportLoadFailure(error: unknown): void {
  addDebugEvent("dialog:load-failed", { message: error instanceof Error ? error.message : String(error) });
  notifications.show({ message: "This window could not be opened. Try again.", color: "red" });
}

export const CommandPaletteDialog = preloadable(() =>
  import("./components/CommandPalette").then((module) => module.CommandPalette), reportLoadFailure,
);
export const DiagnosticsDialog = preloadable(() =>
  import("./components/DiagnosticsModal").then((module) => module.DiagnosticsModal), reportLoadFailure,
);
export const ActivityCenterDialog = preloadable(() =>
  import("./components/ActivityCenter").then((module) => module.ActivityCenter), reportLoadFailure,
);
// These two were always mounted before Spec 138 and now mount when first
// opened; `openAfterMount` keeps their opening transition and focus return.
export const AppUpdateDialog = preloadable(() =>
  import("./components/AppUpdateModal").then((module) => openAfterMount(module.AppUpdateModal)), reportLoadFailure,
);
export const BetaInstallDialog = preloadable(() =>
  import("./components/BetaInstallModal").then((module) => openAfterMount(module.BetaInstallModal)), reportLoadFailure,
);
// Spec 139: opens when a new-analysis link arrives, often at startup.
export const LinkedAnalysisDialog = preloadable(() =>
  import("./components/LinkedAnalysisModal").then((module) => openAfterMount(module.LinkedAnalysisModal)), reportLoadFailure,
);
export const PluginInstallDialog = preloadable(() =>
  import("./components/PluginInstallModal").then((module) => openAfterMount(module.PluginInstallModal)), reportLoadFailure,
);

const CLOSED_DIALOGS = [
  CommandPaletteDialog,
  DiagnosticsDialog,
  ActivityCenterDialog,
  AppUpdateDialog,
  BetaInstallDialog,
  LinkedAnalysisDialog,
  PluginInstallDialog,
];

/** Fetch every closed dialog's chunk; a failure is retried when the dialog opens. */
export function preloadClosedDialogs(): void {
  for (const dialog of CLOSED_DIALOGS) void dialog.preload().catch(() => undefined);
}
