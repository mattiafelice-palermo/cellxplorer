import { newImportJobToken } from "../importProgress";
import { useImportJobProgress } from "../useImportJobProgress";
import { reviewCheckNote } from "../importReviewPolicy";
import { reviewFolderMembers, materializeFolderSelection } from "../importFolderTree";
import { ImportedSourceIdentity } from "./ImportedSourceIdentity";
import { MprReadingHelp, RegisteredFileInfo } from "./ImportPickerInfo";
import { importedSourceLabel, renamedImportedCells, subscribeImportedCellNames } from "../importedSourceIdentity";
import {
  ActionIcon,
  Alert,
  Box,
  Button,
  Center,
  CloseButton,
  Checkbox,
  Group,
  Loader,
  NumberInput,
  Paper,
  Popover,
  Progress,
  RangeSlider,
  ScrollArea,
  SegmentedControl,
  Skeleton,
  Stack,
  Text,
  TextInput,
  Tooltip,
  UnstyledButton,
} from "@mantine/core";
import { notifications } from "@mantine/notifications";
import { useDelayedFlag } from "../useDelayedFlag";
import {
  listingIsStale,
  OPENING_FOLDER_NOTICE_DELAY_MS,
  openingFolderText,
  QUICK_ACCESS_PLACEHOLDER_ROWS,
  showQuickAccessPlaceholder,
} from "../importListingPolicy";
import {
  importSourceVersion, importSourcePathKey, importSourceRejection,
  recordImportSourceRejection, pruneRejectedImportSelection, ImportSourceRejectedError,
  resetImportSourceRejections,
  type ImportSourceRejection,
} from "../importSourceReadability";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useElementSize } from "@mantine/hooks";
import {
  IconArrowDown,
  IconArrowLeft,
  IconArrowRight,
  IconArrowUp,
  IconAlertTriangle,
  IconChevronDown,
  IconChevronRight,
  IconClock,
  IconDeviceDesktop,
  IconCloud,
  IconFile,
  IconFilter,
  IconFolder,
  IconHome,
  IconPin,
  IconPinnedOff,
  IconRefresh,
  IconSearch,
  IconX,
} from "@tabler/icons-react";
import {
  useCallback,
  useEffect,
  useMemo,
  useRef,
  useState,
  type KeyboardEvent,
  type PointerEvent as ReactPointerEvent,
  type CSSProperties,
  type ReactNode,
  type SetStateAction,
} from "react";

import {
  ApiError,
  type MprReadMode,
  ImportBrowseEntry,
  type ImportFolderFile,
  type ImportFolderSelectionResult,
  ImportBrowseResult,
  ImportNavigationResult,
  ImportQuickAccessItem,
  ImportInspectResult,
  ImportPreview,
  get,
  post,
  previewQuickNewareExcel,
  put,
} from "../api";
import { ImportModalPrimaryActions, ImportModalShell } from "./ImportModalShell";
import { ImportSelectionReview } from "./ImportSelectionReview";
import { ImportPickerHelp } from "./ImportPickerHelp";
import { IndexedSourceSearch } from "./IndexedSourceSearch";
import { mergeIndexedSelection, type IndexedFile } from "../importSearch";
import {
  DEFAULT_IMPORT_SOURCE_PREVIEW_PREFERENCES,
  ImportSourcePreview,
  type ImportSourcePreviewPreferences,
} from "./ImportSourcePreview";
import {
  folderSelectionState,
  importMemberPaths,
  clampImportBrowserLeftPaneWidth,
  importShownSelectionState,
  importKeyboardAction,
  importRowAction,
  isImportFolderCheckboxDisabled,
  resetImportBrowserNavigation,
  toggleImportShownSelection,
  toggleImportFileSelection,
  toggleImportRowSelection,
  isImportFileSelected,
  toggleImportFolderSelection,
  isImportPathDescendant,
  IMPORT_BROWSER_LEFT_PANE_MAX,
  IMPORT_BROWSER_LEFT_PANE_MIN,
} from "../importBrowserSelection";
import {
  importPathsEqual,
  shouldEnterImportPathEdit,
} from "../importPathBreadcrumbs";
import {
  EMPTY_IMPORT_FOLDER_HISTORY,
  nextImportFolder,
  previousImportFolder,
  recordImportFolderNavigation,
  type ImportFolderHistory,
  type ImportFolderHistoryMove,
} from "../importFolderHistory";
import { placeImportPathCaretAtEnd } from "../importPathDisplay";
import { ImportPathBreadcrumbBar, ImportPathEditor } from "./ImportAddressBar";
import {
  importStillUnreachableText,
  importUnreachableFolderText,
  START_FOLDER_RETRY_DELAY_MS,
  startFolderFailureAction,
  type UnreachableFolderReason,
} from "../importRememberedFolder";
import { isOnlineOnlyEntry, ONLINE_ONLY_EXPLANATION, ONLINE_ONLY_LABEL, onlineOnlyPreviewSize, OnlineOnlyRefusedError, previewNeedsFreshCloudCheck, previewRefusal } from "../cloudFiles";
import { ONLINE_ONLY_ICON_COLOR } from "../cloudFiles";
import { OnlineOnlyFileIcon, useOnlineOnlyAutoDownload } from "./OnlineOnlyDownload";
import {
  EMPTY_IMPORT_BROWSER_FILTERS,
  filterAndSortImportEntries,
  heldImportEntries,
  importCheckingText,
  importLeftOutText,
  importEntryExtension,
  importHeaderError,
  importEntrySupplier,
  nextImportBrowserSort,
  prioritizeImportHeaderHintPaths,
  type ImportBrowserFilters,
  type ImportBrowserSort,
  type ImportBrowserSortKey,
  type ImportHeaderHint,
} from "../importFilePickerPolicy";

import { canTryPermissiveMpr, mprReadModeForPath, withMprReadMode, type MprReadModes } from "../mprReadMode";

/** Spec 129: each tab of Load cells keeps its own selection. */
export type ImportSelectionScope = "folder" | "indexed";

export type ImportSourceSelection = {
  /** The tab the selection was made in; Back returns to it. */
  scope?: ImportSelectionScope;
  reviewedFiles?: ImportFolderFile[];
  readModes?: MprReadModes;
  filePaths: string[];
  folderPaths: string[];
};

function formatMegabytes(bytes: number) {
  return `${new Intl.NumberFormat(undefined, { maximumFractionDigits: 2 }).format(bytes / (1024 * 1024))} MB`;
}

function moveRangeHandleOnTrack(
  event: ReactPointerEvent<HTMLDivElement>,
  min: number,
  max: number,
  step: number,
  value: [number, number],
  onChange: (next: [number, number]) => void,
) {
  const target = event.target;
  if (!(target instanceof HTMLElement) || target.closest('[role="slider"]')) return;
  const root = event.currentTarget;
  const track = root.querySelector<HTMLElement>('[class*="trackContainer"]') ?? root;
  const bounds = track.getBoundingClientRect();
  if (bounds.width <= 0) return;
  event.preventDefault();
  event.stopPropagation();
  const ratio = Math.max(0, Math.min(1, (event.clientX - bounds.left) / bounds.width));
  const stepped = min + Math.round(((min + ratio * (max - min)) - min) / step) * step;
  const point = Math.max(min, Math.min(max, Number(stepped.toFixed(6))));
  const handleIndex = Math.abs(point - value[0]) <= Math.abs(point - value[1]) ? 0 : 1;
  onChange(handleIndex === 0
    ? [Math.min(point, value[1]), value[1]]
    : [value[0], Math.max(point, value[0])]);
}

const NO_ENTRIES: readonly ImportBrowseEntry[] = [];
const IMPORT_BROWSER_HEADER_HEIGHT = 38;
const IMPORT_BROWSER_ENTRY_ROW_HEIGHT = 38;
const IMPORT_BROWSER_SCROLLBAR_SIZE = 12;
const IMPORT_BROWSER_VISIBLE_ROWS = 8;
const IMPORT_BROWSER_VIEWPORT_HEIGHT = IMPORT_BROWSER_HEADER_HEIGHT
  + IMPORT_BROWSER_ENTRY_ROW_HEIGHT * IMPORT_BROWSER_VISIBLE_ROWS
  + IMPORT_BROWSER_SCROLLBAR_SIZE;
const IMPORT_BROWSER_ROW_OVERSCAN = 8;
const IMPORT_LAST_FOLDER_STORAGE_KEY = "cellxplorer-import-last-folder";
const IMPORT_BROWSER_COLUMN_MIN_WIDTH: Record<ImportBrowserSortKey, number> = {
  name: 190,
  extension: 112,
  supplier: 90,
  protocol: 95,
  size: 90,
  modified: 140,
};
const IMPORT_BROWSER_COLUMN_LABELS: Record<ImportBrowserSortKey, string> = {
  name: "Name",
  extension: "Extension",
  supplier: "Supplier",
  protocol: "Protocol",
  size: "Size",
  modified: "Modified",
};

export function ImportFilesystemPickerModal({
  opened,
  loading,
  progress,
  onClose,
  onCancelLoading,
  onConfirm,
  mode = "files",
  initialPath,
  initialSelection,
  selectionKey,
  onFolderConfirm,
  folderPurpose = "monitor",
  initialScope = "folder",
  escapeBlocked = false,
}: {
  opened: boolean;
  loading: boolean;
  progress?: ReactNode;
  onClose: () => void;
  onCancelLoading?: () => void;
  onConfirm?: (selection: ImportSourceSelection) => void;
  mode?: "files" | "folder";
  initialPath?: string | null;
  initialSelection?: ImportSourceSelection | null;
  selectionKey?: number;
  onFolderConfirm?: (path: string) => void;
  folderPurpose?: "monitor" | "search" | "source";
  initialScope?: "folder" | "indexed";
  /** A dialog the caller shows on top (such as the online-only download question) owns Escape. */
  escapeBlocked?: boolean;
}) {
  const queryClient = useQueryClient();
  const [readModes, setReadModes] = useState<MprReadModes>(initialSelection?.readModes ?? {});
  const readModesRef = useRef(readModes);
  readModesRef.current = readModes;
  const sourceEntry = (entry: ImportBrowseEntry) => withMprReadMode(entry, readModes);
  const [sourceRejections, setSourceRejections] = useState<Map<string, ImportSourceRejection>>(new Map());
  const sourceRejectionsRef = useRef(sourceRejections);
  sourceRejectionsRef.current = sourceRejections;
  const knownSourceEntries = useRef(new Map<string, ImportBrowseEntry>());
  const knownSourceInputsRef = useRef<readonly unknown[]>([]);
  const [readabilityRefreshEpoch, setReadabilityRefreshEpoch] = useState(0);
  const readabilityRefreshEpochRef = useRef(0);
  const startScope: ImportSelectionScope = initialSelection?.scope ?? initialScope;
  const [indexedScope, setIndexedScope] = useState(startScope === "indexed");
  const scopeKey: ImportSelectionScope = indexedScope ? "indexed" : "folder";
  const scopeRef = useRef(scopeKey);
  scopeRef.current = scopeKey;
  const [searchDialogOpen, setSearchDialogOpen] = useState(false);
  const [searchPopupOpen, setSearchPopupOpen] = useState(false);
  const [indexedPreviewEntry, setIndexedPreviewEntry] = useState<IndexedFile | null>(null);
  const [searchPanelTab, setSearchPanelTab] = useState("filters");
  const [searchFilterHost, setSearchFilterHost] = useState<HTMLDivElement | null>(null);
  const [searchFilterCount, setSearchFilterCount] = useState(0);
  const [requestedPath, setRequestedPath] = useState<string | null>(() =>
    typeof window === "undefined" ? null : window.localStorage.getItem(IMPORT_LAST_FOLDER_STORAGE_KEY),
  );
  // Spec 129 D: the remembered folder is probed with a short bound; a folder
  // the user opens is never probed.
  // Set from the first render, as the open effect would, so the first request
  // is already the bounded probe and the loader says so from its first frame.
  const [rememberedProbePath, setRememberedProbePath] = useState<string | null>(() =>
    mode === "files" && !initialPath && typeof window !== "undefined"
      ? window.localStorage.getItem(IMPORT_LAST_FOLDER_STORAGE_KEY)
      : null,
  );
  const [dismissedUnreachable, setDismissedUnreachable] = useState<string | null>(null);
  // A Retry that finds the folder still unreachable says so, or it looks as if nothing ran.
  const [unreachableRetried, setUnreachableRetried] = useState(false);
  // Spec 129.1 A: the folder the dialog opened by itself failed to list, so
  // the default folder stands in for it with the orange notice.
  const [startFailure, setStartFailure] = useState<{ path: string; reason: UnreachableFolderReason } | null>(null);
  const [startRetryPending, setStartRetryPending] = useState(false);
  const startRetriesRef = useRef(0);
  const startRememberedRef = useRef(false);
  // The first listing waits for the opening reset below, so the remembered
  // folder is always requested with its bounded probe.
  const [browseReady, setBrowseReady] = useState(false);
  // Spec 129 I: online-only files the user agreed to download for a preview,
  // Importing them asks in the caller, after list-sources (useOnlineOnlyImportGate).
  const [previewDownloadAllowed, setPreviewDownloadAllowed] = useState<ReadonlySet<string>>(new Set());
  const [onlineOnlyAutoDownload] = useOnlineOnlyAutoDownload();
  // Spec 131 C: the committed path only; the typing draft lives in ImportPathEditor.
  const [pathInput, setPathInput] = useState("");
  const [pathEditing, setPathEditing] = useState(false);
  const [pendingPathEditTarget, setPendingPathEditTarget] = useState<string | null>(null);
  const [pathEditError, setPathEditError] = useState<string | null>(null);
  const pathInputRef = useRef<HTMLInputElement>(null);
  const lastValidPathRef = useRef<string | null>(null);
  const lastSuccessfulBrowseRef = useRef<ImportBrowseResult | null>(null);
  const [folderHistory, setFolderHistory] = useState<ImportFolderHistory>(EMPTY_IMPORT_FOLDER_HISTORY);
  const historyMoveRef = useRef<ImportFolderHistoryMove | null>(null);
  const historyInitialRequestRef = useRef<{ path: string | null } | null>(null);
  const [search, setSearch] = useState("");
  const [fileFilters, setFileFilters] = useState<ImportBrowserFilters>(EMPTY_IMPORT_BROWSER_FILTERS);
  const [fileSort, setFileSort] = useState<ImportBrowserSort>({ key: "name", direction: "asc" });
  const [headerHints, setHeaderHints] = useState<Map<string, ImportHeaderHint>>(new Map());
  useEffect(() => {
    if (!opened) return;
    return subscribeImportedCellNames(queryClient, names => {
      setHeaderHints(current => new Map([...current].map(([path, hint]) => [path, { ...hint, cells: renamedImportedCells(hint.cells, names) }])));
      setIndexedPreviewEntry(current => current ? { ...current, cells: renamedImportedCells(current.cells, names) } : current);
    });
  }, [opened, queryClient]);
  const [columnWidths, setColumnWidths] = useState<Record<ImportBrowserSortKey, number>>({
    name: 360, extension: 120, supplier: 115, protocol: 125, size: 100, modified: 165,
  });
  const [showFolders, setShowFolders] = useState(true);
  const [hideUnavailable, setHideUnavailable] = useState(false);
  const [headerFilter, setHeaderFilter] = useState<ImportBrowserSortKey | null>(null);
  const [headerFilterSearch, setHeaderFilterSearch] = useState("");
  const headerHintInFlight = useRef(new Set<string>());
  const headerHintFailed = useRef(new Set<string>());
  // Bumped when a check request fails, so files held for it are released.
  const [headerHintFailures, setHeaderHintFailures] = useState(0);
  const headerHintDirectory = useRef<string | null>(null);
  const headerHintGeneration = useRef(0);
  const tableRootRef = useRef<HTMLDivElement>(null);
  const entryViewportRef = useRef<HTMLDivElement>(null);
  const pendingRevealRef = useRef<{ path: string; folder: string } | null>(null);
  const [entryScrollTop, setEntryScrollTop] = useState(0);
  // Spec 129: "This folder" and "Search indexed locations" are separate ways in. Each
  // keeps its own selection, and Continue imports only the selection of the tab shown.
  const [selections, setSelections] = useState<Record<ImportSelectionScope, Map<string, ImportBrowseEntry>>>(() => {
    const entries = [
      ...(initialSelection?.filePaths ?? []).map((path) => ({
        path,
        name: path.split(/[\\/]/).pop() || path,
        kind: "file" as const,
        size: null,
        modified_at: null,
      })),
      ...(initialSelection?.folderPaths ?? []).map((path) => ({
        path,
        name: path.split(/[\\/]/).pop() || path,
        kind: "folder" as const,
        size: null,
        modified_at: null,
      })),
    ];
    const restored = new Map(entries.map((entry) => [entry.path, entry]));
    return startScope === "indexed" ? { folder: new Map(), indexed: restored } : { folder: restored, indexed: new Map() };
  });
  const selected = selections[scopeKey];
  /** Updates one tab's selection: the tab shown unless `scope` names another. */
  const setRawSelected = useCallback((update: SetStateAction<Map<string, ImportBrowseEntry>>, scope?: ImportSelectionScope) => {
    const target = scope ?? scopeRef.current;
    setSelections((current) => {
      const next = typeof update === "function" ? update(current[target]) : update;
      return next === current[target] ? current : { ...current, [target]: next };
    });
  }, []);
  const setSelected = useCallback((update: SetStateAction<Map<string, ImportBrowseEntry>>, scope?: ImportSelectionScope) => {
    setRawSelected((current) => pruneRejectedImportSelection(
      new Map([...mergeIndexedSelection(new Map(), typeof update === "function" ? update(current) : update)].map(([path, entry]) => [path, withMprReadMode(entry, readModesRef.current)])),
      sourceRejectionsRef.current,
    ), scope);
  }, [setRawSelected]);
  /** Applies a change that holds whichever tab a file was selected in. */
  const setEverySelected = useCallback((update: (current: Map<string, ImportBrowseEntry>) => Map<string, ImportBrowseEntry>) => {
    setSelected(update, "folder");
    setSelected(update, "indexed");
  }, [setSelected]);
  const rejectSource = useCallback((rejection: ImportSourceRejection) => {
    const observed = knownSourceEntries.current.get(importSourcePathKey(rejection.path));
    const entry = observed ? withMprReadMode(observed, readModesRef.current) : undefined;
    const next = recordImportSourceRejection(sourceRejectionsRef.current,
      { ...rejection, requestGeneration: readabilityRefreshEpoch }, entry, readabilityRefreshEpochRef.current);
    sourceRejectionsRef.current = next;
    setSourceRejections(next);
  }, [readabilityRefreshEpoch]);
  useEffect(() => {
    setEverySelected((current) => pruneRejectedImportSelection(current, sourceRejections));
  }, [sourceRejections, setEverySelected]);
  const [reviewOpen, setReviewOpen] = useState(false);
  const [reviewOrigins, setReviewOrigins] = useState(() => new Map(
    (initialSelection?.reviewedFiles ?? []).map(file => [importSourcePathKey(file.path!), file]),
  ));
  const [scanNote, setScanNote] = useState<string | null>(null);
  const reviewMembers = useMemo(() => reviewFolderMembers(reviewOrigins.values()), [reviewOrigins]);
  const selectedFolders = useMemo(() => [...selected.values()].filter(entry => entry.kind === "folder").map(entry => entry.path), [selected]);
  const scanFolders = useMemo(() => selectedFolders.filter(path =>
    !selectedFolders.some(parent => isImportPathDescendant(parent, path))), [selectedFolders]);
  // Spec 129.1 B: one job token per scan, so the panel can show its running count.
  const [scanToken, setScanToken] = useState<string | null>(null);
  const scan = useQuery({
    queryKey: ["import-selection-review", scanFolders],
    enabled: opened && reviewOpen && scanFolders.length > 0,
    retry: false, gcTime: 0, refetchOnWindowFocus: false,
    queryFn: async ({ signal }) => {
      const token = newImportJobToken();
      setScanToken(token);
      const cancel = () => { void post("/api/background-jobs/by-token/" + encodeURIComponent(token) + "/cancel").catch(() => {}); };
      signal.addEventListener("abort", cancel, { once: true });
      try {
        // Find files only: a file whose type needs a look inside is checked
        // once, at Continue (Spec 129.1 B).
        return await post<ImportFolderSelectionResult>("/api/imports/list-sources", {
          folder_paths: scanFolders, file_paths: [], screen_sources: true, check_contents: false, job_token: token,
        }, { signal });
      } finally { signal.removeEventListener("abort", cancel); }
    },
  });
  const scanRunning = opened && reviewOpen && scanFolders.length > 0 && scan.isFetching;
  const scanProgress = useImportJobProgress(scanRunning ? scanToken : null, scanRunning);
  // Count only what is still selected: a file removed in the panel is not checked.
  const reviewCheck = useMemo(() => reviewCheckNote([...selected.values()].flatMap(entry =>
    entry.kind === "file" ? reviewOrigins.get(importSourcePathKey(entry.path)) ?? [] : [])), [reviewOrigins, selected]);
  useEffect(() => {
    if (!opened || !reviewOpen || !scanFolders.length || !scan.data || scan.isFetching || scan.isError) return;
    const { files, skipped } = scan.data;
    setReviewOrigins(current => {
      const next = new Map(current);
      for (const [key, file] of next) if (selectedFolders.some(path => importPathsEqual(path, file.selection_root.path) || isImportPathDescendant(path, file.selection_root.path))) next.delete(key);
      for (const file of files) if (file.path) next.set(importSourcePathKey(file.path), file);
      return next;
    });
    setSelected(current => materializeFolderSelection(current, selectedFolders, files));
    const skippedCount = (skipped?.registered ?? 0) + (skipped?.unsupported ?? 0);
    setScanNote(skippedCount ? `${skippedCount} already-imported or unsupported files were left out.` : !files.length ? "No importable files in the selected folders." : null);
  }, [opened, reviewOpen, selectedFolders, scanFolders, scan.data, scan.isFetching, scan.isError, setSelected]);
  const [helpOpen, setHelpOpen] = useState(false);
  const [previewWarningsOpen, setPreviewWarningsOpen] = useState(false);
  const reviewButton = useRef<HTMLButtonElement>(null);
  const [selectedPreviewPath, setSelectedPreviewPath] = useState<string | null>(null);
  const xlsxHoverPrefetchTimer = useRef<ReturnType<typeof setTimeout> | null>(null);
  const xlsxPreviewPrefetchBusy = useRef(false);
  const [focusedEntryPath, setFocusedEntryPath] = useState<string | null>(null);
  const [quickPreviewCompletedPath, setQuickPreviewCompletedPath] = useState<string | null>(null);
  const [quickPreviewFallbackKey, setQuickPreviewFallbackKey] = useState<string | null>(null);
  useEffect(() => {
    if (!opened) {
      setQuickPreviewCompletedPath(null);
      setQuickPreviewFallbackKey(null);
    }
  }, [opened]);
  const markQuickPreviewSettled = useCallback((path: string, version: string | undefined, requiresFullInspection: boolean) => {
    setQuickPreviewCompletedPath(path);
    const fallbackKey = `${path}\u0000${version ?? "unknown"}`;
    setQuickPreviewFallbackKey((current) => requiresFullInspection
      ? fallbackKey
      : current === fallbackKey ? null : current);
  }, []);
  useEffect(() => () => {
    if (xlsxHoverPrefetchTimer.current !== null) {
      clearTimeout(xlsxHoverPrefetchTimer.current);
    }
  }, []);
  const [previewCollapsed, setPreviewCollapsed] = useState(false);
  const [previewPreferences, setPreviewPreferences] = useState<ImportSourcePreviewPreferences>(DEFAULT_IMPORT_SOURCE_PREVIEW_PREFERENCES);
  const [lastSelectedPath, setLastSelectedPath] = useState<string | null>(null);
  const [knownFolderImportability, setKnownFolderImportability] = useState<Map<string, boolean>>(new Map());
  const [leftPaneWidth, setLeftPaneWidth] = useState(235);
  const [resizeActive, setResizeActive] = useState(false);
  const [dividerHovered, setDividerHovered] = useState(false);
  const [dividerFocused, setDividerFocused] = useState(false);
  const resizeContainerRef = useRef<HTMLDivElement>(null);
  const { ref: previewScrollRef, height: previewScrollHeight } = useElementSize();
  const resizeCleanup = useRef<(() => void) | null>(null);
  const [previewWidth, setPreviewWidth] = useState<number | null>(null);
  const beginPreviewResize = (event: ReactPointerEvent<HTMLDivElement>) => {
    if (event.button !== 0) return;
    const panel = event.currentTarget.nextElementSibling as HTMLElement | null;
    if (!panel) return;
    event.preventDefault();
    resizeCleanup.current?.();
    const width = Number.parseFloat(getComputedStyle(panel).width);
    const scale = panel.getBoundingClientRect().width / width;
    const start = event.clientX;
    const maximum = Math.min(640, (panel.parentElement?.getBoundingClientRect().width ?? 1100) / scale * 0.6);
    const move = (next: PointerEvent) => setPreviewWidth(Math.max(280, Math.min(maximum, width + (start - next.clientX) / scale)));
    const finish = () => { document.removeEventListener("pointermove", move); document.removeEventListener("pointerup", finish); resizeCleanup.current = null; };
    resizeCleanup.current = finish;
    document.addEventListener("pointermove", move);
    document.addEventListener("pointerup", finish, { once: true });
  };
  const navigationQuery = useQuery({
    queryKey: ["import-filesystem-navigation"],
    queryFn: ({ signal }) => get<ImportNavigationResult>("/api/imports/quick-access", { signal }),
    enabled: opened,
    staleTime: 30_000,
  });
  const probeRemembered = Boolean(requestedPath && rememberedProbePath === requestedPath);
  const browseQuery = useQuery({
    queryKey: ["import-filesystem", requestedPath, probeRemembered],
    queryFn: ({ signal }) => post<ImportBrowseResult>(
      "/api/imports/browse",
      probeRemembered ? { path: requestedPath, remembered: true } : { path: requestedPath },
      { signal },
    ),
    enabled: opened && browseReady,
    placeholderData: (previous) => previous,
    retry: false,
  });
  // The places panel shows the listing's quick access and drives when there is one, so a refresh
  // asks both again (owner request, Spec 131 browser check).
  const refreshPlaces = () => {
    void navigationQuery.refetch();
    if (browseReady && requestedPath !== undefined) void browseQuery.refetch();
  };
  // React Query can drop placeholder data after an error; keep the last usable listing visible for path recovery.
  const browseData = browseQuery.isError
    ? lastSuccessfulBrowseRef.current ?? browseQuery.data
    : browseQuery.data ?? lastSuccessfulBrowseRef.current;
  // Spec 129 H: never draw an earlier folder's rows while the requested one loads.
  const listingStale = !indexedScope && listingIsStale({
    isPlaceholderData: browseQuery.isPlaceholderData,
    hasOwnData: Boolean(browseQuery.data) && !browseQuery.isPlaceholderData,
    isError: browseQuery.isError,
    hasEarlierListing: Boolean(lastSuccessfulBrowseRef.current),
  });
  const showOpeningFolder = useDelayedFlag(listingStale, OPENING_FOLDER_NOTICE_DELAY_MS, 0);
  // A reachable folder answers in a moment; name the check only when it lasts.
  const unreachableNotice = browseQuery.data?.unreachable_path
    && browseQuery.data.unreachable_path !== dismissedUnreachable
    && probeRemembered
    ? { path: browseQuery.data.unreachable_path, reason: browseQuery.data.unreachable_reason ?? null, start: false }
    : startFailure && requestedPath === null && startFailure.path !== dismissedUnreachable
      ? { path: startFailure.path, reason: startFailure.reason, start: true }
      : null;
  // Spec 129.1 A: a failed listing of the folder the dialog opened by itself
  // falls back or retries instead of showing the red error.
  const startListingAutomatic = historyInitialRequestRef.current !== null
    && historyInitialRequestRef.current.path === requestedPath
    && !pendingPathEditTarget;
  const startAction = opened && browseQuery.isError && !browseQuery.isFetching
    ? startFolderFailureAction({
        automatic: startListingAutomatic,
        path: requestedPath,
        status: browseQuery.error instanceof ApiError ? browseQuery.error.status : undefined,
        retries: startRetriesRef.current,
      })
    : "show";
  const startRecovering = startAction !== "show" || startRetryPending;
  useEffect(() => {
    if (startAction === "fall_back" && requestedPath) {
      setStartFailure({ path: requestedPath, reason: startRememberedRef.current ? "unlisted" : "start_unlisted" });
      historyInitialRequestRef.current = { path: null };
      setRememberedProbePath(null);
      setRequestedPath(null);
      return;
    }
    if (startAction !== "retry") return;
    setStartRetryPending(true);
    const timer = window.setTimeout(() => {
      // Count the retry when it runs: counted at scheduling, the render
      // during the wait already saw the last retry spent, turned to "show"
      // and cancelled this timer, leaving "Opening folder…" for good.
      startRetriesRef.current += 1;
      setStartRetryPending(false);
      void browseQuery.refetch();
    }, START_FOLDER_RETRY_DELAY_MS);
    return () => window.clearTimeout(timer);
    // browseQuery.refetch is stable for the query's lifetime. A refused
    // connection can fail again before the "fetching" state is ever drawn, so
    // startAction stays "retry": each failure's time keys the next attempt.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [startAction, requestedPath, browseQuery.errorUpdatedAt]);
  const isNavigatingFolder =
    opened && !indexedScope && browseQuery.isFetching && Boolean(browseData);
  // Spec 129 H: while another folder opens, its in-list "Opening X…" is the
  // only loader; the path field, Refresh and the bar show only for a refresh
  // of the folder on screen.
  // Its own delayed flag: a navigation never starts it, so it cannot linger
  // over the new listing when that arrives.
  // A Retry of an unreachable remembered folder shows only its own button
  // spinner.
  const showRefreshLoading = useDelayedFlag(isNavigatingFolder && !listingStale && !unreachableNotice, 180, 280);
  // No delay: it takes over from the launcher's own loader, so a delay would
  // leave an empty dialog between the two.
  const showFirstOpening = opened && (browseQuery.isPending || startRecovering) && !browseData;
  const selectedPreviewEntry = selectedPreviewPath
    ? selected.get(selectedPreviewPath)
      ?? (indexedPreviewEntry?.path === selectedPreviewPath ? indexedPreviewEntry : null)
      ?? browseData?.entries.find((entry) => entry.path === selectedPreviewPath)
      ?? null
    : null;
  const selectedReadMode = selectedPreviewEntry ? mprReadModeForPath(selectedPreviewEntry.path, readModes) : "safe";
  const selectedPreviewVersion = selectedPreviewEntry
    ? importSourceVersion(selectedPreviewEntry)
    : undefined;
  const selectedSourceRejection = selectedPreviewEntry
    ? importSourceRejection(sourceEntry(selectedPreviewEntry), sourceRejections)
    : undefined;
  const selectedHeaderHint = selectedPreviewEntry ? headerHints.get(selectedPreviewEntry.path) : undefined;
  const selectedPreviewHeaderError = importHeaderError(selectedHeaderHint, selectedReadMode);
  // Spec 129 I: an indexed result's online-only state can be stale (freed up
  // after indexing) or never known (metadata indexing off). Without a fresh
  // stat from the listing or a header hint, check the file once before a
  // preview may read it.
  const previewNeedsCloudCheck = Boolean(selectedPreviewEntry
    && previewNeedsFreshCloudCheck(selectedPreviewEntry, selectedHeaderHint)
    && !onlineOnlyAutoDownload
    && !previewDownloadAllowed.has(selectedPreviewEntry.path));
  const previewCloudCheck = useQuery({
    queryKey: ["import-preview-cloud-check", selectedPreviewEntry?.path ?? null],
    queryFn: ({ signal }) => post<{ files: ImportHeaderHint[] }>(
      "/api/imports/header-hints", { paths: [selectedPreviewEntry!.path] }, { signal },
    ),
    enabled: opened && mode === "files" && !previewCollapsed && previewNeedsCloudCheck,
    staleTime: 0,
    gcTime: 0,
    retry: false,
  });
  const freshCloudHint = previewNeedsCloudCheck && selectedPreviewEntry
    ? previewCloudCheck.data?.files.find((hint) => importPathsEqual(hint.path, selectedPreviewEntry.path))
    : undefined;
  // A file found online only after indexing: its search row says so too.
  const [freshOnlineOnlyPaths, setFreshOnlineOnlyPaths] = useState<ReadonlySet<string>>(() => new Set());
  useEffect(() => {
    if (freshCloudHint?.online_only !== true || !selectedPreviewEntry) return;
    const path = selectedPreviewEntry.path;
    setFreshOnlineOnlyPaths((current) => (current.has(path) ? current : new Set([...current, path])));
  }, [freshCloudHint, selectedPreviewEntry]);
  // Fail closed: when the check itself fails, the preview waits for the user.
  const previewAwaitingCloudCheck = previewNeedsCloudCheck && !freshCloudHint;
  const previewCloudCheckFailed = previewAwaitingCloudCheck && previewCloudCheck.isError;
  // Local files answer at once; only a slow check shows its loader.
  const showPreviewCloudCheck = useDelayedFlag(previewAwaitingCloudCheck && !previewCloudCheckFailed, 200, 0);
  // Review round 2 (L3): the server refused a file this listing thought local
  // (it is online only); the preview asks first, with the size it reported.
  const [refusedOnlineOnlySizes, setRefusedOnlineOnlySizes] = useState<ReadonlyMap<string, number | null>>(() => new Map());
  const selectedPreviewOnlineOnly = Boolean(selectedPreviewEntry
    && (isOnlineOnlyEntry(selectedPreviewEntry, selectedHeaderHint) || freshCloudHint?.online_only === true
      || refusedOnlineOnlySizes.has(selectedPreviewEntry.path))
    && !onlineOnlyAutoDownload
    && !previewDownloadAllowed.has(selectedPreviewEntry.path));
  const selectedOnlineOnlySize = selectedPreviewEntry
    ? onlineOnlyPreviewSize(selectedPreviewEntry.size, refusedOnlineOnlySizes.get(selectedPreviewEntry.path))
    : null;
  const selectedRecoverableMpr = Boolean(selectedPreviewEntry
    && !headerHints.get(selectedPreviewEntry.path)?.registered
    && !(indexedPreviewEntry?.path === selectedPreviewEntry.path
      && (indexedPreviewEntry.registered || indexedPreviewEntry.root_status === "offline"))
    && !selectedHeaderHint?.permissive_error
    && canTryPermissiveMpr(sourceEntry(selectedPreviewEntry), Boolean(selectedSourceRejection || selectedPreviewHeaderError)));
  const selectedPreviewFallbackKey = selectedPreviewEntry?.path
    ? `${selectedPreviewEntry.path}\u0000${selectedPreviewVersion ?? "unknown"}`
    : null;
  const quickPreviewGateReleased = Boolean(
    selectedPreviewEntry?.path
    && (
      quickPreviewCompletedPath === selectedPreviewEntry.path
      // These formats have a quick voltage preview, but no quick cycle
      // preview. When Cycles is already selected, start inspection directly
      // instead of waiting for a voltage request that will never run.
      || (previewPreferences.view === "cycles" && /\.(?:ndax|xlsx)$/i.test(selectedPreviewEntry.path))
    ),
  );
  const prefetchHoveredExcelPreview = (entry: ImportBrowseEntry) => {
    if (xlsxHoverPrefetchTimer.current !== null) {
      clearTimeout(xlsxHoverPrefetchTimer.current);
      xlsxHoverPrefetchTimer.current = null;
    }
    if (
      entry.kind !== "file"
      || !/\.xlsx$/i.test(entry.path)
      || headerHints.get(entry.path)?.source_format === "Maccor Excel"
      || headerHints.get(entry.path)?.compatible === false
      || isOnlineOnlyEntry(entry, headerHints.get(entry.path))
      || selectedPreviewPath === entry.path
      || previewCollapsed
    ) return;

    const sourceVersion = `${entry.size ?? "unknown"}:${entry.modified_at ?? "unknown"}`;
    const queryKey = [
      "import-quick-voltage", "neware-excel", entry.path, sourceVersion, "time", undefined, undefined,
    ] as const;
    xlsxHoverPrefetchTimer.current = setTimeout(() => {
      xlsxHoverPrefetchTimer.current = null;
      if (!opened || xlsxPreviewPrefetchBusy.current || queryClient.getQueryData(queryKey)) return;
      xlsxPreviewPrefetchBusy.current = true;
      void queryClient.prefetchQuery({
        queryKey,
        queryFn: ({ signal }) => previewQuickNewareExcel({
          source_path: entry.path,
          quantity: "voltage",
          voltage_x_axis: "time",
        }, { signal }),
        staleTime: Infinity,
      }).catch(() => undefined).finally(() => {
        xlsxPreviewPrefetchBusy.current = false;
      });
    }, 180);
  };
  const selectedPreviewQuery = useQuery<ImportPreview>({
    queryKey: [
      "import-picker-selected-preview", selectedPreviewEntry?.path, selectedPreviewVersion, readabilityRefreshEpoch, selectedReadMode,
      onlineOnlyAutoDownload || previewDownloadAllowed.has(selectedPreviewEntry?.path ?? ""),
    ],
    queryFn: async ({ signal }) => {
      const path = selectedPreviewEntry?.path;
      if (!path) throw new Error("Select a file to preview it.");
      const result = await post<ImportInspectResult>("/api/imports/inspect-paths", {
        paths: [path],
        read_mode: selectedReadMode,
        // Spec 131 E / review round 2 (L3): the download permission only after
        // the user chose Download and preview, or with Download without asking;
        // a file the listing thought local is refused if it is online only.
        // Review round 7 (L1): named, so only this file may download.
        allow_online_only_paths: onlineOnlyAutoDownload || previewDownloadAllowed.has(path) ? [path] : [],
      }, { signal });
      const preview = result.files[0];
      if (!preview) {
        const failure = result.failures[0];
        const refusal = previewRefusal(failure);
        if (refusal) throw refusal;
        if (failure?.source_error_kind && failure.source_error_kind !== "online_only") {
          throw new ImportSourceRejectedError(failure.error, failure.source_error_kind);
        }
        throw new Error(failure?.error ?? "This file could not be inspected for preview.");
      }
      return preview;
    },
    enabled: opened && mode === "files" && !previewCollapsed && selectedPreviewEntry?.kind === "file"
      && !selectedPreviewHeaderError && !selectedSourceRejection && !selectedPreviewOnlineOnly
      && !previewAwaitingCloudCheck
      && (selectedHeaderHint?.source_format === "Maccor Excel" || !/\.(ndax|xlsx)$/i.test(selectedPreviewEntry.path) || quickPreviewGateReleased)
      // Excel's quick preview is display-only; defer the full inspection until
      // the user includes the file. An explicitly previewed workbook whose
      // quick plot failed also gets a full check, rather than spinning forever.
      && (selectedHeaderHint?.source_format === "Maccor Excel" || !/\.xlsx$/i.test(selectedPreviewEntry.path)
        || selected.has(selectedPreviewEntry.path)
        || quickPreviewFallbackKey === selectedPreviewFallbackKey),
    staleTime: Infinity,
    retry: false,
  });
  useEffect(() => {
    const error = selectedPreviewQuery.error;
    const path = selectedPreviewEntry?.path;
    if (!path || !(error instanceof OnlineOnlyRefusedError)) return;
    setRefusedOnlineOnlySizes((current) => (current.has(path) ? current : new Map([...current, [path, error.size]])));
  }, [selectedPreviewEntry?.path, selectedPreviewQuery.error]);
  useEffect(() => {
    const error = selectedPreviewQuery.error;
    if (selectedPreviewEntry && error instanceof ImportSourceRejectedError && selectedPreviewVersion) {
      rejectSource({ path: selectedPreviewEntry.path, version: selectedPreviewVersion,
        kind: error.sourceErrorKind, error: error.message, read_mode: selectedReadMode });
    }
  }, [selectedPreviewEntry?.path, selectedPreviewVersion, selectedPreviewQuery.error, rejectSource, selectedReadMode]);
  const previewMatchesSelection = Boolean(
    selectedPreviewEntry?.kind === "file"
    && selectedPreviewQuery.data?.source_path
    && importPathsEqual(selectedPreviewQuery.data.source_path, selectedPreviewEntry.path),
  );
  const pinnedMutation = useMutation({
    mutationFn: (paths: string[]) =>
      put<{ items: ImportQuickAccessItem[] }>("/api/imports/quick-access/pinned", { paths }),
    onSuccess: () => {
      void browseQuery.refetch();
      void navigationQuery.refetch();
    },
    onError: (error: Error) => notifications.show({ message: error.message, color: "red" }),
  });
  const headerHintMutation = useMutation({
    mutationFn: ({ paths, knownSizes }: { paths: string[]; knownSizes?: Record<string, number>; generation: number }) =>
      post<{ files: ImportHeaderHint[] }>("/api/imports/header-hints", {
        paths,
        ...(knownSizes && Object.keys(knownSizes).length > 0 ? { known_sizes: knownSizes } : {}),
      }),
    onSuccess: ({ files }, variables) => {
      if (variables.generation !== headerHintGeneration.current) return;
      setHeaderHints((current) => {
      const next = new Map(current);
      for (const hint of files) next.set(hint.path, hint);
      return next;
      });
      const unavailable = new Set(files.filter((hint) => hint.registered || importHeaderError(hint, mprReadModeForPath(hint.path, readModesRef.current))).map((hint) => hint.path));
      if (unavailable.size) setEverySelected((current) => {
        const next = new Map(current);
        unavailable.forEach((path) => next.delete(path));
        return next;
      });
    },
    onError: (error: Error, variables) => {
      if (variables.generation === headerHintGeneration.current) {
        notifications.show({ message: `Some file headers could not be scanned: ${error.message}. Use Refresh to retry.`, color: "orange" });
      }
    },
  });
  const headerHintsPending = headerHintMutation.isPending;
  const submitHeaderHints = headerHintMutation.mutate;
  const directoryEntries = listingStale ? NO_ENTRIES : browseData?.entries ?? NO_ENTRIES;
  // Browsed identities override older staged/indexed observations of this path.
  // Spec 129.2 A: only when one of the sources changed; a Review can put tens
  // of thousands of files in the selection, and this ran on every render.
  const knownSourceInputs = [selections.folder, selections.indexed, directoryEntries, indexedScope ? indexedPreviewEntry : null];
  if (knownSourceInputs.some((value, index) => value !== knownSourceInputsRef.current[index])) {
    knownSourceInputsRef.current = knownSourceInputs;
    for (const entry of [...selections.folder.values(), ...selections.indexed.values(), ...directoryEntries, ...(indexedScope && indexedPreviewEntry ? [indexedPreviewEntry] : [])]) {
      knownSourceEntries.current.set(importSourcePathKey(entry.path), entry);
    }
  }
  // Spec 129.1 F: Excel, CSV, text and Maccor files wait for their check.
  const heldEntries = useMemo(
    () => indexedScope ? NO_ENTRIES : heldImportEntries(directoryEntries, headerHints, headerHintFailed.current),
    // eslint-disable-next-line react-hooks/exhaustive-deps -- headerHintFailures versions the failed-path ref
    [directoryEntries, headerHints, headerHintFailures, indexedScope],
  );
  const heldPaths = useMemo(() => new Set(heldEntries.map((entry) => entry.path)), [heldEntries]);
  const checkingText = importCheckingText(heldEntries);
  const leftOutText = indexedScope ? null : importLeftOutText(directoryEntries, headerHints);
  const visibleEntries = useMemo(
    () => filterAndSortImportEntries(directoryEntries, headerHints, search, fileFilters, fileSort, showFolders, heldPaths),
    [directoryEntries, fileFilters, fileSort, headerHints, search, showFolders, heldPaths],
  );
  const headerScanPending = (entry: ImportBrowseEntry) => {
    if (entry.kind !== "file") return false;
    return headerHintInFlight.current.has(entry.path)
      || (!headerHints.has(entry.path) && !headerHintFailed.current.has(entry.path));
  };
  const unavailableFile = (entry: ImportBrowseEntry) => {
    if (entry.kind !== "file") return false;
    const hint = headerHints.get(entry.path);
    return headerScanPending(entry)
      || hint?.registered === true
      || Boolean(importHeaderError(hint, mprReadModeForPath(entry.path, readModes)))
      || Boolean(importSourceRejection(sourceEntry(entry), sourceRejections));
  };
  const isRegisteredFile = (entry: ImportBrowseEntry) =>
    entry.kind === "file" && headerHints.get(entry.path)?.registered === true;
  const canPreviewFile = (entry: ImportBrowseEntry) =>
    entry.kind === "file";
  const displayedEntries = useMemo(() => hideUnavailable
    ? visibleEntries.filter((entry) => {
        const hint = headerHints.get(entry.path);
        return entry.kind === "folder" || !(hint?.registered === true || Boolean(importHeaderError(hint, mprReadModeForPath(entry.path, readModes))) || importSourceRejection(sourceEntry(entry), sourceRejections));
      })
    : visibleEntries, [headerHints, hideUnavailable, visibleEntries, sourceRejections, readModes]);
  const selectableVisibleEntries = displayedEntries.filter((entry) => entry.kind === "folder" || !unavailableFile(entry));
  const filesInDirectory = useMemo(() => directoryEntries.filter((entry) =>
    entry.kind === "file" && !importHeaderError(headerHints.get(entry.path), mprReadModeForPath(entry.path, readModes)),
  ), [directoryEntries, headerHints, readModes]);
  const availableForSupplier = filesInDirectory.filter((entry) =>
    (!fileFilters.extensions.length || fileFilters.extensions.includes(importEntryExtension(entry)))
    && (!fileFilters.protocols.length || fileFilters.protocols.includes(headerHints.get(entry.path)?.technique ?? "")),
  );
  const availableForProtocol = filesInDirectory.filter((entry) =>
    (!fileFilters.suppliers.length || fileFilters.suppliers.includes(importEntrySupplier(entry, headerHints.get(entry.path))))
    && (!fileFilters.extensions.length || fileFilters.extensions.includes(importEntryExtension(entry))),
  );
  const availableForExtension = filesInDirectory.filter((entry) =>
    (!fileFilters.suppliers.length || fileFilters.suppliers.includes(importEntrySupplier(entry, headerHints.get(entry.path))))
    && (!fileFilters.protocols.length || fileFilters.protocols.includes(headerHints.get(entry.path)?.technique ?? "")),
  );
  const supplierOptions = [...new Set(availableForSupplier.map((entry) => importEntrySupplier(entry, headerHints.get(entry.path))))]
    .sort((a, b) => a.localeCompare(b));
  const protocolOptions = [...new Set(availableForProtocol.flatMap((entry) => {
    const technique = headerHints.get(entry.path)?.technique;
    return technique ? [technique] : [];
  }))].sort((a, b) => a.localeCompare(b));
  const extensionOptions = [...new Set(availableForExtension.map(importEntryExtension))]
    .filter(Boolean).sort((a, b) => a.localeCompare(b));
  const sizeValuesMb = filesInDirectory.flatMap((entry) => entry.size === null ? [] : [entry.size / (1024 * 1024)]);
  const sizeDomain = sizeValuesMb.reduce<[number, number]>(
    ([minimum, maximum], value) => [Math.min(minimum, value), Math.max(maximum, value)],
    [Number.POSITIVE_INFINITY, Number.NEGATIVE_INFINITY],
  );
  const sizeDomainMin = sizeValuesMb.length ? sizeDomain[0] : 0;
  const sizeDomainMax = sizeValuesMb.length ? sizeDomain[1] : 1;
  const sizeSliderMax = sizeDomainMax > sizeDomainMin ? sizeDomainMax : sizeDomainMin + 1;
  const sizeSliderValue: [number, number] = [
    fileFilters.minSize ? Math.max(sizeDomainMin, Math.min(sizeSliderMax, Number(fileFilters.minSize))) : sizeDomainMin,
    fileFilters.maxSize ? Math.max(sizeDomainMin, Math.min(sizeSliderMax, Number(fileFilters.maxSize))) : sizeSliderMax,
  ];
  const headerFilterIsActive = (key: ImportBrowserSortKey) => {
    if (key === "supplier") return fileFilters.suppliers.length > 0;
    if (key === "extension") return fileFilters.extensions.length > 0;
    if (key === "protocol") return fileFilters.protocols.length > 0;
    if (key === "size") return Boolean(fileFilters.minSize || fileFilters.maxSize);
    if (key === "modified") return Boolean(fileFilters.modifiedAfter || fileFilters.modifiedBefore);
    return Boolean(search);
  };
  const categoricalOptions = (key: ImportBrowserSortKey) => {
    if (key === "supplier") return supplierOptions;
    if (key === "extension") return extensionOptions;
    if (key === "protocol") return protocolOptions;
    return [];
  };
  const categoricalSelectionKey = (key: ImportBrowserSortKey) => {
    if (key === "supplier") return "suppliers" as const;
    if (key === "extension") return "extensions" as const;
    return "protocols" as const;
  };
  const categoricalFilter = ["extension", "supplier", "protocol"].includes(headerFilter ?? "");
  const visibleFilterOptions = categoricalFilter
    ? categoricalOptions(headerFilter!).filter((option) => option.toLocaleLowerCase().includes(headerFilterSearch.trim().toLocaleLowerCase()))
    : [];
  const categoricalKey = categoricalFilter ? categoricalSelectionKey(headerFilter!) : null;
  const selectedCategoricalValues = categoricalKey ? fileFilters[categoricalKey] : [];
  const selectedVisibleOptionCount = visibleFilterOptions.filter((option) => selectedCategoricalValues.includes(option)).length;
  const allVisibleOptionsSelected = visibleFilterOptions.length > 0 && selectedVisibleOptionCount === visibleFilterOptions.length;
  const someVisibleOptionsSelected = selectedVisibleOptionCount > 0 && !allVisibleOptionsSelected;

  useEffect(() => {
    if (!opened) {
      setBrowseReady(false);
      return;
    }
    entryViewportRef.current?.scrollTo({ top: 0, left: 0 });
    headerHintInFlight.current.clear();
    headerHintFailed.current.clear();
    headerHintGeneration.current += 1;
    headerHintDirectory.current = null;
    const lastFolder = typeof window === "undefined"
      ? null
      : window.localStorage.getItem(IMPORT_LAST_FOLDER_STORAGE_KEY);
    const startingPath = mode === "folder" ? initialPath ?? null : initialPath ?? lastFolder;
    setFolderHistory(EMPTY_IMPORT_FOLDER_HISTORY);
    historyMoveRef.current = null;
    historyInitialRequestRef.current = { path: startingPath };
    lastValidPathRef.current = null;
    lastSuccessfulBrowseRef.current = null;
    setRequestedPath(startingPath);
    setRememberedProbePath(mode === "files" && !initialPath && lastFolder ? lastFolder : null);
    startRememberedRef.current = Boolean(mode === "files" && !initialPath && lastFolder);
    startRetriesRef.current = 0;
    setStartFailure(null);
    setStartRetryPending(false);
    setDismissedUnreachable(null);
    setUnreachableRetried(false);
    setPreviewDownloadAllowed(new Set());
    setFreshOnlineOnlyPaths(new Set());
    setRefusedOnlineOnlySizes(new Map());
    setPathInput("");
    setPathEditing(false);
    setPendingPathEditTarget(null);
    setPathEditError(null);
    setSearch("");
    setIndexedScope((initialSelection?.scope ?? initialScope) === "indexed");
    setSearchPanelTab("filters");
    setIndexedPreviewEntry(null);
    setShowFolders(true);
    setHideUnavailable(false);
    setHeaderFilter(null);
    setHeaderFilterSearch("");
    setFileFilters(EMPTY_IMPORT_BROWSER_FILTERS);
    setHeaderHints(new Map());
    setReadModes(initialSelection?.readModes ?? {});
    setEntryScrollTop(0);
    if (selectionKey === undefined) {
      setEverySelected(() => new Map());
      setReviewOrigins(new Map());
      setScanNote(null);
      setLastSelectedPath(null);
      setSelectedPreviewPath(null);
    }
    setFocusedEntryPath(null);
    setReviewOpen(false);
    setHelpOpen(false);
    setPreviewCollapsed(false);
    setKnownFolderImportability(new Map());
    setBrowseReady(true);
  }, [initialScope, mode, opened, selectionKey]);

  useEffect(() => () => resizeCleanup.current?.(), []);

  useEffect(() => {
    if (browseData?.current_path) setPathInput(browseData.current_path);
  }, [browseData?.current_path]);

  useEffect(() => {
    const path = browseData?.current_path;
    // Keep the remembered folder while the default stands in for it.
    if (mode === "files" && path && !browseData?.unreachable_path && !(startFailure && requestedPath === null)) {
      window.localStorage.setItem(IMPORT_LAST_FOLDER_STORAGE_KEY, path);
    }
  }, [browseData?.current_path, browseData?.unreachable_path, mode, startFailure, requestedPath]);

  useEffect(() => {
    const data = browseQuery.data;
    const path = data?.current_path;
    if (opened && data && path && !browseQuery.isError && !browseQuery.isPlaceholderData && !browseQuery.isFetching) {
      const initialRequest = historyInitialRequestRef.current;
      if (initialRequest && !(initialRequest.path === requestedPath
        || (initialRequest.path && requestedPath && importPathsEqual(initialRequest.path, requestedPath)))) return;
      historyInitialRequestRef.current = null;
      lastValidPathRef.current = path;
      lastSuccessfulBrowseRef.current = data;
      const move = historyMoveRef.current;
      historyMoveRef.current = null;
      if (!indexedScope) setFolderHistory(current => recordImportFolderNavigation(current, path, move));
    }
  }, [opened, indexedScope, requestedPath, browseQuery.data, browseQuery.isError, browseQuery.isPlaceholderData, browseQuery.isFetching]);

  useEffect(() => {
    entryViewportRef.current?.scrollTo({ top: 0 });
    setEntryScrollTop(0);
  }, [fileFilters, fileSort, search, showFolders]);

  useEffect(() => {
    const reveal = pendingRevealRef.current;
    if (!reveal || indexedScope || browseQuery.isPlaceholderData || browseQuery.isFetching ||
      !browseData?.current_path || !importPathsEqual(browseData.current_path, reveal.folder)) return;
    const index = displayedEntries.findIndex((entry) => importPathsEqual(entry.path, reveal.path));
    if (index < 0) return;
    const top = Math.max(0, index * IMPORT_BROWSER_ENTRY_ROW_HEIGHT);
    entryViewportRef.current?.scrollTo({ top });
    setEntryScrollTop(top);
    const frame = requestAnimationFrame(() => {
      tableRootRef.current?.querySelector<HTMLElement>(`[data-import-entry-index="${index}"]`)?.focus({ preventScroll: true });
      pendingRevealRef.current = null;
    });
    return () => cancelAnimationFrame(frame);
  }, [browseData?.current_path, browseQuery.isFetching, browseQuery.isPlaceholderData, displayedEntries, indexedScope]);

  useEffect(() => {
    const path = browseData?.current_path ?? null;
    if (headerHintDirectory.current === path) return;
    headerHintDirectory.current = path;
    headerHintGeneration.current += 1;
    headerHintInFlight.current.clear();
    headerHintFailed.current.clear();
  }, [browseData?.current_path]);

  useEffect(() => {
    const data = browseData;
    if (!data?.current_path) return;
    const hasVisibleFile = data.entries.some((entry) => entry.kind === "file");
    const hasSubfolder = data.entries.some((entry) => entry.kind === "folder");
    setKnownFolderImportability((current) => {
      const next = new Map(current);
      if (hasVisibleFile || hasSubfolder) next.delete(data.current_path);
      else next.set(data.current_path, false);
      return next;
    });
  }, [browseData]);

  useEffect(() => {
    if (!pathEditing) return;
    const input = pathInputRef.current;
    if (!input) return;
    placeImportPathCaretAtEnd(input);
  }, [pathEditing]);

  useEffect(() => {
    const data = browseData;
    if (!pendingPathEditTarget || !browseQuery.isError) return;
    const pathError = browseQuery.error instanceof ApiError && browseQuery.error.status === 404
      ? "That path doesn't exist. Enter a valid path or press Esc to return to the current folder."
      : "That location couldn't be opened. Check the path or press Esc to return to the current folder.";
    setPathEditError(pathError);
    setPendingPathEditTarget(null);
    setRequestedPath(data?.current_path ?? lastValidPathRef.current);
    pathInputRef.current?.focus();
  }, [browseData?.current_path, browseQuery.error, browseQuery.isError, pendingPathEditTarget]);

  useEffect(() => {
    const data = browseQuery.data;
    if (
      !pendingPathEditTarget
      || browseQuery.isError
      || browseQuery.isFetching
      || browseQuery.isPlaceholderData
      || !data?.current_path
    ) return;
    if (!importPathsEqual(data.current_path, pendingPathEditTarget)) return;
    setPathEditing(false);
    setPendingPathEditTarget(null);
    setPathEditError(null);
    entryViewportRef.current?.scrollTo({ top: 0, left: 0 });
    setSearch("");
    setFileFilters(EMPTY_IMPORT_BROWSER_FILTERS);
    setHeaderFilter(null);
    setHeaderFilterSearch("");
    setEntryScrollTop(0);
    setLastSelectedPath(null);
    setFocusedEntryPath(null);
    setSelectedPreviewPath((current) => current && selected.has(current) ? current : null);
  }, [browseQuery.data, browseQuery.isError, browseQuery.isFetching, browseQuery.isPlaceholderData, pendingPathEditTarget, selected]);

  useEffect(() => {
    if (!opened || reviewOpen || helpOpen) return;
    const handleShortcut = (event: globalThis.KeyboardEvent) => {
      const target = event.target;
      const focusedInTextInput =
        target instanceof HTMLInputElement ||
        target instanceof HTMLTextAreaElement ||
        (target instanceof HTMLElement && target.isContentEditable);
      if (!shouldEnterImportPathEdit(event.key, event.ctrlKey, focusedInTextInput)) return;
      event.preventDefault();
      setPathEditError(null);
      setPathEditing(true);
    };
    window.addEventListener("keydown", handleShortcut);
    return () => window.removeEventListener("keydown", handleShortcut);
  }, [opened, reviewOpen, helpOpen]);

  const navigate = (path: string | null) => {
    historyInitialRequestRef.current = null;
    setStartFailure(null);
    historyMoveRef.current = null;
    pendingRevealRef.current = null;
    setIndexedScope(false);
    headerHintGeneration.current += 1;
    headerHintInFlight.current.clear();
    entryViewportRef.current?.scrollTo({ top: 0, left: 0 });
    setRequestedPath(path);
    setRememberedProbePath(null);
    setPathEditError(null);
    const reset = resetImportBrowserNavigation();
    setSearch(reset.search);
    setFileFilters(EMPTY_IMPORT_BROWSER_FILTERS);
    // Keep resolved hints for already-selected files in other folders. Their
    // paths are stable identities, and Continue requires each selected file
    // to have a completed compatibility result before submission.
    setEntryScrollTop(0);
    setLastSelectedPath(reset.lastSelectedPath);
    setFocusedEntryPath(null);
    setSelectedPreviewPath((current) => current && selected.has(current) ? current : null);
    setPathEditing(false);
    setPendingPathEditTarget(null);
  };

  const previousFolder = previousImportFolder(folderHistory.visits);
  const forwardFolder = nextImportFolder(folderHistory);
  const moveThroughHistory = (kind: ImportFolderHistoryMove["kind"]) => {
    const target = kind === "back" ? previousFolder : forwardFolder;
    if (!target || browseQuery.isFetching) return;
    const retryFailedMove = browseQuery.isError && requestedPath
      && importPathsEqual(requestedPath, target);
    navigate(target);
    historyMoveRef.current = { kind, target };
    // A disconnected folder keeps the same failed query key. Retry it when
    // the user presses Back again after reconnecting, without losing history.
    if (retryFailedMove) void browseQuery.refetch();
  };
  const goBack = () => moveThroughHistory("back");
  const goForward = () => moveThroughHistory("forward");

  const refreshFolder = () => {
    readabilityRefreshEpochRef.current += 1;
    setReadabilityRefreshEpoch(readabilityRefreshEpochRef.current);
    headerHintGeneration.current += 1;
    headerHintInFlight.current.clear();
    headerHintFailed.current.clear();
    const paths = new Set(directoryEntries.filter((entry) => entry.kind === "file").map((entry) => entry.path));
    const failures = resetImportSourceRejections(sourceRejectionsRef.current, [...paths]);
    sourceRejectionsRef.current = failures;
    setSourceRejections(failures);
    setHeaderHints((current) => new Map([...current].filter(([path]) => !paths.has(path))));
    void browseQuery.refetch();
  };

  const breadcrumbNavRef = useRef<HTMLDivElement | null>(null);
  const enterPathEdit = () => {
    setPendingPathEditTarget(null);
    setPathEditError(null);
    setPathEditing(true);
  };

  const cancelPathEdit = () => {
    historyInitialRequestRef.current = null;
    historyMoveRef.current = null;
    setPendingPathEditTarget(null);
    setPathEditError(null);
    setPathEditing(false);
    const currentPath = browseData?.current_path ?? lastValidPathRef.current;
    // Only a request that differs from the folder on screen is reset. When the
    // default folder stands in for an unreachable remembered one, keeping the
    // request keeps its notice and Retry.
    if (browseQuery.isError || listingStale || !browseData) setRequestedPath(currentPath);
    setPathInput(currentPath ?? "");
  };

  const escapePathEdit = () => {
    cancelPathEdit();
    // Focus returns to the path bar instead of falling to the page.
    window.requestAnimationFrame(() => {
      breadcrumbNavRef.current?.querySelector<HTMLElement>('[aria-current="location"]')?.focus();
    });
  };

  const submitPathEdit = (targetPath: string) => {
    historyInitialRequestRef.current = null;
    historyMoveRef.current = null;
    setPathEditError(null);
    setPendingPathEditTarget(targetPath);
    setRequestedPath(targetPath);
    // A typed path is opened by the user, so it is never probed; this also
    // retries the remembered folder at full patience when it is typed again.
    setRememberedProbePath(null);
  };

  const constrainPaneWidth = (width: number) =>
    clampImportBrowserLeftPaneWidth(width, resizeContainerRef.current?.clientWidth);

  const beginPaneResize = (event: ReactPointerEvent<HTMLDivElement>) => {
    event.preventDefault();
    event.stopPropagation();
    resizeCleanup.current?.();
    const startX = event.clientX;
    const startWidth = leftPaneWidth;
    const previousUserSelect = document.body.style.userSelect;
    document.body.style.userSelect = "none";
    setResizeActive(true);
    const move = (moveEvent: globalThis.PointerEvent) => {
      setLeftPaneWidth(constrainPaneWidth(startWidth + moveEvent.clientX - startX));
    };
    const stop = () => {
      window.removeEventListener("pointermove", move);
      window.removeEventListener("pointerup", stop);
      window.removeEventListener("pointercancel", stop);
      document.body.style.userSelect = previousUserSelect;
      setResizeActive(false);
      if (resizeCleanup.current === stop) resizeCleanup.current = null;
    };
    resizeCleanup.current = stop;
    window.addEventListener("pointermove", move);
    window.addEventListener("pointerup", stop);
    window.addEventListener("pointercancel", stop);
  };

  const adjustPaneWidth = (delta: number) => {
    setLeftPaneWidth((current) => constrainPaneWidth(current + delta));
  };

  const rowCanBeTicked = (row: ImportBrowseEntry) => row.kind === "folder"
    ? !isImportFolderCheckboxDisabled(row, knownFolderImportability.get(row.path))
    : !unavailableFile(row);

  const toggleFile = (entry: ImportBrowseEntry, shiftKey = false, ctrlKey = false, metaKey = false) => {
    if (unavailableFile(entry)) return;
    const normalized = new Map(selected);
    const alias = [...normalized.keys()].find((path) => importPathsEqual(path, entry.path));
    if (alias && alias !== entry.path) { normalized.delete(alias); normalized.set(entry.path, entry); }
    // Shift ranges cover folders too (owner request during the Spec 131 browser check).
    const update = shiftKey
      ? toggleImportRowSelection(entry, selectableVisibleEntries, normalized, lastSelectedPath, true, rowCanBeTicked)
      : toggleImportFileSelection(entry, selectableVisibleEntries, normalized, lastSelectedPath, {
        shiftKey,
        ctrlKey,
        metaKey,
      });
    const safeSelection = new Map(update.selected);
    for (const candidate of safeSelection.values()) if (unavailableFile(candidate)) safeSelection.delete(candidate.path);
    setSelected(safeSelection);
    setLastSelectedPath(update.lastSelectedPath);
  };

  const includeFile = (entry: ImportBrowseEntry) => {
    if (unavailableFile(entry)) return;
    setSelected((current) => new Map(current).set(entry.path, entry));
    setLastSelectedPath(entry.path);
    setSelectedPreviewPath(entry.path);
  };

  const changeReadMode = (entry: ImportBrowseEntry, mode: MprReadMode) => {
    const next = { ...readModesRef.current, [importSourcePathKey(entry.path)]: mode };
    readModesRef.current = next;
    setReadModes(next);
    for (const scope of ["folder", "indexed"] as const) {
      setRawSelected((current) => new Map([...current].map(([path, source]) => [path, withMprReadMode(source, next)])), scope);
    }
  };
  const tryPermissive = (entry: ImportBrowseEntry) => {
    changeReadMode(entry, "permissive");
    setSelectedPreviewPath(entry.path);
    setPreviewCollapsed(false);
    setSearchPanelTab("preview");
  };

  const activateRow = (entry: ImportBrowseEntry, shiftKey = false, ctrlKey = false, metaKey = false) => {
    const action = importRowAction(entry);
    if (action === "navigate") {
      navigate(entry.path);
      return;
    }
    if (entry.kind === "folder") {
      if (ctrlKey || metaKey) activateFolderCheckbox(entry);
      return;
    }
    if (unavailableFile(entry)) {
      if (canPreviewFile(entry)) setSelectedPreviewPath(entry.path);
      return;
    }
    setSelectedPreviewPath(entry.path);
    setLastSelectedPath(entry.path);
    if (shiftKey || ctrlKey || metaKey) toggleFile(entry, shiftKey, ctrlKey, metaKey);
  };

  const activateFolderCheckbox = (entry: ImportBrowseEntry, shiftKey = false) => {
    if (shiftKey && lastSelectedPath) {
      const update = toggleImportRowSelection(entry, selectableVisibleEntries, selected, lastSelectedPath, true, rowCanBeTicked);
      const safeSelection = new Map(update.selected);
      for (const candidate of safeSelection.values()) if (unavailableFile(candidate)) safeSelection.delete(candidate.path);
      setSelected(safeSelection);
      setLastSelectedPath(update.lastSelectedPath);
      return;
    }
    setSelected((current) => toggleImportFolderSelection(current, entry, reviewMembers.get(importSourcePathKey(entry.path))));
    // A ticked folder is a Shift anchor, like a ticked file.
    setLastSelectedPath(entry.path);
  };

  const handleRowKeyDown = (entry: ImportBrowseEntry, event: KeyboardEvent<HTMLDivElement>) => {
    if (event.target !== event.currentTarget) return;
    if ((event.ctrlKey || event.metaKey) && event.key.toLowerCase() === "a") {
      event.preventDefault();
      if (!allVisibleSelected) toggleShownSelection();
      return;
    }
    const action = importKeyboardAction(entry, event.key);
    if (!action) return;
    event.preventDefault();
    if (action === "navigate") navigate(entry.path);
    else if (action === "preview") {
      if (canPreviewFile(entry)) setSelectedPreviewPath(entry.path);
    } else if (entry.kind === "folder") activateFolderCheckbox(entry);
    else toggleFile(entry);
  };

  // Spec 129.2 A: once per change of its inputs, not on every render; a Review
  // can select tens of thousands of files.
  const selectedEntries = useMemo(() => [...selected.values()].filter((entry) => !importSourceRejection(withMprReadMode(entry, readModes), sourceRejections)
    && (entry.kind !== "file" || (!importHeaderError(headerHints.get(entry.path), mprReadModeForPath(entry.path, readModes)) && !headerHints.get(entry.path)?.registered))),
  [selected, sourceRejections, headerHints, readModes]);
  useEffect(() => {
    if (!selectedPreviewPath || selected.has(selectedPreviewPath)) return;
    if (indexedPreviewEntry?.path === selectedPreviewPath) return;
    if (browseData?.entries.some((entry) => entry.path === selectedPreviewPath)) return;
    setSelectedPreviewPath(null);
  }, [browseData?.entries, indexedPreviewEntry, selected, selectedPreviewPath]);
  const selectedFileResolutionPending = selectedEntries.some((entry) =>
    entry.kind === "file"
    && !headerHints.has(entry.path) && !reviewOrigins.has(importSourcePathKey(entry.path))
    && !headerHintFailed.current.has(entry.path),
  );
  const fileCount = selectedEntries.filter((entry) => entry.kind === "file").length;
  const folderCount = selectedEntries.filter((entry) => entry.kind === "folder").length;
  const isFolderSelectable = (entry: ImportBrowseEntry) =>
    !isImportFolderCheckboxDisabled(entry, knownFolderImportability.get(entry.path));
  const shownSelection = importShownSelectionState(selectableVisibleEntries, selected, isFolderSelectable, reviewMembers);
  const allVisibleSelected = shownSelection.allSelected;
  const someVisibleSelected = shownSelection.someSelected;
  const firstRenderedEntry = Math.max(
    0,
    Math.floor(Math.max(0, entryScrollTop - IMPORT_BROWSER_HEADER_HEIGHT) / IMPORT_BROWSER_ENTRY_ROW_HEIGHT) -
      IMPORT_BROWSER_ROW_OVERSCAN,
  );
  const lastRenderedEntry = Math.min(
    displayedEntries.length,
    firstRenderedEntry +
      Math.ceil(390 / IMPORT_BROWSER_ENTRY_ROW_HEIGHT) + IMPORT_BROWSER_ROW_OVERSCAN * 2,
  );
  const renderedEntries = displayedEntries.slice(firstRenderedEntry, lastRenderedEntry);
  const leadingSpacerHeight = firstRenderedEntry * IMPORT_BROWSER_ENTRY_ROW_HEIGHT;
  const trailingSpacerHeight =
    (displayedEntries.length - lastRenderedEntry) * IMPORT_BROWSER_ENTRY_ROW_HEIGHT;

  useEffect(() => {
    const directory = browseData?.current_path;
    if (!opened || mode !== "files" || headerHintsPending) return;
    const unresolvedSelection = selectedEntries.filter((entry) => entry.kind === "file" && !headerHints.has(entry.path) && !reviewOrigins.has(importSourcePathKey(entry.path))
      && !headerHintInFlight.current.has(entry.path) && !headerHintFailed.current.has(entry.path)).map((entry) => entry.path);
    const canScanDirectory = !indexedScope && directory && !browseQuery.isPlaceholderData && !browseQuery.isFetching
      && headerHintDirectory.current === directory;
    if (!unresolvedSelection.length && !canScanDirectory) return;

    // Start with rows currently mounted around the viewport, then continue in
    // the active filter/sort order. Unshown directory files remain the tail of
    // the queue so they are eventually scanned without delaying visible rows.
    const directoryBatch = canScanDirectory ? prioritizeImportHeaderHintPaths(
      // Held files are invisible until checked: check them right after the rows on screen.
      [...renderedEntries, ...heldEntries],
      displayedEntries,
      filesInDirectory,
      new Set(headerHints.keys()),
      headerHintInFlight.current,
      headerHintFailed.current,
    ) : [];
    // Returning from review can retain sources outside the current folder.
    // Resolve those staged paths independently so Continue never waits on an unrelated listing.
    const batch = [...new Set([...unresolvedSelection, ...directoryBatch])].slice(0, 24);
    if (!batch.length) return;
    const knownSizes: Record<string, number> = {};
    for (const path of batch) {
      const entry = knownSourceEntries.current.get(importSourcePathKey(path));
      if (entry && typeof entry.size === "number" && Number.isFinite(entry.size) && entry.size >= 0) {
        knownSizes[path] = entry.size;
      }
    }
    batch.forEach((path) => headerHintInFlight.current.add(path));
    const generation = headerHintGeneration.current;
    submitHeaderHints({ paths: batch, knownSizes, generation }, {
      onSettled: (_result, error) => {
        if (generation !== headerHintGeneration.current) return;
        batch.forEach((path) => {
          headerHintInFlight.current.delete(path);
          if (error) headerHintFailed.current.add(path);
        });
        if (error) setHeaderHintFailures((count) => count + 1);
      },
    });
  }, [
    browseData?.current_path,
    browseQuery.isFetching,
    browseQuery.isPlaceholderData,
    filesInDirectory,
    headerHintsPending,
    headerHints,
    mode,
    opened,
    indexedScope,
    renderedEntries,
    heldEntries,
    submitHeaderHints,
    displayedEntries,
    selectedEntries,
  ]);
  const quickAccess = browseData?.quick_access ?? navigationQuery.data?.items ?? [];
  const browseRoots = browseData?.roots ?? navigationQuery.data?.roots ?? [];
  // The path shown is the folder asked for: while it loads (or while the
  // remembered folder is checked) the breadcrumb and footer already name it.
  const shownPath = (listingStale || !browseData ? requestedPath : browseData.current_path) ?? browseData?.current_path ?? pathInput;
  const pinnedPaths = quickAccess.filter((item) => item.pinned).map((item) => item.path);
  const shortcutIcon = (item: ImportQuickAccessItem) => {
    if (item.label === "Home") return <IconHome size={16} />;
    if (item.label === "Desktop") return <IconDeviceDesktop size={16} />;
    if (item.label === "Downloads") return <IconFolder size={16} />;
    if (item.section === "recent") return <IconClock size={16} />;
    return <IconFolder size={16} />;
  };
  const togglePinned = (item: ImportQuickAccessItem) =>
    pinnedMutation.mutate(
      item.pinned ? pinnedPaths.filter((path) => path !== item.path) : [...pinnedPaths, item.path],
    );
  const movePinned = (path: string, direction: -1 | 1) => {
    const index = pinnedPaths.indexOf(path);
    const target = index + direction;
    if (index < 0 || target < 0 || target >= pinnedPaths.length) return;
    const next = [...pinnedPaths];
    [next[index], next[target]] = [next[target], next[index]];
    pinnedMutation.mutate(next);
  };
  const toggleShownSelection = () => {
    setSelected((current) => toggleImportShownSelection(current, selectableVisibleEntries, isFolderSelectable, reviewMembers));
    setLastSelectedPath(null);
  };
  const resizeFileColumn = (key: ImportBrowserSortKey, event: ReactPointerEvent<HTMLDivElement>) => {
    event.preventDefault();
    event.stopPropagation();
    const root = tableRootRef.current;
    if (!root) return;
    const startX = event.clientX;
    const startWidth = columnWidths[key];
    const previousUserSelect = document.body.style.userSelect;
    document.body.style.userSelect = "none";
    const cssName = `--import-${key}-width`;
    const onMove = (moveEvent: globalThis.PointerEvent) => {
      root.style.setProperty(cssName, `${Math.max(IMPORT_BROWSER_COLUMN_MIN_WIDTH[key], startWidth + moveEvent.clientX - startX)}px`);
    };
    const onStop = () => {
      window.removeEventListener("pointermove", onMove);
      window.removeEventListener("pointerup", onStop);
      window.removeEventListener("pointercancel", onStop);
      document.body.style.userSelect = previousUserSelect;
      const finalWidth = Number.parseFloat(root.style.getPropertyValue(cssName));
      if (Number.isFinite(finalWidth)) setColumnWidths((current) => ({ ...current, [key]: finalWidth }));
      root.style.removeProperty(cssName);
    };
    window.addEventListener("pointermove", onMove);
    window.addEventListener("pointerup", onStop);
    window.addEventListener("pointercancel", onStop);
  };
  const gridTemplateColumns = `40px ${["name", "extension", "supplier", "protocol", "size", "modified"]
    .map((key) => `var(--import-${key}-width, ${columnWidths[key as ImportBrowserSortKey]}px)`).join(" ")}`;
  const browserGridStyle = {
    gridTemplateColumns,
    "--import-name-width": `${columnWidths.name}px`,
    "--import-extension-width": `${columnWidths.extension}px`,
    "--import-supplier-width": `${columnWidths.supplier}px`,
    "--import-protocol-width": `${columnWidths.protocol}px`,
    "--import-size-width": `${columnWidths.size}px`,
    "--import-modified-width": `${columnWidths.modified}px`,
  } as CSSProperties;
  const renderHeaderCell = (key: ImportBrowserSortKey) => {
    const isCategorical = key === "extension" || key === "supplier" || key === "protocol";
    const selectionKey = isCategorical ? categoricalSelectionKey(key) : null;
    const selectedValues = selectionKey ? fileFilters[selectionKey] : [];
    const options = isCategorical ? categoricalOptions(key) : [];
    const filteredOptions = options.filter((option) => option.toLocaleLowerCase().includes(headerFilterSearch.trim().toLocaleLowerCase()));
    const selectedCount = filteredOptions.filter((option) => selectedValues.includes(option)).length;
    const allSelected = filteredOptions.length > 0 && selectedCount === filteredOptions.length;
    const partiallySelected = selectedCount > 0 && !allSelected;
    const updateSelectedValues = (nextValues: string[]) => {
      if (!selectionKey) return;
      setFileFilters((current) => ({ ...current, [selectionKey]: nextValues }));
    };
    const clearFilter = () => {
      if (key === "name") setSearch("");
      if (selectionKey) updateSelectedValues([]);
      if (key === "size") setFileFilters((current) => ({ ...current, minSize: "", maxSize: "" }));
      if (key === "modified") setFileFilters((current) => ({ ...current, modifiedAfter: "", modifiedBefore: "" }));
    };
    return (
        <Box key={key} style={{ position: "relative", minWidth: 0, display: "flex", alignItems: "center", justifyContent: key === "size" ? "flex-end" : "flex-start", gap: 3, borderLeft: key === "name" ? undefined : "1px solid color-mix(in srgb, var(--mantine-color-default-border) 55%, transparent)", paddingLeft: key === "name" ? 0 : 8, boxSizing: "border-box", ...(key === "name" ? { position: "sticky", left: "calc(var(--mantine-spacing-sm) + 48px)", width: "var(--import-name-width)", zIndex: 5, background: "light-dark(var(--mantine-color-gray-0), var(--mantine-color-dark-6))" } : {}) }}>
        <UnstyledButton
          type="button"
          aria-label={`Sort by ${IMPORT_BROWSER_COLUMN_LABELS[key]}`}
          onClick={() => setFileSort((current) => nextImportBrowserSort(current, key))}
          style={{ fontSize: "var(--mantine-font-size-sm)", fontWeight: 700, color: "var(--mantine-color-dimmed)", minWidth: 0, flex: "0 1 auto", overflow: "hidden", textOverflow: "ellipsis", whiteSpace: "nowrap", textAlign: "left" }}
        >
          {IMPORT_BROWSER_COLUMN_LABELS[key]} {fileSort.key === key ? (fileSort.direction === "asc" ? "↑" : "↓") : "↕"}
        </UnstyledButton>
        <Popover
          opened={headerFilter === key}
          onChange={(openedNow) => { setHeaderFilter(openedNow ? key : null); if (!openedNow) setHeaderFilterSearch(""); }}
          position="bottom-end"
          shadow="md"
          withinPortal
        >
          <Popover.Target>
            <ActionIcon
              size="xs"
              style={{ flex: "none" }}
              variant={headerFilter === key || headerFilterIsActive(key) ? "light" : "subtle"}
              color={headerFilter === key || headerFilterIsActive(key) ? "green" : "gray"}
              aria-label={`Filter ${IMPORT_BROWSER_COLUMN_LABELS[key]}`}
              onClick={(event) => {
                event.stopPropagation();
                setHeaderFilter((current) => current === key ? null : key);
                setHeaderFilterSearch("");
              }}
            ><IconFilter size={13} /></ActionIcon>
          </Popover.Target>
          <Popover.Dropdown w={isCategorical ? 260 : key === "modified" ? 300 : 310} onClick={(event) => event.stopPropagation()}>
            <Stack gap="xs">
              <Group justify="space-between" align="center" gap="md">
                <Text size="sm" fw={600}>{IMPORT_BROWSER_COLUMN_LABELS[key]} filter</Text>
                <ActionIcon aria-label={`Close ${IMPORT_BROWSER_COLUMN_LABELS[key]} filter`} variant="subtle" size="sm" onClick={() => { setHeaderFilter(null); setHeaderFilterSearch(""); }}><IconX size={15} /></ActionIcon>
              </Group>
              {key === "name" && <TextInput label="Name contains" value={search} onChange={(event) => setSearch(event.currentTarget.value)} />}
              {isCategorical && <>
                <TextInput aria-label={`Search ${IMPORT_BROWSER_COLUMN_LABELS[key]} options`} placeholder={`Search ${IMPORT_BROWSER_COLUMN_LABELS[key].toLocaleLowerCase()}`} value={headerFilterSearch} onChange={(event) => setHeaderFilterSearch(event.currentTarget.value)} />
                <Checkbox
                  label={allSelected ? "Deselect all shown" : "Select all shown"}
                  checked={allSelected}
                  indeterminate={partiallySelected}
                  disabled={filteredOptions.length === 0}
                  onChange={() => {
                    const shown = new Set(filteredOptions);
                    updateSelectedValues(allSelected
                      ? selectedValues.filter((value) => !shown.has(value))
                      : [...new Set([...selectedValues, ...filteredOptions])]);
                  }}
                />
                <ScrollArea h={180} type="auto" offsetScrollbars="y">
                  {filteredOptions.length ? <Stack gap={4}>{filteredOptions.map((option) => (
                    <Checkbox key={option} label={option} checked={selectedValues.includes(option)} onChange={() => updateSelectedValues(
                      selectedValues.includes(option)
                        ? selectedValues.filter((value) => value !== option)
                        : [...selectedValues, option],
                    )} />
                  ))}</Stack> : <Text size="sm" c="dimmed">{key === "protocol" ? "Protocol hints are still being scanned." : "No options in this folder."}</Text>}
                </ScrollArea>
              </>}
              {key === "size" && <>
                <Box onPointerDownCapture={(event) => moveRangeHandleOnTrack(event, sizeDomainMin, sizeSliderMax, 0.0001, sizeSliderValue, ([minSize, maxSize]) => setFileFilters((current) => ({ ...current, minSize: String(minSize), maxSize: String(maxSize) })))}>
                  <RangeSlider aria-label="File size range in megabytes" min={sizeDomainMin} max={sizeSliderMax} minRange={0} step={0.0001} value={sizeSliderValue} onChange={([minSize, maxSize]) => setFileFilters((current) => ({ ...current, minSize: String(minSize), maxSize: String(maxSize) }))} />
                </Box>
                <Group grow>
                  <NumberInput label="Size from (MB)" min={0} step={0.0001} decimalScale={4} value={fileFilters.minSize} onChange={(value) => setFileFilters((current) => ({ ...current, minSize: value === "" ? "" : String(value) }))} />
                  <NumberInput label="Size to (MB)" min={0} step={0.0001} decimalScale={4} value={fileFilters.maxSize} onChange={(value) => setFileFilters((current) => ({ ...current, maxSize: value === "" ? "" : String(value) }))} />
                </Group>
              </>}
              {key === "modified" && <><TextInput type="date" label="Modified after" value={fileFilters.modifiedAfter} onChange={(event) => setFileFilters((current) => ({ ...current, modifiedAfter: event.currentTarget.value }))} /><TextInput type="date" label="Modified before" value={fileFilters.modifiedBefore} onChange={(event) => setFileFilters((current) => ({ ...current, modifiedBefore: event.currentTarget.value }))} /></>}
              <Button variant="subtle" size="compact-sm" leftSection={key === "size" ? <IconRefresh size={13} /> : undefined} onClick={clearFilter}>
                {key === "size" ? "Reset range" : "Clear this filter"}
              </Button>
            </Stack>
          </Popover.Dropdown>
        </Popover>
        <Box
          role="separator"
          aria-orientation="vertical"
          aria-label={`Resize ${IMPORT_BROWSER_COLUMN_LABELS[key]} column`}
          onPointerDown={(event) => resizeFileColumn(key, event)}
          style={{ position: "absolute", zIndex: 4, top: -5, bottom: -5, right: 0, width: 8, transform: "translateX(50%)", cursor: "col-resize", touchAction: "none" }}
        />
      </Box>
    );
  };

  const selectionSummary = [
    fileCount || !folderCount ? `${fileCount} file${fileCount === 1 ? "" : "s"}` : "",
    folderCount ? `${folderCount} folder${folderCount === 1 ? "" : "s"}` : "",
  ].filter(Boolean).join(", ");
  const closeReview = () => {
    if (scan.isFetching) void queryClient.cancelQueries({ queryKey: ["import-selection-review", scanFolders], exact: true });
    setReviewOpen(false);
    requestAnimationFrame(() => reviewButton.current?.focus());
  };

  return (
    <ImportModalShell
      opened={opened}
      onClose={() => {
        if (loading && onCancelLoading) {
          onCancelLoading();
        } else {
          onClose();
        }
      }}
      closeDisabled={(loading && !onCancelLoading) || searchDialogOpen}
      escapeDisabled={searchPopupOpen || reviewOpen || helpOpen || previewWarningsOpen || escapeBlocked}
      title={mode === "folder" ? folderPurpose === "search" ? "Add search location" : "Choose a folder" : "Load cell files"}
      step={mode === "files" ? 1 : undefined}
      titleInfo={mode === "folder"
        ? folderPurpose === "search" ? "Index this folder and its subfolders for fast file search. This does not import any files." : folderPurpose === "source" ? "Files are looked for in this folder only when a link names them. It is not indexed or imported." : "Choose the folder to monitor. The watcher checks source files directly in this folder."
        : undefined}
      titleAction={mode === "files" && <ImportPickerHelp opened={helpOpen} onChange={setHelpOpen} />}
      progress={progress ? <Paper withBorder p="xs">{progress}</Paper> : null}
      fill={mode === "files"}
      actions={
        <>
          {mode === "folder" && <Text size="sm" c="dimmed">{shownPath || "Choose a folder"}</Text>}
          <ImportModalPrimaryActions>
            <Button
              variant="default"
              disabled={loading && !onCancelLoading}
              onClick={() => {
                if (loading && onCancelLoading) {
                  onCancelLoading();
                } else {
                  onClose();
                }
              }}
            >
              {/* Spec 129.1 D: stops the work and keeps the dialog open. */}
              {loading && onCancelLoading ? "Stop" : "Cancel"}
            </Button>
            {mode === "folder" ? (
              <Button
                loading={loading}
                // Spec 129 H: never confirm the previous folder while the next opens.
                disabled={!browseData?.current_path || listingStale}
                onClick={() => {
                  const path = browseData?.current_path ?? pathInput.trim();
                  if (path) onFolderConfirm?.(path);
                }}
              >
                {folderPurpose === "search" ? "Index this folder" : "Use this folder"}
              </Button>
            ) : (
              <Button
                loading={loading}
                disabled={selectedEntries.length === 0 || selectedFileResolutionPending}
                onClick={() => {
                  const current = selectedEntries.filter((entry) => !importSourceRejection(withMprReadMode(entry, readModesRef.current), sourceRejectionsRef.current));
                  if (!current.length || selectedFileResolutionPending) return;
                  onConfirm?.({
                    scope: scopeKey,
                    readModes,
                    reviewedFiles: current.flatMap(entry => reviewOrigins.get(importSourcePathKey(entry.path)) ?? []),
                    filePaths: current.filter((entry) => entry.kind === "file").map((entry) => entry.path),
                    folderPaths: current.filter((entry) => entry.kind === "folder").map((entry) => entry.path),
                  });
                }}
              >
                Continue
              </Button>
            )}
          </ImportModalPrimaryActions>
        </>
      }
    >
      <Stack gap="sm" style={mode === "files" ? { flex: "1 1 0", minHeight: 0, minWidth: 0 } : undefined}>
        <Group ref={resizeContainerRef} align="stretch" gap={0} wrap="nowrap" style={mode === "files" ? { flex: "1 1 0", minHeight: 0, minWidth: 0, isolation: "isolate" } : undefined}>
          {!indexedScope && <>
          <Paper
            p="xs"
            withBorder
            style={{
              width: leftPaneWidth,
              minWidth: IMPORT_BROWSER_LEFT_PANE_MIN,
              maxWidth: IMPORT_BROWSER_LEFT_PANE_MAX,
              flexShrink: 0,
              ...(mode === "files" ? { display: "flex", flexDirection: "column", minHeight: 0 } : {}),
            }}
          >
            <ScrollArea h={mode === "files" ? "100%" : 560} style={mode === "files" ? { flex: 1, minHeight: 0 } : undefined} type="auto">
              <Box pr={8}>
                <Stack gap="md">
                {/* Spec 131 F5: on a cold first open, a placeholder the size of the
                    four standard shortcuts holds their place, so the panel is not an
                    empty box and nothing jumps when they arrive. */}
                {showQuickAccessPlaceholder(Boolean(browseData), Boolean(navigationQuery.data)) && (
                  <Stack gap={3} aria-busy="true" data-quick-access-placeholder>
                    <Text size="sm" fw={700} c="dimmed">Quick access</Text>
                    {Array.from({ length: QUICK_ACCESS_PLACEHOLDER_ROWS }, (_, row) => row).map((row) => (
                      <Box key={row} px="xs" py={6} aria-hidden="true">
                        <Skeleton h={26} radius="sm" />
                      </Box>
                    ))}
                  </Stack>
                )}
                {(["quick", "pinned", "recent"] as const).map((section) => {
                  const items = quickAccess.filter((item) => item.section === section);
                  if (!items.length) return null;
                  return (
                    <Stack key={section} gap={3}>
                      {section === "quick" ? (
                        // Owner request (Spec 131 browser check): look again for new drives and
                        // shortcuts, e.g. after plugging in a disk or mapping a share.
                        <Group justify="space-between" gap="xs" wrap="nowrap">
                          <Text size="sm" fw={700} c="dimmed">Quick access</Text>
                          <Tooltip label="Refresh Quick access, Recent and This PC" position="bottom" withArrow>
                            <ActionIcon size="sm" variant="subtle" color="gray" aria-label="Refresh Quick access, Recent and This PC" loading={navigationQuery.isFetching} onClick={refreshPlaces}>
                              <IconRefresh size={14} />
                            </ActionIcon>
                          </Tooltip>
                        </Group>
                      ) : (
                        <Text size="sm" fw={700} c="dimmed">
                          {section === "pinned" ? "Pinned" : "Recent"}
                        </Text>
                      )}
                      {items.map((item) => {
                        const active = browseData?.current_path === item.path;
                        const pinIndex = pinnedPaths.indexOf(item.path);
                        return (
                          <Group key={`${section}-${item.path}`} gap={4} wrap="nowrap" px="xs" py={6} bg={active ? "light-dark(var(--mantine-primary-color-0), var(--mantine-primary-color-9))" : undefined} style={{ borderRadius: 4, opacity: item.available ? 1 : 0.55 }}>
                            <Button variant="subtle" color={active ? "light-dark(var(--mantine-primary-color-6), var(--mantine-color-white))" : undefined} size="compact-sm" leftSection={shortcutIcon(item)} disabled={!item.available} justify="flex-start" style={{ flex: 1, minWidth: 0 }} onClick={() => navigate(item.path)}>
                              <Text size="sm" truncate title={item.label}>{item.label}</Text>
                            </Button>
                            {item.pinned && <>
                              <ActionIcon size="xs" variant="subtle" color="gray" disabled={pinIndex <= 0} aria-label={`Move ${item.label} up`} onClick={() => movePinned(item.path, -1)}><IconArrowUp size={12} /></ActionIcon>
                              <ActionIcon size="xs" variant="subtle" color="gray" disabled={pinIndex < 0 || pinIndex >= pinnedPaths.length - 1} aria-label={`Move ${item.label} down`} onClick={() => movePinned(item.path, 1)}><IconArrowDown size={12} /></ActionIcon>
                            </>}
                            <ActionIcon size="sm" variant="subtle" color="gray" aria-label={item.pinned ? `Unpin ${item.label}` : `Pin ${item.label}`} onClick={() => togglePinned(item)}>{item.pinned ? <IconPinnedOff size={14} /> : <IconPin size={14} />}</ActionIcon>
                          </Group>
                        );
                      })}
                    </Stack>
                  );
                })}
                {/* Drawn with the shortcuts above it, so the heading never
                    stands alone and then jumps down when they arrive. */}
                {(browseData || navigationQuery.data) && <Stack gap={3}>
                  <Text size="sm" fw={700} c="dimmed">This PC</Text>
                  {browseRoots.map((root) => <Button key={root.path} variant="subtle" color={browseData?.current_path === root.path ? "var(--mantine-primary-color-6)" : undefined} size="compact-sm" leftSection={root.name === "Home" ? <IconHome size={15} /> : <IconFolder size={15} />} justify="flex-start" onClick={() => navigate(root.path)} title={root.name}>{root.name}</Button>)}
                </Stack>}
                </Stack>
              </Box>
            </ScrollArea>
          </Paper>
          <Box
            role="separator"
            aria-orientation="vertical"
            aria-label="Resize quick-access panel"
            aria-valuemin={IMPORT_BROWSER_LEFT_PANE_MIN}
            aria-valuemax={IMPORT_BROWSER_LEFT_PANE_MAX}
            aria-valuenow={leftPaneWidth}
            tabIndex={0}
            onPointerDown={beginPaneResize}
            onKeyDown={(event) => {
              if (event.key !== "ArrowLeft" && event.key !== "ArrowRight") return;
              event.preventDefault();
              adjustPaneWidth(event.key === "ArrowLeft" ? -16 : 16);
            }}
            onMouseEnter={() => setDividerHovered(true)}
            onMouseLeave={() => setDividerHovered(false)}
            onFocus={() => setDividerFocused(true)}
            onBlur={() => setDividerFocused(false)}
            style={{
              width: 12,
              minWidth: 12,
              flexShrink: 0,
              cursor: "col-resize",
              display: "flex",
              alignItems: "center",
              justifyContent: "center",
              userSelect: "none",
              outline: dividerFocused ? "2px solid var(--mantine-primary-color-6)" : undefined,
              outlineOffset: -1,
            }}
          >
            <Group gap={2} wrap="nowrap" aria-hidden="true">
              {[0, 1, 2].map((line) => (
                <Box
                  key={line}
                  w={2}
                  h={32}
                  bg={resizeActive || dividerHovered || dividerFocused
                    ? "var(--mantine-primary-color-6)"
                    : "var(--mantine-color-default-border)"}
                  style={{ borderRadius: 2 }}
                />
              ))}
            </Group>
          </Box>
          </>}
          <Stack gap="sm" style={{ flex: "1 1 0", minWidth: 0, minHeight: mode === "files" ? 0 : undefined, overflow: "hidden" }}>
            {mode === "files" && <SegmentedControl aria-label="File search scope" value={indexedScope ? "indexed" : "folder"} onChange={(value) => { setIndexedScope(value === "indexed"); if (value === "indexed") { setSearchPanelTab("filters"); setPreviewCollapsed(false); } }} data={[{ value: "folder", label: "This folder" }, { value: "indexed", label: "Search indexed locations" }]} />}
            {!indexedScope && <>
            <Group gap="xs" wrap="nowrap">
              <Tooltip label="Back to previous folder" withArrow>
                <ActionIcon variant="default" size="lg" aria-label="Back to previous folder" disabled={!previousFolder || browseQuery.isFetching} onClick={goBack}><IconArrowLeft size={18} /></ActionIcon>
              </Tooltip>
              <Tooltip label="Forward to next folder" withArrow>
                <ActionIcon variant="default" size="lg" aria-label="Forward to next folder" disabled={!forwardFolder || browseQuery.isFetching} onClick={goForward}><IconArrowRight size={18} /></ActionIcon>
              </Tooltip>
              <ActionIcon variant="default" size="lg" aria-label="Go to parent folder" disabled={!browseData?.parent_path || listingStale} onClick={() => navigate(browseData?.parent_path ?? null)}><IconArrowUp size={18} /></ActionIcon>
              <Paper
                withBorder
                radius="md"
                px="xs"
                style={{ flex: 1, minWidth: 0, minHeight: 40, display: "flex", alignItems: "center", cursor: pathEditing ? "text" : "text" }}
                onClick={(event) => {
                  if (pathEditing || (event.target instanceof HTMLElement && event.target.closest("button"))) return;
                  enterPathEdit();
                }}
              >
                {pathEditing ? (
                  <ImportPathEditor
                    initialPath={pathInput}
                    inputRef={pathInputRef}
                    error={pathEditError}
                    onClearError={() => setPathEditError(null)}
                    onSubmit={submitPathEdit}
                    onCancel={escapePathEdit}
                    onBlur={() => { if (!pendingPathEditTarget) cancelPathEdit(); }}
                  />
                ) : (
                  <ImportPathBreadcrumbBar path={shownPath} navRef={breadcrumbNavRef} onNavigate={navigate} onEdit={enterPathEdit} />
                )}
                {showRefreshLoading && (
                  <Group gap={6} wrap="nowrap" ml="xs" style={{ flexShrink: 0 }} role="status" aria-live="polite">
                    <Loader size={14} />
                    <Text size="xs" c="dimmed" visibleFrom="sm">Opening…</Text>
                  </Group>
                )}
              </Paper>
              <ActionIcon variant="default" size="lg" aria-label="Refresh folder" loading={showRefreshLoading} onClick={refreshFolder}><IconRefresh size={17} /></ActionIcon>
            </Group>
            {/* Narrow windows: the buttons wrap below the search field instead of overlapping it. */}
            <Group gap="xs" wrap="wrap">
              <TextInput size="md" placeholder="Search this folder" leftSection={<IconSearch size={15} />} value={search} onChange={(event) => setSearch(event.currentTarget.value)} style={{ flex: "1 1 12rem", minWidth: 0 }} />
              {mode === "files" && <Button variant={showFolders ? "default" : "light"} aria-pressed={!showFolders} onClick={() => setShowFolders((current) => !current)}>
                {showFolders ? "Hide folders" : "Show folders"}
              </Button>}
              {mode === "files" && <Button variant={hideUnavailable ? "light" : "default"} aria-pressed={hideUnavailable} onClick={() => setHideUnavailable((current) => !current)}>
                {hideUnavailable ? "Show unavailable" : "Hide unavailable"}
              </Button>}
              {mode === "files" && <Button variant="default" disabled={shownSelection.disabled} onClick={toggleShownSelection}>{allVisibleSelected ? "Clear shown" : "Select shown"}</Button>}
            </Group>
            {!indexedScope && unreachableNotice && (
              <Alert
                color="orange"
                p="xs"
                icon={<IconAlertTriangle size={16} />}
              >
                <Group gap="sm" wrap="nowrap" align="center">
                  <Text size="sm" style={{ flex: 1, minWidth: 0 }}>
                    {importUnreachableFolderText(unreachableNotice.reason)}{" "}
                    <Text span size="sm" fw={500} style={{ wordBreak: "break-all" }}>{unreachableNotice.path}</Text>
                    {unreachableRetried && !browseQuery.isFetching ? `. ${importStillUnreachableText(unreachableNotice.reason)}` : "."}
                  </Text>
                  <Group gap="xs" wrap="nowrap" style={{ flex: "none" }}>
                  <Button
                    size="compact-sm"
                    variant="default"
                    leftSection={<IconRefresh size={14} />}
                    loading={browseQuery.isFetching}
                    onClick={() => {
                      setUnreachableRetried(true);
                      if (unreachableNotice.start) {
                        // Try the failed folder again; a second failure falls back again.
                        historyInitialRequestRef.current = { path: unreachableNotice.path };
                        setRequestedPath(unreachableNotice.path);
                      } else {
                        void browseQuery.refetch();
                      }
                    }}
                    style={{ flex: "none" }}
                  >
                    Retry
                  </Button>
                  <CloseButton size="sm" aria-label="Dismiss" onClick={() => setDismissedUnreachable(unreachableNotice.path)} />
                  </Group>
                </Group>
              </Alert>
            )}
            {browseQuery.isError && browseData && !pendingPathEditTarget && !pathEditError && !startRecovering && (
              <Alert color="orange" p="xs" icon={<IconAlertTriangle size={16} />}>
                Couldn’t refresh this folder. Showing the last successful listing; use Refresh to try again.
              </Alert>
            )}
            </>}
            <Group align="stretch" gap="sm" wrap="nowrap" style={{ flex: mode === "files" ? 1 : undefined, minHeight: mode === "files" ? 0 : undefined, minWidth: 0 }}>
            <Stack gap="sm" style={{ flex: "1 1 0", minWidth: 0, minHeight: mode === "files" ? 0 : undefined }}>
            <Paper withBorder p={0} style={{ position: "relative", flex: "1 1 0", minWidth: 0, minHeight: mode === "files" ? 0 : undefined, display: mode === "files" ? "flex" : undefined, flexDirection: mode === "files" ? "column" : undefined }}>
              {showRefreshLoading && (
                <Progress
                  value={100}
                  size={3}
                  animated
                  radius={0}
                  color="var(--mantine-primary-color-6)"
                  aria-label="Opening folder"
                  style={{ position: "absolute", top: 0, left: 0, right: 0, zIndex: 6, pointerEvents: "none" }}
                />
              )}
              {mode === "files" && <Box p="xs" style={{ flex: 1, minHeight: 0, display: indexedScope ? "flex" : "none", flexDirection: "column" }}><IndexedSourceSearch sourceRejections={sourceRejections} onlineOnlyPaths={freshOnlineOnlyPaths}
                  headerHints={headerHints} readModes={readModes} onTryPermissive={(file) => { setIndexedPreviewEntry(file); tryPermissive(file); }} onOpenEntity={onClose} filterContainer={searchFilterHost} onFilterCount={setSearchFilterCount} onOpenFilters={() => { setPreviewCollapsed(false); setSearchPanelTab("filters"); }} active={indexedScope && opened} onReveal={(file) => { const folder = file.path.slice(0, Math.max(file.path.lastIndexOf("/"), file.path.lastIndexOf("\\")) + 1); navigate(folder); pendingRevealRef.current = { path: file.path, folder }; setHideUnavailable(false); setFocusedEntryPath(file.path); setIndexedPreviewEntry(file); setSelectedPreviewPath(file.path); }} onDialogChange={setSearchDialogOpen} onPopupChange={setSearchPopupOpen} selected={selections.indexed} currentPath={browseData?.current_path} onPreview={(file) => { setIndexedPreviewEntry(file); setSelectedPreviewPath(file.path); setSearchPanelTab("preview"); setPreviewCollapsed(false); }} onSelection={(next, files) => {
                setHeaderHints((current) => { const hints = new Map(current); for (const file of files) if (!hints.has(file.path) && next.has(file.path) && file.recognition === "recognized" && !/\.mpr$/i.test(file.path)) hints.set(file.path, { path: file.path, supplier: file.supplier, technique: file.metadata.technique ?? null, source_format: file.extension, cycle_count: null, registered: file.registered, cells: file.cells, compatible: file.recognition === "recognized", error: null, from_index: true }); return hints; });
                setSelected(next, "indexed");
              }} /></Box>}
              {!indexedScope && ((browseQuery.isPending || startRecovering) && !browseData ? <Box style={{ height: mode === "files" ? "100%" : IMPORT_BROWSER_VIEWPORT_HEIGHT }} data-import-listing-loading>{showFirstOpening && <Group gap="xs" px="md" py="sm" wrap="nowrap" role="status"><Loader size="xs" /><Text size="sm" c="dimmed">{probeRemembered && requestedPath ? "Checking the last folder you used…" : openingFolderText(requestedPath)}</Text></Group>}</Box> : browseQuery.isError && !browseData ? <Center style={{ height: mode === "files" ? "100%" : IMPORT_BROWSER_VIEWPORT_HEIGHT }} px="lg"><Alert color="red" w="100%" maw={520} icon={<IconAlertTriangle size={16} />} title="This folder couldn't be opened"><Stack gap="xs"><Text size="sm">{browseQuery.error instanceof Error ? browseQuery.error.message : "This folder could not be opened."}</Text>{requestedPath && <Text size="xs" c="dimmed" truncate title={requestedPath}>{requestedPath}</Text>}<Group gap="xs"><Button size="compact-sm" variant="default" leftSection={<IconHome size={14} />} onClick={() => navigate(navigationQuery.data?.default_path ?? null)}>Open default folder</Button><Button size="compact-sm" variant="subtle" leftSection={<IconRefresh size={14} />} onClick={() => void browseQuery.refetch()}>Retry</Button></Group></Stack></Alert></Center> : mode === "folder" ? <ScrollArea h={IMPORT_BROWSER_VIEWPORT_HEIGHT} offsetScrollbars style={{ opacity: showRefreshLoading ? 0.55 : 1, transition: "opacity 150ms ease", userSelect: "none" }}><Stack gap={2} p="xs">{listingStale ? <Box h={160} data-import-listing-loading>{showOpeningFolder && <Group gap="xs" px="xs" py="xs" wrap="nowrap" role="status"><Loader size="xs" /><Text size="sm" c="dimmed">{openingFolderText(requestedPath)}</Text></Group>}</Box> : <>{displayedEntries.filter((entry) => entry.kind === "folder").map((entry) => <Button key={entry.path} variant="subtle" justify="flex-start" leftSection={<IconFolder size={16} />} onClick={() => navigate(entry.path)}><Text size="sm" truncate title={entry.path}>{entry.name}</Text></Button>)}{!displayedEntries.some((entry) => entry.kind === "folder") && <Text size="sm" c="dimmed" p="sm">{folderPurpose === "search" ? "No subfolders here. You can index the current folder." : "No subfolders here. You can use the current folder."}</Text>}</>}</Stack></ScrollArea> : <ScrollArea viewportRef={entryViewportRef} viewportProps={{ style: { boxSizing: "border-box" } }} h={mode === "files" ? "100%" : IMPORT_BROWSER_VIEWPORT_HEIGHT} style={mode === "files" ? { height: "100%", opacity: showRefreshLoading ? 0.55 : 1, transition: "opacity 150ms ease" } : { opacity: showRefreshLoading ? 0.55 : 1, transition: "opacity 150ms ease" }} scrollbarSize={IMPORT_BROWSER_SCROLLBAR_SIZE} type="auto" offsetScrollbars onScrollPositionChange={({ y }) => setEntryScrollTop(y)}><Box ref={tableRootRef} style={{ minWidth: "calc(40px + 64px + var(--import-name-width) + var(--import-extension-width) + var(--import-supplier-width) + var(--import-protocol-width) + var(--import-size-width) + var(--import-modified-width))", boxSizing: "border-box", paddingBottom: IMPORT_BROWSER_SCROLLBAR_SIZE + 8, ...browserGridStyle }}><Stack gap={0}>
                <Box px="sm" py={8} bg="light-dark(var(--mantine-color-gray-0), var(--mantine-color-dark-6))" style={{ minHeight: IMPORT_BROWSER_HEADER_HEIGHT, boxSizing: "border-box", borderBottom: "1px solid var(--mantine-color-default-border)", display: "grid", alignItems: "center", gap: 8, gridTemplateColumns, position: "sticky", top: 0, zIndex: 3 }}>
                  <Checkbox aria-label="Select all visible importable files" checked={allVisibleSelected} indeterminate={someVisibleSelected && !allVisibleSelected} disabled={shownSelection.disabled} onChange={toggleShownSelection} style={{ position: "sticky", left: "var(--mantine-spacing-sm)", zIndex: 5, background: "light-dark(var(--mantine-color-gray-0), var(--mantine-color-dark-6))" }} />
                  {(["name", "extension", "supplier", "protocol", "size", "modified"] as const).map(renderHeaderCell)}
                </Box>
                {listingStale ? <Box h={300} data-import-listing-loading>{showOpeningFolder && <Box px="sm" py="sm" role="status" style={{ position: "sticky", left: 0, width: "fit-content", display: "grid", gridTemplateColumns: "40px auto", gap: 8, alignItems: "center" }}><Loader size="xs" /><Text size="sm" c="dimmed">{openingFolderText(requestedPath)}</Text></Box>}</Box> : displayedEntries.length === 0 ? <Center h={300}>{checkingText ? <Group gap="xs" wrap="nowrap" role="status"><Loader size="xs" /><Text size="sm">{checkingText}</Text></Group> : <Text size="sm" c="dimmed">No folders or supported cycler files here.</Text>}</Center> : <>
                  <Box h={leadingSpacerHeight} aria-hidden="true" />
                  {renderedEntries.map((entry, renderedIndex) => {
                  const isFolder = entry.kind === "folder";
                  const hint = headerHints.get(entry.path);
                  const folderState = isFolder ? folderSelectionState(entry, selected, importMemberPaths(reviewMembers.get(importSourcePathKey(entry.path)))) : "none";
                  const rowSelected = isImportFileSelected(selected, entry.path) || folderState !== "none";
                  const previewActive = selectedPreviewPath === entry.path;
                  const rowFocused = focusedEntryPath === entry.path;
                  const selectedForeground = "light-dark(var(--mantine-color-black), var(--mantine-color-white))";
                  const rowBackground = isImportFileSelected(selected, entry.path) || folderState === "some"
                    ? "light-dark(var(--mantine-primary-color-0), var(--mantine-primary-color-9))"
                    : previewActive || rowFocused
                      ? "light-dark(var(--mantine-color-gray-1), var(--mantine-color-dark-5))"
                      : "var(--mantine-color-body)";
                  const disabledFile = unavailableFile(entry);
                  const registeredFile = isRegisteredFile(entry);
                  const metadataColor = rowSelected ? selectedForeground : "dimmed";
                  const folderCheckboxDisabled = isFolder && isImportFolderCheckboxDisabled(entry, knownFolderImportability.get(entry.path));
                  const cellStyle: CSSProperties = { minWidth: 0, overflow: "hidden", textOverflow: "ellipsis", whiteSpace: "nowrap", alignSelf: "center" };
                  const scanPending = headerScanPending(entry);
                  const sourceRejection = importSourceRejection(sourceEntry(entry), sourceRejections);
                  const headerError = importHeaderError(hint, mprReadModeForPath(entry.path, readModes));
                  const recoverableMpr = !registeredFile && !hint?.permissive_error && canTryPermissiveMpr(sourceEntry(entry), Boolean(sourceRejection || hint?.compatible === false));
                  const disabledReason = registeredFile ? `${importedSourceLabel(hint?.cells)} Click to preview.`
                    : sourceRejection ? `Cannot import: ${sourceRejection.error}. Click to view the error.`
                    : headerError
                      ? `${headerError} Click to view the error.`
                      : hint?.error && hint.compatible !== false
                        ? `Header scan unavailable: ${hint.error}. Select to try importing, or use Refresh to retry the scan.`
                        : scanPending ? "Checking whether this file can be imported. Click to preview while the check finishes." : null;
                  const rowInstructions = isFolder
                    ? `Double-click or press Enter to open ${entry.name}. Press Space or Ctrl-click to include its files.`
                    : registeredFile
                      ? `${importedSourceLabel(hint?.cells)} Click or press Enter to preview ${entry.name}.`
                      : sourceRejection || headerError
                        ? `Cannot import ${entry.name}. Click or press Enter to view the error.`
                      : scanPending
                        ? `Import eligibility is being checked. Click or press Enter to preview ${entry.name}; selection will be available if the file can be imported.`
                        : `Click to preview ${entry.name}. Press Space or Ctrl-click to include it; Shift-click selects a range; double-click includes it.`;
                  return <Box
                    key={entry.path}
                    data-import-entry-index={firstRenderedEntry + renderedIndex}
                    px="sm"
                    role={isFolder ? "button" : "option"}
                    aria-label={rowInstructions}
                    aria-disabled={!isFolder && disabledFile && !recoverableMpr}
                    aria-selected={!isFolder ? isImportFileSelected(selected, entry.path) : undefined}
                    aria-current={previewActive ? "true" : undefined}
                    tabIndex={0}
                    title={disabledFile ? disabledReason ?? undefined : hint?.error ? disabledReason ?? undefined : rowInstructions}
                    style={{ height: IMPORT_BROWSER_ENTRY_ROW_HEIGHT, boxSizing: "border-box", cursor: "pointer", opacity: disabledFile && !scanPending && !recoverableMpr ? 0.52 : 1, borderBottom: "1px solid var(--mantine-color-default-border)", background: rowBackground, display: "grid", alignItems: "center", gap: 8, gridTemplateColumns, userSelect: "none" }}
                    onMouseEnter={() => prefetchHoveredExcelPreview(entry)}
                    onMouseLeave={() => {
                      if (xlsxHoverPrefetchTimer.current !== null) {
                        clearTimeout(xlsxHoverPrefetchTimer.current);
                        xlsxHoverPrefetchTimer.current = null;
                      }
                    }}
                    onClick={(event) => { if ((event.target as HTMLElement).closest("button")) return; activateRow(entry, event.shiftKey, event.ctrlKey, event.metaKey); }}
                    onDoubleClick={(event) => {
                      event.preventDefault();
                      const target = event.target;
                      if (target instanceof Element && target.closest("input, label, [role='checkbox'], button")) return;
                      if (isFolder) navigate(entry.path);
                      else includeFile(entry);
                    }}
                    onFocus={() => {
                      setFocusedEntryPath(entry.path);
                      if (canPreviewFile(entry)) setSelectedPreviewPath(entry.path);
                    }}
                    onBlur={(event) => {
                      if (!event.currentTarget.contains(event.relatedTarget as Node | null)) {
                        setFocusedEntryPath(null);
                      }
                    }}
                    onKeyDown={(event) => handleRowKeyDown(entry, event)}
                  >
                    <Checkbox
                      aria-label={isFolder ? `Select all importable files in ${entry.name}` : `Select ${entry.name}`}
                      checked={isFolder ? folderState === "all" : isImportFileSelected(selected, entry.path)}
                      indeterminate={isFolder && folderState === "some"}
                      disabled={isFolder ? folderCheckboxDisabled : disabledFile}
                      style={{ position: "sticky", left: "var(--mantine-spacing-sm)", zIndex: 2, background: rowBackground }}
                      onClick={(event) => event.stopPropagation()}
                      onChange={(event) => {
                        const native = event.nativeEvent as MouseEvent;
                        if (isFolder) {
                          activateFolderCheckbox(entry, native.shiftKey);
                          return;
                        }
                        toggleFile(entry, native.shiftKey, native.ctrlKey, native.metaKey);
                      }}
                    />
                    <Group gap="xs" wrap="nowrap" style={{ position: "sticky", left: "calc(var(--mantine-spacing-sm) + 48px)", zIndex: 2, width: "var(--import-name-width)", minWidth: 0, boxSizing: "border-box", overflow: "hidden", background: rowBackground }}>
                      {isFolder
                        ? <IconFolder size={17} color={rowSelected ? selectedForeground : "var(--mantine-primary-color-6)"} />
                        : isOnlineOnlyEntry(entry, hint)
                          ? <OnlineOnlyFileIcon size={17} color={rowSelected ? selectedForeground : undefined} />
                          : <IconFile size={17} color={rowSelected ? "light-dark(var(--mantine-color-gray-7), var(--mantine-color-gray-1))" : "var(--mantine-color-gray-6)"} />}
                      <Box w={22} style={{ display: "grid", placeItems: "center", flexShrink: 0 }}>
                        {registeredFile && <RegisteredFileInfo filename={entry.name} cells={hint?.cells} />}
                        {!isFolder && !registeredFile && (sourceRejection || headerError) && <Tooltip label={disabledReason ?? "The protocol is not supported by CellXplorer."} withArrow><IconAlertTriangle size={16} color="var(--mantine-color-red-6)" aria-label={disabledReason ?? "Unsupported file"} style={{ opacity: 0.8 }} /></Tooltip>}
                      </Box>
                      <Text size="md" truncate title={registeredFile ? `${entry.name} — ${importedSourceLabel(hint?.cells)}` : entry.name} style={{ flex: 1, minWidth: 0 }}>{entry.name}</Text>
                      {recoverableMpr && <Button size="compact-xs" color="orange" variant="light" style={{ flexShrink: 0 }} aria-label={`Try Permissive reading for ${entry.name}`} onClick={(event) => { event.stopPropagation(); tryPermissive(entry); }}>Try Permissive</Button>}
                    </Group>
                    <Text size="sm" c={metadataColor} truncate title={isFolder ? undefined : importEntryExtension(entry)} style={cellStyle}>{isFolder ? "" : importEntryExtension(entry)}</Text>
                    <Text size="sm" c={metadataColor} truncate title={isFolder ? undefined : importEntrySupplier(entry, hint)} style={cellStyle}>{isFolder ? "" : importEntrySupplier(entry, hint)}</Text>
                    {!isFolder && isOnlineOnlyEntry(entry, hint)
                      ? <Text size="sm" c={metadataColor} truncate title={ONLINE_ONLY_EXPLANATION} style={cellStyle}>{ONLINE_ONLY_LABEL}</Text>
                      : <Text size="sm" c={metadataColor} truncate title={hint?.error ?? hint?.technique ?? undefined} style={cellStyle}>{isFolder ? "" : hint?.technique ?? (headerHintsPending ? "…" : "—")}</Text>}
                    <Text size="sm" c={metadataColor} ta="right" style={cellStyle}>{entry.size === null ? "" : formatMegabytes(entry.size)}</Text>
                    <Text size="sm" c={metadataColor} truncate title={entry.modified_at ?? undefined} style={cellStyle}>{entry.modified_at ? new Date(entry.modified_at).toLocaleString() : ""}</Text>
                  </Box>;
                  })}
                  <Box h={trailingSpacerHeight} aria-hidden="true" />
                </>}
              </Stack></Box></ScrollArea>)}
              {mode === "files" && (!indexedScope || selectedEntries.length > 0) && (
                <Group gap="sm" px="sm" py="xs" wrap="nowrap" style={{ flexShrink: 0, borderTop: "1px solid var(--mantine-color-default-border)" }}>
                  <Text size="sm" c="dimmed" role="status">{selectionSummary} selected</Text>
                  <Button ref={reviewButton} size="compact-sm" variant="default" aria-haspopup="dialog"
                    disabled={!selectedEntries.length} onClick={() => setReviewOpen(true)}>Review selection</Button>
                  {/* Spec 129.1 F: held files are announced here, where the footer is always in view. */}
                  {!indexedScope && !listingStale && checkingText && displayedEntries.length > 0
                    ? <Group gap="xs" wrap="nowrap" ml="auto" role="status" style={{ minWidth: 0 }}><Loader size="xs" /><Text size="sm" truncate>{checkingText}</Text></Group>
                    : !indexedScope && !listingStale && !checkingText && leftOutText
                      ? <Text size="sm" c="dimmed" ml="auto" truncate>{leftOutText}</Text>
                      : null}
                </Group>
              )}
            </Paper>
            </Stack>
            {mode === "files" && !previewCollapsed && !(indexedScope && searchDialogOpen) && <Box role="separator" aria-orientation="vertical" aria-label="Resize source preview" tabIndex={0} onPointerDown={beginPreviewResize} onKeyDown={(event) => { if (event.key === "ArrowLeft" || event.key === "ArrowRight") { event.preventDefault(); setPreviewWidth((width) => Math.max(280, Math.min(640, (width ?? 350) + (event.key === "ArrowLeft" ? 16 : -16)))); } }} style={{ width: 8, flexShrink: 0, cursor: "col-resize", alignSelf: "stretch", borderLeft: "2px solid var(--mantine-color-default-border)" }} />}
            {mode === "files" && !(indexedScope && searchDialogOpen) && (
              <Paper withBorder p="xs" style={{ width: previewCollapsed ? 44 : previewWidth ?? "clamp(280px, 28vw, 390px)", maxWidth: indexedScope ? "45%" : "60%", flex: "0 0 auto", minWidth: 0, minHeight: 0, display: "flex", flexDirection: "column" }}>
                <Group justify={previewCollapsed ? "center" : "space-between"} wrap="nowrap" mb={previewCollapsed ? 0 : "xs"}>
                  {!previewCollapsed && (
                    <Tooltip label={selectedPreviewEntry?.path ?? "Select a source file to preview it."} withArrow>
                      <Text size="sm" fw={700} truncate style={{ minWidth: 0 }}>
                        {indexedScope && searchPanelTab === "filters" ? "Search filters" : selectedPreviewEntry ? `Preview · ${selectedPreviewEntry.name}` : "Preview"}
                      </Text>
                    </Tooltip>
                  )}
                  <ActionIcon
                    size="sm"
                    variant="default"
                    aria-label={previewCollapsed ? "Expand selected source preview" : "Collapse selected source preview"}
                    title={previewCollapsed ? "Expand preview" : "Collapse preview"}
                    onClick={() => setPreviewCollapsed((current) => !current)}
                  >{previewCollapsed ? <IconChevronRight size={15} /> : <IconChevronDown size={15} />}</ActionIcon>
                </Group>
                {indexedScope && !previewCollapsed && <SegmentedControl aria-label="Indexed search panel" mb="xs" value={searchPanelTab} onChange={setSearchPanelTab} data={[{ value: "preview", label: "Preview" }, { value: "filters", label: `Filters (${searchFilterCount})` }]} />}
                <div ref={setSearchFilterHost} style={{ display: indexedScope && !previewCollapsed && searchPanelTab === "filters" ? "flex" : "none", flexDirection: "column", flex: 1, minHeight: 0 }} />
                {!previewCollapsed && (!indexedScope || searchPanelTab === "preview") && (
                  <Stack ref={previewScrollRef} gap="xs" style={{ flex: 1, minHeight: 0, overflowY: "auto", overflowX: "hidden", scrollbarGutter: "stable" }}>
                    {selectedPreviewEntry ? (
                      <>
                        {(headerHints.get(selectedPreviewEntry.path)?.registered || (indexedPreviewEntry?.path === selectedPreviewEntry.path && indexedPreviewEntry.registered)) && <ImportedSourceIdentity
                          cells={indexedPreviewEntry?.path === selectedPreviewEntry.path ? indexedPreviewEntry.cells : headerHints.get(selectedPreviewEntry.path)?.cells} onOpen={onClose} />}
                        {/\.mpr$/i.test(selectedPreviewEntry.path) && !selectedHeaderHint?.permissive_error &&
                          <Group justify="space-between" gap="xs"><Text size="sm" fw={700}>MPR reading</Text>
                            <Group gap={4} wrap="nowrap">
                              <SegmentedControl size="xs" aria-label="MPR reading mode" value={selectedReadMode} data={[{ value: "safe", label: "Safe" }, { value: "permissive", label: "Permissive" }]} onChange={(value) => changeReadMode(selectedPreviewEntry, value as MprReadMode)} />
                              <MprReadingHelp />
                            </Group>
                          </Group>}
                        {selectedPreviewOnlineOnly ? (
                          <Alert color="gray" variant="light" icon={<IconCloud size={16} color={ONLINE_ONLY_ICON_COLOR} />} title={ONLINE_ONLY_LABEL} styles={{ title: { color: "var(--mantine-color-bright)" } }}>
                            <Stack gap="xs" align="flex-start">
                              <Text size="sm">
                                {`This file is stored online only. A preview downloads it to this computer${selectedOnlineOnlySize !== null ? ` (${formatMegabytes(selectedOnlineOnlySize)})` : ""}.`}
                              </Text>
                              <Button size="compact-sm" variant="default" onClick={() => setPreviewDownloadAllowed((current) => new Set([...current, selectedPreviewEntry.path]))}>
                                Download and preview
                              </Button>
                            </Stack>
                          </Alert>
                        ) : selectedSourceRejection || selectedPreviewHeaderError ? (
                          <Alert color="red" title={selectedRecoverableMpr ? "Safe reading could not interpret this recording" : "This file cannot be imported"}>
                            <Stack gap="xs"><Text size="sm">{selectedSourceRejection?.error ?? selectedPreviewHeaderError}</Text>
                            {selectedRecoverableMpr && <><Text size="sm">Try Permissive to inspect recorded voltage. Uncertain cycle capacity and CE may be unavailable.</Text><Button size="compact-sm" color="orange" variant="light" onClick={() => tryPermissive(selectedPreviewEntry)}>Try Permissive</Button></>}
                            </Stack>
                          </Alert>
                        ) : previewCloudCheckFailed ? (
                          // Same layout as the online-only alert above: the user
                          // makes the same choice.
                          <Alert color="gray" variant="light" icon={<IconCloud size={16} />} title="Could not check this file" styles={{ title: { color: "var(--mantine-color-bright)" } }}>
                            <Stack gap="xs" align="flex-start">
                              <Text size="sm">If it is stored online only, a preview downloads it to this computer.</Text>
                              <Button size="compact-sm" variant="default" onClick={() => setPreviewDownloadAllowed((current) => new Set([...current, selectedPreviewEntry.path]))}>
                                Preview
                              </Button>
                            </Stack>
                          </Alert>
                        ) : previewAwaitingCloudCheck ? (
                          showPreviewCloudCheck ? (
                            <Center py="md">
                              <Group gap="xs" role="status"><Loader size="xs" /><Text size="xs" c="dimmed">Checking the file…</Text></Group>
                            </Center>
                          ) : null
                        ) : previewMatchesSelection || /\.(ndax|xlsx)$/i.test(selectedPreviewEntry.path) ? (
                          <ImportSourcePreview
                            key={`${selectedPreviewEntry.path}\u0000${readabilityRefreshEpoch}\u0000${selectedReadMode}`}
                            source={previewMatchesSelection ? selectedPreviewQuery.data! : null}
                            quickSourcePath={selectedPreviewEntry.path}
                            sourceFormatHint={selectedHeaderHint?.source_format}
                            quickSourceVersion={selectedPreviewVersion}
                            onQuickPreviewSettled={markQuickPreviewSettled}
                            onSourceRejected={rejectSource}
                            onWarningsOpenChange={setPreviewWarningsOpen}
                            validateQuickExcel={selected.has(selectedPreviewEntry.path)}
                            sourceInspectionLoading={Boolean(
                              (selectedPreviewFallbackKey && quickPreviewFallbackKey === selectedPreviewFallbackKey
                                && !selectedPreviewQuery.isError && !previewMatchesSelection)
                              || (selectedPreviewQuery.isFetching && !previewMatchesSelection),
                            )}
                            availableHeight={previewScrollHeight}
                            inspectionError={selectedPreviewQuery.isError
                              ? selectedPreviewQuery.error instanceof Error
                                ? selectedPreviewQuery.error.message
                                : "This file could not be inspected for preview."
                              : undefined}
                            preferences={previewPreferences}
                            onPreferencesChange={(update) => setPreviewPreferences((current) => ({ ...current, ...update }))}
                          />
                        ) : selectedPreviewQuery.isError ? (
                          <Alert color="orange">{selectedPreviewQuery.error instanceof Error ? selectedPreviewQuery.error.message : "Preview could not be generated."}</Alert>
                        ) : (
                          <Center style={{ flex: 1, minHeight: 240 }}>
                            <Stack gap="xs" align="center">
                              <Loader size="sm" />
                              <Text size="xs" c="dimmed">Preparing preview for this file…</Text>
                            </Stack>
                          </Center>
                        )}
                      </>
                    ) : (
                      <Center style={{ flex: 1, minHeight: 240 }} px="sm">
                        <Text size="sm" c="dimmed" ta="center">Select a supported file to preview voltage, capacity, and cycles.</Text>
                      </Center>
                    )}
                  </Stack>
                )}
              </Paper>
            )}
            </Group>

          </Stack>
        </Group>
      </Stack>
      {reviewOpen && <ImportSelectionReview entries={selectedEntries} summary={selectionSummary}
        origins={reviewOrigins} scanning={scanFolders.length > 0 && !scan.isError} scanNote={scanNote}
        scanFound={scanProgress.data?.discovered_files ?? null} checkNote={reviewCheck}
        scanError={scan.isError ? scan.error.message : null} onRetry={() => void scan.refetch()}
        activePath={selectedPreviewPath} onClose={closeReview}
        onClear={() => { setSelected(new Map()); setScanNote(null); setSelectedPreviewPath(null); }}
        onRemove={paths => setSelected(current => { const next = new Map(current); for (const path of paths) next.delete(path); return next; })}
        onPreview={path => {
          setSelectedPreviewPath(path);
          setPreviewCollapsed(false);
          setSearchPanelTab("preview");
          closeReview();
        }} />}
    </ImportModalShell>
  );
}
