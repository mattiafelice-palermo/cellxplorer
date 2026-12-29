import {
  ActionIcon,
  Alert,
  AppShell,
  Badge,
  Button,
  Center,
  Code,
  Group,
  Loader,
  NavLink,
  Paper,
  ScrollArea,
  Stack,
  Divider,
  Text,
  Title,
  Tooltip,
} from "@mantine/core";
import { notifications } from "@mantine/notifications";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import {
  IconAlertTriangle,
  IconChartLine,
  IconDatabase,
  IconFolder,
  IconFolderOpen,
  IconLayoutSidebar,
  IconMinus,
  IconSettings,
  IconPlus,
  IconUpload,
} from "@tabler/icons-react";
import { Component, lazy, Suspense, useCallback, useEffect, useRef, useState, type ReactNode } from "react";
import { Route, Routes, useLocation, useNavigate } from "react-router-dom";

import {
  get,
  post,
  ApiError,
  type AutomationPauseState,
  type DatabaseStatus,
  type SourceCheckJob,
} from "./api";
import { BackgroundActivityController } from "./components/BackgroundActivityController";
import { CommandPaletteDialog, DiagnosticsDialog, LinkedAnalysisDialog, PluginInstallDialog, preloadClosedDialogs } from "./closedDialogs";
import { DEV_DEEP_LINK_EVENT, appLinkKind } from "./analysisLink";
import { DownloadsButton } from "./components/DownloadsButton";
import { McpRenderHost } from "./features/mcp/McpRenderHost";
import { NavigationWarmupDebugButton } from "./components/NavigationWarmupDebugButton";
import { CacheWarmupCoordinator } from "./features/analyses/editor/artifacts/CacheWarmupCoordinator";
import { BetaBootstrapCoordinator } from "./components/BetaBootstrapCoordinator";
import { QuickSettingsMenu, PAUSE_QUERY_KEY } from "./components/QuickSettingsMenu";
import { WhatsNewCoordinator } from "./components/WhatsNewCoordinator";
import {
  interfaceScale, MAX_UI_ZOOM, MIN_UI_ZOOM, readWorkspaceStyle, readZoomPercent,
  saveWorkspaceStyle, saveZoomPercent, WorkspaceStyleContext,
} from "./workspaceStyle";
import { AnalysisWorkspaceTabs } from "./features/analyses/workspace/AnalysisWorkspaceTabs";
import { addDebugEvent, getDebugEvents } from "./debug";
import { CAPTION_HEIGHT, DesktopTitleBar, useDesktopCaption } from "./components/DesktopTitleBar";
import { isTauriApp } from "./downloads";
import { InvalidStartupStatus, startupStatusOptions } from "./startupStatus";
import { useLaunchSplash } from "./useLaunchSplash";
import { LibraryPage } from "./pages/LibraryPage";
import { ANALYSIS_LEAVE_EVENT, type AnalysisLeaveRequestDetail } from "./navigationEvents";
import { startupQueryPersistence } from "./startupQueryPersistence";
import { APP_BRANDING } from "./appChannel";
import { scheduleWebGlWarmup } from "./features/analyses/editor/plotting/plotWarmup";

const AnalysisWorkspaceContent = lazy(() =>
  import("./features/analyses/workspace/AnalysisWorkspaceContent").then((module) => ({
    default: module.AnalysisWorkspaceContent,
  })),
);
const InboxPage = lazy(() =>
  import("./pages/InboxPage").then((module) => ({ default: module.InboxPage })),
);
const ProjectsPage = lazy(() =>
  import("./pages/ProjectsPage").then((module) => ({ default: module.ProjectsPage })),
);
const SettingsPage = lazy(() =>
  import("./pages/SettingsPage").then((module) => ({ default: module.SettingsPage })),
);

function RouteLoadingFallback() {
  return (
    <Center h={320}>
      <Loader />
    </Center>
  );
}

let analysisEditorPrefetchStarted = false;
function prefetchAnalysisEditor(): void {
  if (analysisEditorPrefetchStarted) return;
  analysisEditorPrefetchStarted = true;
  void import("./features/analyses/workspace/AnalysisWorkspaceContent");
  void import("./features/analyses/editor/AnalysisEditor");
}

class RouteErrorBoundary extends Component<{ children: ReactNode; routeKey: string }, { error: Error | null }> {
  state: { error: Error | null } = { error: null };

  static getDerivedStateFromError(error: Error) {
    return { error };
  }

  componentDidCatch(error: Error) {
    addDebugEvent("route:error", { message: error.message, stack: error.stack });
  }

  componentDidUpdate(previous: { routeKey: string }) {
    if (previous.routeKey !== this.props.routeKey && this.state.error) {
      this.setState({ error: null });
    }
  }

  render() {
    if (this.state.error) {
      return (
        <Alert color="red" title="Page failed to render">
          <Code block>{this.state.error.stack ?? this.state.error.message}</Code>
        </Alert>
      );
    }
    return this.props.children;
  }
}

export default function App({
  betaBootstrapGateRequired,
}: {
  betaBootstrapGateRequired: boolean;
}) {
  const navigate = useNavigate();
  const location = useLocation();
  const queryClient = useQueryClient();
  const [debugOpen, setDebugOpen] = useState(false);
  const [whatsNewOpen, setWhatsNewOpen] = useState(false);
  const [bootstrapBlocking, setBootstrapBlocking] = useState(true);
  const openWhatsNew = useCallback(() => setWhatsNewOpen(true), []);
  const [paletteOpen, setPaletteOpen] = useState(false);
  // Spec 139: the last link from another program; its dialog starts over with every link.
  const [linkRequest, setLinkRequest] = useState<{ id: number; link: string } | null>(null);
  const [linkOpen, setLinkOpen] = useState(false);
  const linkBusy = useRef(false);
  const setLinkBusy = useCallback((busy: boolean) => { linkBusy.current = busy; }, []);
  const openAppLink = useCallback((link: string) => {
    if (linkBusy.current) {
      notifications.show({ message: "Finish or cancel the analysis being created, then open the new link again.", color: "orange" });
      return;
    }
    setLinkRequest((current) => ({ id: (current?.id ?? 0) + 1, link }));
    setLinkOpen(true);
    // The user just asked for this link. The tour was not dismissed, so it comes back at the next start.
    setWhatsNewOpen(false);
  }, []);
  useEffect(() => {
    if (!import.meta.env.DEV) return;
    // The desktop shell delivers links; a browser preview has none, so development may send one.
    const onLink = (event: Event) => openAppLink(String((event as CustomEvent).detail));
    window.addEventListener(DEV_DEEP_LINK_EVENT, onLink);
    return () => window.removeEventListener(DEV_DEEP_LINK_EVENT, onLink);
  }, [openAppLink]);
  const [navbarCollapsed, setNavbarCollapsed] = useState(false);
  const [workspaceStyle, setWorkspaceStyle] = useState(readWorkspaceStyle);
  const [zoomPercent, setZoomPercent] = useState(readZoomPercent);
  const uiZoom = interfaceScale(zoomPercent);
  const databaseStatus = useQuery(startupStatusOptions(
    (signal) => get<DatabaseStatus>("/api/database/status", { signal }),
  ));
  const customCaption = useDesktopCaption(databaseStatus.data?.compatible === true);
  const reportLaunchPhase = useLaunchSplash(databaseStatus.isPending, databaseStatus.data?.compatible === true);
  useEffect(() => {
    if (databaseStatus.data) {
      startupQueryPersistence.reconcile(queryClient, databaseStatus.data);
      if (databaseStatus.data.compatible) {
        // Populate every compact startup view, even when the user does not
        // visit it during this session. React Query deduplicates the request
        // for whichever page is already active.
        void Promise.allSettled([
          queryClient.prefetchQuery({
            queryKey: ["cells", ""],
            queryFn: () => get<unknown[]>("/api/cells"),
          }),
          queryClient.prefetchQuery({
            queryKey: ["analyses", ""],
            queryFn: () => get<unknown[]>("/api/analyses"),
          }),
          queryClient.prefetchQuery({
            queryKey: ["replicate-groups"],
            queryFn: () => get<unknown[]>("/api/replicate-groups"),
          }),
          queryClient.prefetchQuery({
            queryKey: ["tree"],
            queryFn: () => get<unknown>("/api/tree"),
          }),
        ]).then(() => startupQueryPersistence.flush(queryClient));
      }
    }
  }, [databaseStatus.data, queryClient]);
  useEffect(() => {
    if (databaseStatus.data?.compatible !== true || bootstrapBlocking) return;
    const idleIds: number[] = [];
    const whenIdle = (work: () => void, timeout: number) => {
      if ("requestIdleCallback" in window) idleIds.push(window.requestIdleCallback(work, { timeout }));
      else work();
    };
    // Spec 138 D4: after the first screen, fetch what the boot bundle leaves out.
    // The dialogs that start closed are small and come first, so an early Ctrl+K
    // finds its palette; the analysis editor and Plotly wait a little longer.
    whenIdle(preloadClosedDialogs, 1000);
    const timerId = window.setTimeout(() => whenIdle(prefetchAnalysisEditor, 4000), 2000);
    // Spec 122: compile Plotly's WebGL shaders later still, so the first plot opens faster.
    const cancelWarmup = scheduleWebGlWarmup();
    return () => {
      window.clearTimeout(timerId);
      if ("cancelIdleCallback" in window) idleIds.forEach((id) => window.cancelIdleCallback(id));
      cancelWarmup();
    };
  }, [databaseStatus.data?.compatible, bootstrapBlocking]);
  useEffect(() => {
    document.documentElement.style.removeProperty("zoom");
    document.documentElement.style.setProperty("--cellxplorer-ui-zoom", String(uiZoom));
    saveZoomPercent(zoomPercent);
    const timer = window.setTimeout(() => window.dispatchEvent(new Event("resize")), 60);
    return () => window.clearTimeout(timer);
  }, [uiZoom, zoomPercent]);
  const zoomLabel = zoomPercent + "%";
  const adjustZoom = useCallback((steps: number) => {
    setZoomPercent((current) => Math.min(MAX_UI_ZOOM, Math.max(MIN_UI_ZOOM, current + steps * 10)));
  }, []);
  useEffect(() => {
    const onKeyDown = (event: KeyboardEvent) => {
      if (document.getElementById("root")?.inert) return;
      if (!event.ctrlKey && !event.metaKey) return;
      const key = event.key.toLowerCase();
      // Ctrl+K opens global search, Ctrl+B toggles the sidebar. Both are safe
      // to capture while typing; Ctrl+A is deliberately left to "select all".
      if (key === "k") {
        event.preventDefault();
        setPaletteOpen((open) => !open);
        return;
      }
      if (key === "b") {
        event.preventDefault();
        setNavbarCollapsed((collapsed) => !collapsed);
        return;
      }
      if (!event.ctrlKey) return;
      if (event.key === "+" || event.key === "=") {
        event.preventDefault();
        adjustZoom(1);
      } else if (event.key === "-" || event.key === "_") {
        event.preventDefault();
        adjustZoom(-1);
      } else if (event.key === "0") {
        event.preventDefault();
        setZoomPercent(100);
      }
    };
    const onWheel = (event: WheelEvent) => {
      if (!event.ctrlKey) return;
      event.preventDefault();
      adjustZoom(event.deltaY < 0 ? 1 : -1);
    };
    window.addEventListener("keydown", onKeyDown, { capture: true });
    window.addEventListener("wheel", onWheel, { passive: false, capture: true });
    return () => {
      window.removeEventListener("keydown", onKeyDown, { capture: true });
      window.removeEventListener("wheel", onWheel, { capture: true });
    };
  }, [adjustZoom]);
  useEffect(() => {
    if (!isTauriApp()) return;
    let disposed = false;
    const cleanups: (() => void)[] = [];
    void import("@tauri-apps/api/event").then(async ({ listen }) => {
      const openPortableImport = (deepLink?: string) => {
        const params = new URLSearchParams({ portableImport: "1" });
        if (deepLink) {
          try {
            const source = new URL(deepLink).searchParams.get("source");
            if (source) params.set("portableSource", source);
          } catch {
            // Older links intentionally open the empty import modal.
          }
        }
        navigate(`/analyses?${params.toString()}`);
      };
      const unlistenPortableImport = await listen<string>(
        "portable-import-requested",
        (event) => openPortableImport(event.payload)
      );
      const unlistenAppLink = await listen<string>("app-link-requested", async (event) => {
        openAppLink(event.payload);
        // The shell also keeps the link for a cold start; taken here, a reload does not open it again.
        const { invoke } = await import("@tauri-apps/api/core");
        await invoke("take_pending_deep_link");
      });
      const unlistenCheck = await listen("tray-check-update", async () => {
        try {
          const job = await post<SourceCheckJob>("/api/cells/check-update-sources/jobs");
          queryClient.setQueryData(["source-check-job"], job);
          queryClient.invalidateQueries({ queryKey: ["background-jobs"] });
        } catch (error) {
          notifications.show({
            message: error instanceof Error ? error.message : "Could not start source maintenance.",
            color: "red",
          });
          const { invoke } = await import("@tauri-apps/api/core");
          await invoke("set_tray_status", { message: null });
        }
      });
      const unlistenQuit = await listen("tray-quit-requested", async () => {
        try {
          await post("/api/session/finish");
        } finally {
          const { invoke } = await import("@tauri-apps/api/core");
          await invoke("quit_app");
        }
      });
      if (disposed) {
        unlistenPortableImport();
        unlistenAppLink();
        unlistenCheck();
        unlistenQuit();
      } else {
        cleanups.push(unlistenPortableImport, unlistenAppLink, unlistenCheck, unlistenQuit);
      }
      const { invoke } = await import("@tauri-apps/api/core");
      const pending = await invoke<string | null>("take_pending_deep_link");
      if (pending && !disposed) {
        if (appLinkKind(pending)) openAppLink(pending);
        else openPortableImport(pending);
      }
    });
    return () => {
      disposed = true;
      cleanups.forEach((cleanup) => cleanup());
    };
  }, [navigate, openAppLink, queryClient]);
  const automationPause = useQuery({
    queryKey: PAUSE_QUERY_KEY,
    queryFn: () => get<AutomationPauseState>("/api/automation/pause"),
    enabled: databaseStatus.data?.compatible === true,
    refetchInterval: 60_000,
  });
  useEffect(() => {
    const onContextMenu = (event: MouseEvent) => {
      if (import.meta.env.DEV) return;
      const el = event.target as HTMLElement | null;
      if (
        el?.closest(
          "input, textarea, [contenteditable=''], [contenteditable='true'], [data-native-menu='true']",
        )
      ) {
        return;
      }
      event.preventDefault();
    };
    document.addEventListener("contextmenu", onContextMenu);
    return () => document.removeEventListener("contextmenu", onContextMenu);
  }, []);
  const guardedNavigate = useCallback((path: string) => {
    const event = new CustomEvent<AnalysisLeaveRequestDetail>(ANALYSIS_LEAVE_EVENT, {
      cancelable: true,
      detail: { proceed: () => navigate(path), reason: "navigate" },
    });
    if (window.dispatchEvent(event)) navigate(path);
  }, [navigate]);

  const openFolder = async (kind: "data" | "logs") => {
    try {
      const { invoke } = await import("@tauri-apps/api/core");
      await invoke("open_app_folder", { kind });
    } catch {
      notifications.show({ message: "Folder opening is available in the Windows application.", color: "orange" });
    }
  };
  // A paused retry is pending even though isLoading is false.
  if (databaseStatus.isError && !databaseStatus.data) {
    return (
      <>
        <Group h="100vh" justify="center" p="xl">
          <Alert
            color="red"
            title="Could not contact the CellXplorer backend"
            maw={680}
          >
            {databaseStatus.error instanceof InvalidStartupStatus
              ? "The local service returned an invalid database status."
              : databaseStatus.error instanceof ApiError && [401, 403].includes(databaseStatus.error.status)
                ? "The local service rejected this window’s credentials. Restart CellXplorer."
                : "The local service did not respond successfully. Database compatibility is still unknown."}
            <Group mt="sm" gap="xs">
              <Button onClick={() => void databaseStatus.refetch()}>Retry</Button>
              {isTauriApp() && <Button variant="default" leftSection={<IconFolderOpen size={16} />}
                onClick={() => void openFolder("logs")}>Open log folder</Button>}
            </Group>
          </Alert>
        </Group>
      </>
    );
  }

  if (databaseStatus.data && !databaseStatus.data.compatible) {
    const status = databaseStatus.data;
    const title =
      status.status === "database_too_new"
        ? "This database needs a newer CellXplorer"
        : status.status === "database_corrupt"
          ? "The database may be damaged"
          : status.status === "database_unrecognized"
            ? "This database is not recognized"
            : "The database could not be upgraded";
    return (
      <Group h="100vh" justify="center" p="xl" bg="light-dark(var(--mantine-color-gray-0), var(--mantine-color-dark-6))">
        <Paper withBorder p="xl" maw={760} w="100%">
          <Stack gap="lg">
            <Group gap="sm">
              <IconAlertTriangle
                size={30}
                color="var(--mantine-color-orange-6)"
              />
              <div>
                <Title order={2}>{title}</Title>
                <Text c="dimmed">
                  Your database has not been modified further.
                </Text>
              </div>
            </Group>
            <Alert color="orange">{status.message}</Alert>
            <Paper withBorder p="md" bg="light-dark(var(--mantine-color-gray-0), var(--mantine-color-dark-6))">
              <Stack gap={6}>
                <Group justify="space-between">
                  <Text size="sm" c="dimmed">Application version</Text>
                  <Code>{status.app_version}</Code>
                </Group>
                <Group justify="space-between">
                  <Text size="sm" c="dimmed">Database schema</Text>
                  <Code>{status.schema_revision ?? "Unversioned"}</Code>
                </Group>
                <Group justify="space-between">
                  <Text size="sm" c="dimmed">Supported schema</Text>
                  <Code>{status.supported_revision}</Code>
                </Group>
                {status.backup_path ? (
                  <Stack gap={4} mt="xs">
                    <Text size="sm" c="dimmed">Pre-migration backup</Text>
                    <Code block>{status.backup_path}</Code>
                  </Stack>
                ) : null}
              </Stack>
            </Paper>
            <Text size="sm">
              CellXplorer has disabled normal database operations to avoid
              damaging user data. Updating the application may be required for
              a newer schema; migration failures can be investigated from the
              logs.
            </Text>
            <Group>
              <Button
                variant="default"
                leftSection={<IconFolderOpen size={16} />}
                onClick={() => openFolder("data")}
              >
                Data folder
              </Button>
              <Button
                variant="default"
                leftSection={<IconFolderOpen size={16} />}
                onClick={() => openFolder("logs")}
              >
                Log folder
              </Button>
              <Button variant="light" onClick={() => window.location.reload()}>
                Retry
              </Button>
            </Group>
          </Stack>
        </Paper>
      </Group>
    );
  }

  const sidebarToggle = (
    <Tooltip label="Toggle sidebar (Ctrl+B)" withArrow>
      <ActionIcon
        variant="subtle"
        color="gray"
        aria-label="Toggle sidebar"
        onClick={() => setNavbarCollapsed((collapsed) => !collapsed)}
      >
        <IconLayoutSidebar size={18} />
      </ActionIcon>
    </Tooltip>
  );
  return (
    <AppShell
      className="cx-shell"
      data-workspace-style={workspaceStyle}
      header={{ height: 52 * uiZoom + (customCaption ? CAPTION_HEIGHT : 0) }}
      navbar={{
        width: 255 * uiZoom,
        breakpoint: "xs",
        collapsed: { desktop: navbarCollapsed, mobile: navbarCollapsed },
      }}
      padding={0}
    >
      <CacheWarmupCoordinator
        enabled={
          databaseStatus.data?.compatible === true && !automationPause.data?.paused
        }
      />
      {databaseStatus.data?.compatible === true ? <McpRenderHost /> : null}
      <BetaBootstrapCoordinator
        backendReady={databaseStatus.data?.compatible === true}
        onLaunchPhase={reportLaunchPhase}
        gateRequiredOnLaunch={betaBootstrapGateRequired}
        onBlockingChange={setBootstrapBlocking}
      />
      <WhatsNewCoordinator opened={whatsNewOpen} onOpen={openWhatsNew} onClose={() => setWhatsNewOpen(false)}
        bootstrapBlocking={bootstrapBlocking || linkOpen} gateRequiredOnLaunch={betaBootstrapGateRequired}
        ready={databaseStatus.data?.compatible === true} version={databaseStatus.data?.app_version ?? null}
        onTrySearch={() => guardedNavigate("/settings/file-search")} />
      <AppShell.Header withBorder={false} className="cx-app-header">
        {customCaption && <DesktopTitleBar>{sidebarToggle}</DesktopTitleBar>}
        <Group
          className="cellxplorer-scaled-surface"
          h={52}
          px="md"
          justify="space-between"
          style={{ zoom: uiZoom, width: "100%" }}
        >
          <Group gap="xs">
            {!customCaption && sidebarToggle}
            <span
              aria-hidden="true"
              style={{
                width: 24, height: 24, display: "block",
                mask: 'url("/app-icon.png") center / contain no-repeat',
                background: "var(--mantine-primary-color-5)",
              }}
            />
            <Group gap={6} wrap="nowrap" align="center">
              <Title order={4}>{APP_BRANDING.headerTitle}</Title>
              {APP_BRANDING.badgeLabel ? (
                <Badge size="sm" color={APP_BRANDING.primaryColor} variant="filled" radius="sm" className="cx-channel-badge">
                  {APP_BRANDING.badgeLabel}
                </Badge>
              ) : null}
            </Group>
          </Group>
          <Group gap="xs">
            <BackgroundActivityController
              enabled={databaseStatus.data?.compatible === true}
              databaseId={databaseStatus.data?.compatible ? databaseStatus.data.database_instance_id : null}
              onNavigate={guardedNavigate}
            />
            <NavigationWarmupDebugButton />
            <DownloadsButton />
            <QuickSettingsMenu
              workspaceStyle={workspaceStyle}
              onWorkspaceStyleChange={(style) => {
                setWorkspaceStyle(style);
                saveWorkspaceStyle(style);
              }}
              onOpenDebug={() => setDebugOpen(true)}
              onOpenWhatsNew={openWhatsNew}
              onOpenUpdateSettings={() => guardedNavigate("/settings/updates")}
              suppressUpdateBubble={bootstrapBlocking || whatsNewOpen}
            />
          </Group>
        </Group>
      </AppShell.Header>

      <AppShell.Navbar p={0} withBorder={false} className="cx-navigation">
        <div
          className="cellxplorer-scaled-surface"
          style={{
            zoom: uiZoom,
            width: "100%",
            flex: 1,
            minHeight: 0,
            padding: "var(--mantine-spacing-xs)",
            display: "flex",
            flexDirection: "column",
          }}
        >
          <ScrollArea className="cx-primary-navigation" type="auto" scrollbars="y" style={{ flex: 1 }}>
          <NavLink
            className="database-nav-link"
            label="Cell Database"
            leftSection={<IconDatabase size={16} />}
            rightSection={(
              <Tooltip label="Load cells" withArrow openDelay={0} closeDelay={0}>
                <ActionIcon
                  size="sm"
                  className="database-nav-action"
                  variant="light"
                  color="teal"
                  aria-label="Load cells"
                  tabIndex={0}
                  style={{ border: "1px solid color-mix(in srgb, var(--mantine-primary-color-6) 50%, transparent)" }}
                  onClick={(event) => { event.stopPropagation(); guardedNavigate("/?loadCells=1"); }}
                ><IconUpload size={15} /></ActionIcon>
              </Tooltip>
            )}
            active={location.pathname === "/"}
            onClick={() => guardedNavigate("/")}
          />
          <NavLink
            className="database-nav-link"
            label="Analysis Database"
            leftSection={<IconChartLine size={16} />}
            rightSection={(
              <Tooltip label="Create analysis" withArrow openDelay={0} closeDelay={0}>
                <ActionIcon
                  size="sm"
                  className="database-nav-action"
                  variant="light"
                  color="teal"
                  aria-label="Create analysis"
                  tabIndex={0}
                  style={{ border: "1px solid color-mix(in srgb, var(--mantine-primary-color-6) 50%, transparent)" }}
                  onClick={(event) => { event.stopPropagation(); guardedNavigate("/analyses?new=1"); }}
                ><IconPlus size={15} /></ActionIcon>
              </Tooltip>
            )}
            active={location.pathname === "/analyses"}
            onMouseEnter={prefetchAnalysisEditor}
            onFocus={prefetchAnalysisEditor}
            onClick={() => guardedNavigate("/analyses")}
          />
          <NavLink
            label="Projects"
            leftSection={<IconFolder size={16} />}
            active={location.pathname === "/projects"}
            onClick={() => guardedNavigate("/projects")}
          />
          </ScrollArea>
          <Divider my="xs" />
          <Group wrap="nowrap" gap="xs">
            <NavLink
              flex={1}
              label="Settings"
              leftSection={<IconSettings size={16} />}
              active={location.pathname.startsWith("/settings")}
              onClick={() => guardedNavigate("/settings")}
            />
            <Group role="group" aria-label="Interface zoom" className="cx-interface-zoom" gap={0} wrap="nowrap">
              <Tooltip label="Zoom out (Ctrl + Minus)" withArrow>
                <ActionIcon variant="subtle" color="gray" aria-label="Zoom out interface"
                  disabled={zoomPercent <= MIN_UI_ZOOM} onClick={() => adjustZoom(-1)}>
                  <IconMinus size={16} />
                </ActionIcon>
              </Tooltip>
              <Tooltip label="Reset zoom to 100% (Ctrl + 0)" withArrow>
                <Button variant="subtle" color="gray" size="xs" w={52} px={0}
                  aria-label={zoomLabel + " interface zoom. Reset to 100%"}
                  onClick={() => setZoomPercent(100)}>
                  {zoomLabel}
                </Button>
              </Tooltip>
              <Tooltip label="Zoom in (Ctrl + Plus)" withArrow>
                <ActionIcon variant="subtle" color="gray" aria-label="Zoom in interface"
                  disabled={zoomPercent >= MAX_UI_ZOOM} onClick={() => adjustZoom(1)}>
                  <IconPlus size={16} />
                </ActionIcon>
              </Tooltip>
            </Group>
          </Group>
        </div>
      </AppShell.Navbar>

      <AppShell.Main className="cx-page-scroll" tabIndex={0} aria-label="Workspace">
        <div
          className="cellxplorer-scaled-surface"
          style={{
            zoom: uiZoom,
            width: "100%",
            padding: "var(--mantine-spacing-md)",
          }}
        >
          {location.pathname.startsWith("/analyses") ? <AnalysisWorkspaceTabs /> : null}
          <RouteErrorBoundary routeKey={location.pathname}>
            <Suspense fallback={<RouteLoadingFallback />}>
              <Routes>
                <Route path="/" element={
                  <WorkspaceStyleContext.Provider value={workspaceStyle}>
                    <LibraryPage />
                  </WorkspaceStyleContext.Provider>
                } />
                <Route path="/inbox" element={<InboxPage />} />
                <Route path="/projects" element={<ProjectsPage />} />
                <Route path="/analyses/*" element={<AnalysisWorkspaceContent />} />
                <Route path="/settings" element={<SettingsPage />} />
                <Route path="/settings/file-search" element={<SettingsPage />} />
                <Route path="/settings/monitoring" element={<SettingsPage />} />
                <Route path="/settings/metadata" element={<SettingsPage />} />
                <Route path="/settings/plots" element={<SettingsPage />} />
                <Route path="/settings/desktop" element={<SettingsPage />} />
                <Route path="/settings/updates" element={<SettingsPage />} />
                <Route path="/settings/notifications" element={<SettingsPage />} />
                <Route path="/settings/ai-connection" element={<SettingsPage />} />
                <Route path="/settings/plugins" element={<SettingsPage />} />
                <Route path="/settings/performance" element={<SettingsPage />} />
                <Route path="/settings/cache" element={<SettingsPage />} />
                <Route path="/settings/activity" element={<SettingsPage />} />
              </Routes>
            </Suspense>
          </RouteErrorBoundary>
        </div>
      </AppShell.Main>

      {paletteOpen ? (
        <CommandPaletteDialog.Component opened={paletteOpen} onClose={() => setPaletteOpen(false)} />
      ) : null}
      {/* A link can start the application: its dialog waits until the backend answers. */}
      {linkRequest && !bootstrapBlocking && databaseStatus.data?.compatible === true ? appLinkKind(linkRequest.link) === "install-plugin" ? (
        <PluginInstallDialog.Component opened={linkOpen} request={linkRequest} onClose={() => setLinkOpen(false)} />
      ) : (
        <LinkedAnalysisDialog.Component
          opened={linkOpen}
          request={linkRequest}
          onClose={() => setLinkOpen(false)}
          onCreated={(id: number) => guardedNavigate(`/analyses/${id}`)}
          onBusyChange={setLinkBusy}
        />
      ) : null}
      {debugOpen ? (
        <DiagnosticsDialog.Component
          opened={debugOpen}
          onClose={() => setDebugOpen(false)}
          debugContext={{
            route: location.pathname,
            href: window.location.href,
            userAgent: navigator.userAgent,
            events: getDebugEvents(),
          }}
        />
      ) : null}
    </AppShell>
  );
}
