// Spec 129.1 E: Mantine in its cascade layer. The production build links lazy
// chunks' CSS before the entry CSS, so unlayered Mantine beat our module rules
// of equal specificity in the installed app while Vite dev showed them
// winning. Unlayered app and module CSS now wins over Mantine in both.
import "@mantine/core/styles.layer.css";
import "@mantine/notifications/styles.layer.css";
import "./app.css";

import { ColorSchemeScript, MantineProvider, createTheme } from "@mantine/core";
import { ModalsProvider } from "@mantine/modals";
import { Notifications } from "@mantine/notifications";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import React from "react";
import ReactDOM from "react-dom/client";
import { BrowserRouter } from "react-router-dom";

import App from "./App";
import { APP_BRANDING } from "./appChannel";
import { alphaPurple, betaBlue } from "./channelPalette";
import { isTauriApp } from "./downloads";
import { AppUpdateProvider } from "./components/AppUpdateCoordinator";
import { BetaInstallProvider } from "./components/BetaInstallCoordinator";
import { isTransientApiError } from "./apiRetryPolicy";
import {
  configureStartupQueryDefaults,
  startupQueryPersistence,
} from "./startupQueryPersistence";

const channelTheme =
  APP_BRANDING.channel === "beta"
    ? {
        colors: { betaBlue },
        primaryShade: { light: 7, dark: 6 } as const,
      }
    : APP_BRANDING.channel === "alpha"
      ? {
          colors: { alphaPurple },
          primaryShade: { light: 7, dark: 6 } as const,
        }
      : {};

const theme = createTheme({
  primaryColor: APP_BRANDING.primaryColor,
  ...channelTheme,
  defaultRadius: "md",
  // Let a click on the preview reach the ColorInput that opens its picker.
  components: { ColorInput: { defaultProps: { leftSectionPointerEvents: "none" } } },
});

const queryClient = new QueryClient({
  defaultOptions: {
    queries: {
      // The desktop window is intentionally displayed before its Python
      // sidecar is ready. Retry connectivity and transient server failures,
      // but surface permanent client/application errors immediately.
      retry: (failureCount, error) =>
        isTransientApiError(error) && failureCount < 30,
      retryDelay: 250,
      refetchOnWindowFocus: false,
    },
  },
});

configureStartupQueryDefaults(queryClient);
startupQueryPersistence.restore(queryClient);
startupQueryPersistence.start(queryClient);

async function betaBootstrapGateRequired(): Promise<boolean> {
  if ((APP_BRANDING.channel !== "beta" && APP_BRANDING.channel !== "alpha") || !isTauriApp()) {
    return false;
  }
  try {
    const { invoke } = await import("@tauri-apps/api/core");
    if (APP_BRANDING.channel === "beta") {
      return await invoke<boolean>("beta_bootstrap_gate_required");
    }
    return await invoke<boolean>("alpha_bootstrap_gate_required");
  } catch {
    // Fail closed on the first render. The coordinator's backend status
    // request provides the actionable error and recovery controls.
    return true;
  }
}

function renderApp(gateRequired: boolean): void {
  ReactDOM.createRoot(document.getElementById("root")!).render(
    <React.StrictMode>
      <ColorSchemeScript defaultColorScheme="auto" />
      <QueryClientProvider client={queryClient}>
        <MantineProvider theme={theme} defaultColorScheme="auto">
          <ModalsProvider>
            <Notifications position="bottom-right" />
            <BrowserRouter>
              <AppUpdateProvider>
                <BetaInstallProvider>
                  <App betaBootstrapGateRequired={gateRequired} />
                </BetaInstallProvider>
              </AppUpdateProvider>
            </BrowserRouter>
          </ModalsProvider>
        </MantineProvider>
      </QueryClientProvider>
    </React.StrictMode>,
  );
}

void betaBootstrapGateRequired().then(renderApp);
