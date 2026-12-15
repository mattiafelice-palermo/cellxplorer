// Spec 138 D4: dialogs that start closed, loaded on demand and prefetched at
// idle after the first screen (App.tsx) so the first open is instant.

import { openAfterMount, preloadable } from "./preloadableLazy";

export const CommandPaletteDialog = preloadable(() =>
  import("./components/CommandPalette").then((module) => module.CommandPalette),
);
export const DiagnosticsDialog = preloadable(() =>
  import("./components/DiagnosticsModal").then((module) => module.DiagnosticsModal),
);
export const ActivityCenterDialog = preloadable(() =>
  import("./components/ActivityCenter").then((module) => module.ActivityCenter),
);
// These two were always mounted before Spec 138 and now mount when first
// opened; `openAfterMount` keeps their opening transition and focus return.
export const AppUpdateDialog = preloadable(() =>
  import("./components/AppUpdateModal").then((module) => openAfterMount(module.AppUpdateModal)),
);
export const BetaInstallDialog = preloadable(() =>
  import("./components/BetaInstallModal").then((module) => openAfterMount(module.BetaInstallModal)),
);

const CLOSED_DIALOGS = [
  CommandPaletteDialog,
  DiagnosticsDialog,
  ActivityCenterDialog,
  AppUpdateDialog,
  BetaInstallDialog,
];

/** Fetch every closed dialog's chunk; a failure is retried when the dialog opens. */
export function preloadClosedDialogs(): void {
  for (const dialog of CLOSED_DIALOGS) void dialog.preload().catch(() => undefined);
}
