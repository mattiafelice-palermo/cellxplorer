import { importSourcePathKey } from "../importSourceReadability";
import { useFocusAfterRemoval } from "../useFocusAfterRemoval";
import { buildImportFolderTree, flattenImportFolderTree, type FolderImportNode } from "../importFolderTree";
import { CellMassInput } from "../components/CellMassInput";
import { inspectPathsWithReadModes, mprReadModeForPath, type MprReadModes } from "../mprReadMode";
import {
  Alert,
  Anchor,
  CloseButton,
  Badge,
  Box,
  Button,
  Center,
  Checkbox,
  Collapse,
  Divider,
  Group,
  Loader,
  Modal,
  MultiSelect,
  NumberInput,
  Paper,
  ScrollArea,
  Select,
  SegmentedControl,
  Stack,
  Switch,
  Table,
  Text,
  Textarea,
  TextInput,
  Title,
  Tooltip,
} from "@mantine/core";
import { ContinuedModeNotice } from "../components/ContinuedModeNotice";
import { notifications } from "@mantine/notifications";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import {
  IconAlertTriangle,
  IconArrowLeft,
  IconCheck,
  IconChevronDown,
  IconChevronRight,
  IconDeviceFloppy,
  IconFileImport,
  IconCloud,
  IconFile,
  IconFolder,
  IconEye,
  IconGripVertical,
  IconInfoCircle,
  IconPlus,
  IconRefresh,
  IconTable,
  IconUpload,
  IconX,
} from "@tabler/icons-react";
import {
  DragEvent,
  ReactNode,
  useCallback,
  useEffect,
  useMemo,
  useRef,
  useState,
  type Dispatch,
  type SetStateAction,
} from "react";
import { useNavigate, useSearchParams } from "react-router-dom";
import { createAnalysisForCells } from "../components/NewAnalysisFromCellsModal";
import { defaultAnalysisNameForCells, importedAnalysisEntries, IMPORT_ANALYSIS_CONFIRM_ABOVE } from "../cellAnalysisCreate";
import { SelectInitialTitleInput } from "../features/analyses/SelectInitialTitleInput";
import { importedCellHighlightKey, queueImportedCells, type ImportedCellHighlight } from "../importedCellHighlight";
import {
  batchDuplicateOf,
  conflictFileLabels,
  draftConflictLabel,
  skippedCopiesWithSameName,
  duplicateRemovalPlan,
  duplicateRemovalTooltip,
  existingCellNameIndex,
  includedReviewDrafts,
  stagedFileDisplayName,
  removedDraftSnapshot,
  restoreRemovedDrafts,
  reviewNameConflicts,
  serverNameConflicts,
} from "../importReviewConflicts";
import { ONLINE_ONLY_LABEL, listedOnlineOnlyPaths, onlineOnlyDownload, onlineOnlyRefusals, previewRefusal, OnlineOnlyRefusedError, withAgreedPaths } from "../cloudFiles";
import { ONLINE_ONLY_ICON_COLOR } from "../cloudFiles";
import { OnlineOnlyDownloadModal, OnlineOnlyFileIcon, useOnlineOnlyAutoDownload, useOnlineOnlyImportGate } from "../components/OnlineOnlyDownload";

import {
  ActiveMaterialPresetSettings,
  ElectrodeAreaPresetSettings,
  ImportFolderFile,
  ImportFolderSelectionResult,
  ImportSkippedSummary,
  ImportPreview,
  ImportInspectResult,
  ImportFolderWatchDraft,
  ImportPreviewResult,
  ImportRawDataResult,
  BackgroundJob,
  ApiError,
  get,
  post,
  Tree,
} from "../api";
import Plot from "../components/Plot";
import { ImportSourcePreview } from "../components/ImportSourcePreview";
import { AddScientificPresetButton } from "../components/AddScientificPresetButton";
import { ContinuedImportEditor, type ContinuedCellDraft } from "../components/ContinuedImportEditor";
import { FolderTrackingSettingsModal } from "../components/FolderTrackingSettingsModal";
import { continuedImportChannel, type ContinuedImportSubmissionState } from "../continuedImportWorkspacePolicy";
import { folderTrackingEligibility, folderTrackingInlineSummary } from "../folderTrackingPolicy";
import {
  ImportFilesystemPickerModal as SharedImportFilesystemPickerModal,
  type ImportSourceSelection,
} from "../components/ImportFilesystemPickerModal";
import {
  ImportInfoHint,
  ImportModalPrimaryActions,
  ImportModalShell,
} from "../components/ImportModalShell";
import { ImportProgressPanel } from "../components/ImportProgressPanel";
import { addDebugEvent } from "../debug";
import { nominalCapacityFromMass } from "../scientificMetadata";
import {
  LARGE_IMPORT_WARNING_THRESHOLD,
  formatImportBytes,
  summarizeImportSelection,
} from "../importSelectionSummary";
import { estimateImportTiming, readImportTimingHistory } from "../importTiming";
import {
  cleanupStagedReplicateGroups,
  focusAfterDraftRemoval,
  toggleReviewCardSelection,
  isRegisteredExactDuplicate,
  removeStagedDraft,
  type DraftRemovalFocus,
} from "../importDraftPolicy";
import {
  importRegistrationSuccessMessage,
  importRegistrationUiState,
  importPreparationState,
  newImportJobToken,
  type ImportProgressStage,
} from "../importProgress";
import { recordImportTimingSample } from "../importTiming";
import { defaultImportCellName } from "../importNamePolicy";
import { useImportJobProgress } from "../useImportJobProgress";
import {
  importPreviewQueryKey,
  importPreviewRequest,
  importPreviewStateFromResult,
  importDraftWindow,
  shouldRequestImportPreview,
  type ImportPreviewDraftState,
  type ImportPreviewState,
} from "../importPreviewPolicy";
import {
  countNewImportableInspectionFiles,
  formatSkippedFolderSourcesSummary,
  importInspectionCandidateMatchesSearch,
  importInspectionFailurePathSet,
  importSelectableInspectionPaths,
  mergeImportInspectionFailures,
  orderInspectedFiles,
  reuseImportInspection,
  type ImportInspectionFailure,
} from "../importInspectionPolicy";

/** Two fields side by side that stack when the panel is narrow (Spec 129.2 C). */
const IMPORT_FIELD_PAIR_STYLE: React.CSSProperties = {
  display: "grid",
  gridTemplateColumns: "repeat(auto-fit, minmax(10.5rem, 1fr))",
  gap: "var(--mantine-spacing-md)",
  alignItems: "start",
};

export type ImportDraft = ImportPreview & {
  cell_name: string;
  description: string;
  metadata: Record<string, string>;
  preview_state: ImportPreviewState;
  preview_loading: boolean;
  active_mass_mg_override: number | null;
  nominal_capacity_mah_override: number | null;
  electrode_area_cm2_override: number | null;
  active_material_selection: string;
  active_material_preset_id: string | null;
  active_material_name: string | null;
  active_material_specific_capacity_mah_g: number | null;
  electrode_area_selection: string;
  electrode_area_preset_id: string | null;
  electrode_area_preset_name: string | null;
};

function useImportPreviewLoader(
  setDrafts: Dispatch<SetStateAction<ImportDraft[]>>,
) {
  const inFlight = useRef(new Map<string, Promise<ImportPreviewResult>>());
  const controllers = useRef(new Map<string, AbortController>());
  const ready = useRef(new Map<string, ImportPreviewResult>());
  const requestVersions = useRef(new Map<string, number>());
  const sessionVersion = useRef(0);

  const cancel = useCallback(() => {
    sessionVersion.current += 1;
    controllers.current.forEach((controller) => controller.abort());
    controllers.current.clear();
    inFlight.current.clear();
    ready.current.clear();
    requestVersions.current.clear();
  }, []);

  const load = useCallback((draft: ImportPreviewDraftState, retry = false) => {
    if (draft.metadata_only) return;
    const currentSession = sessionVersion.current;
    const previewKey = importPreviewQueryKey(draft.hash, draft.read_mode)[1];
    const version = (requestVersions.current.get(draft.staged_name) ?? 0) + 1;
    requestVersions.current.set(draft.staged_name, version);

    const apply = (state: ImportPreviewState) => {
      setDrafts((current) => current.map((item) => {
        if (
          currentSession !== sessionVersion.current
          ||
          item.staged_name !== draft.staged_name
          || item.hash.toLowerCase() !== draft.hash.toLowerCase()
          || requestVersions.current.get(draft.staged_name) !== version
        ) {
          return item;
        }
        return {
          ...item,
          preview_state: state,
          preview_loading: state.status === "loading",
          capacity_preview: state.status === "ready"
            ? state.preview.capacity_preview
            : state.status === "loading"
              ? null
              : item.capacity_preview,
          preview_error: state.status === "error"
            ? state.message
            : state.status === "ready"
              ? state.preview.preview_error
              : null,
        };
      }));
    };

    if (!retry) {
      const cached = ready.current.get(previewKey);
      if (cached) {
        apply(importPreviewStateFromResult(cached));
        return;
      }
    } else {
      ready.current.delete(previewKey);
    }

    apply({ status: "loading" });
    let request = inFlight.current.get(previewKey);
    if (!request) {
      const controller = new AbortController();
      addDebugEvent("import:previewRequested", {
        staged_name: draft.staged_name,
        filename: draft.filename,
        preview_key: previewKey,
      });
      request = post<ImportPreviewResult>(
        "/api/imports/preview",
        importPreviewRequest(draft),
        { signal: controller.signal },
      );
      controllers.current.set(previewKey, controller);
      inFlight.current.set(previewKey, request);
    }
    request
      .then((result) => {
        if (currentSession !== sessionVersion.current) return;
        ready.current.set(previewKey, result);
        addDebugEvent("import:previewReady", {
          staged_name: draft.staged_name,
          points: result.capacity_preview?.x.length ?? 0,
          error: result.preview_error,
          preview_key: previewKey,
        });
        apply(importPreviewStateFromResult(result));
      })
      .catch((error: Error) => {
        if (currentSession !== sessionVersion.current) return;
        addDebugEvent("import:previewFailed", {
          staged_name: draft.staged_name,
          error: error.message,
          preview_key: previewKey,
        });
        apply({ status: "error", message: error.message });
      })
      .finally(() => {
        if (inFlight.current.get(previewKey) === request) {
          inFlight.current.delete(previewKey);
          controllers.current.delete(previewKey);
        }
      });
  }, [setDrafts]);

  useEffect(() => cancel, [cancel]);
  return { load, cancel };
}

type ImportReplicateDraft = {
  id: string;
  name: string;
  description: string;
  staged_names: string[];
};

type FolderImportCandidate = ImportFolderFile;

type FolderImportTreeRow =
  | { kind: "folder"; node: FolderImportNode; depth: number }
  | { kind: "file"; candidate: FolderImportCandidate; depth: number };

const FOLDER_IMPORT_ROW_HEIGHT = 34;
const FOLDER_IMPORT_ROW_OVERSCAN = 8;
const IMPORT_DRAFT_ROW_HEIGHT = 104;
const IMPORT_DRAFT_ROW_OVERSCAN = 6;

function folderSelectionDownload(files: readonly FolderImportCandidate[]) {
  return onlineOnlyDownload(files.map((file) => ({ path: file.path ?? file.relative_path, kind: "file" as const, size: file.size, online_only: file.online_only })));
}

/**
 * Review round 2 (L3): the folder review asked (Spec 129 I) exactly when a selected file is online only.
 * Review round 7 (L1): the agreement covers those files only, named one by one.
 */
function folderSelectionAgreedPaths(files: readonly FolderImportCandidate[]): string[] {
  return listedOnlineOnlyPaths(files);
}

function folderCandidateKey(candidate: FolderImportCandidate) {
  return candidate.path ?? candidate.relative_path;
}

function FolderImportSelectionModal({
  opened,
  rootName,
  candidates,
  initialSelectedPaths,
  skipped,
  failures,
  loading,
  progress,
  onBack,
  onClose,
  onCancelLoading,
  onConfirm,
}: {
  opened: boolean;
  rootName: string;
  candidates: FolderImportCandidate[];
  initialSelectedPaths: string[] | null;
  skipped?: ImportSkippedSummary | null;
  failures: ImportInspectionFailure[];
  loading: boolean;
  progress?: ReactNode;
  onBack: (selected: FolderImportCandidate[]) => void;
  onClose: () => void;
  onCancelLoading?: () => void;
  onConfirm: (selected: FolderImportCandidate[]) => void;
}) {
  const [selected, setSelected] = useState<Set<string>>(new Set());
  const [search, setSearch] = useState("");
  const [lastSelected, setLastSelected] = useState<string | null>(null);
  const [focusedKey, setFocusedKey] = useState<string | null>(null);
  const [rootsExpanded, setRootsExpanded] = useState(false);
  const [skippedExpanded, setSkippedExpanded] = useState(false);
  const [treeScrollTop, setTreeScrollTop] = useState(0);
  // Spec 129 I: online-only files are read (downloaded) only after the user agrees.
  const [previewDownloadAllowed, setPreviewDownloadAllowed] = useState<ReadonlySet<string>>(new Set());
  const [onlineOnlyConfirm, setOnlineOnlyConfirm] = useState<{ count: number; bytes: number; files: FolderImportCandidate[] } | null>(null);
  const [onlineOnlyAutoDownload] = useOnlineOnlyAutoDownload();
  const selectionSession = useRef<{
    opened: boolean;
    candidates: FolderImportCandidate[] | null;
  }>({ opened: false, candidates: null });
  const failedPathSet = useMemo(
    () => importInspectionFailurePathSet(failures),
    [failures],
  );
  const failureByPath = useMemo(
    () => new Map(failures.map((failure) => [failure.path.toLocaleLowerCase(), failure])),
    [failures],
  );
  const isFailed = useCallback(
    (candidate: FolderImportCandidate) => failedPathSet.has((candidate.path ?? "").toLocaleLowerCase()),
    [failedPathSet],
  );
  const tree = useMemo(() => buildImportFolderTree(rootName, candidates), [rootName, candidates]);
  const allDescendantKeysByNode = useMemo(() => {
    const result = new Map<string, string[]>();
    const visit = (node: FolderImportNode): string[] => {
      const keys = [
        ...node.files.map(folderCandidateKey),
        ...node.children.flatMap(visit),
      ];
      result.set(node.key, keys);
      return keys;
    };
    visit(tree);
    return result;
  }, [tree]);
  const descendantKeysByNode = useMemo(() => {
    const result = new Map<string, string[]>();
    const visit = (node: FolderImportNode): string[] => {
      const keys = [
        ...node.files.filter((candidate) => !isFailed(candidate)).map(folderCandidateKey),
        ...node.children.flatMap(visit),
      ];
      result.set(node.key, keys);
      return keys;
    };
    visit(tree);
    return result;
  }, [isFailed, tree]);
  const selectedCountsByNode = useMemo(() => {
    const result = new Map<string, number>();
    const visit = (node: FolderImportNode): number => {
      const selectedFiles = node.files.reduce(
        (count, candidate) => count + (!isFailed(candidate) && selected.has(folderCandidateKey(candidate)) ? 1 : 0),
        0,
      );
      const selectedChildren = node.children.reduce((count, child) => count + visit(child), 0);
      const count = selectedFiles + selectedChildren;
      result.set(node.key, count);
      return count;
    };
    visit(tree);
    return result;
  }, [isFailed, selected, tree]);
  const focusedCandidate =
    candidates.find((candidate) => folderCandidateKey(candidate) === focusedKey) ?? null;
  const focusedReadMode = focusedCandidate?.path
    ? mprReadModeForPath(focusedCandidate.path)
    : "safe";
  // Review round 2 (L3): a file the listing thought local but the server
  // refused as online only asks first like any other online-only file.
  const [refusedOnlineOnly, setRefusedOnlineOnly] = useState<ReadonlySet<string>>(new Set());
  const focusedOnlineOnly = Boolean(focusedCandidate?.path
    && (focusedCandidate.online_only || refusedOnlineOnly.has(focusedCandidate.path))
    && !onlineOnlyAutoDownload && !previewDownloadAllowed.has(focusedCandidate.path));
  const confirmSelection = (files: FolderImportCandidate[]) => {
    const download = folderSelectionDownload(files);
    if (download.count > 0 && !onlineOnlyAutoDownload) setOnlineOnlyConfirm({ ...download, files });
    else onConfirm(files);
  };
  const previewQuery = useQuery({
    queryKey: [
      "folder-import-preview", focusedCandidate?.path, focusedReadMode,
      onlineOnlyAutoDownload || previewDownloadAllowed.has(focusedCandidate?.path ?? ""),
    ],
    queryFn: async ({ signal }) => {
      const path = focusedCandidate?.path ?? "";
      const result = await post<ImportInspectResult>("/api/imports/inspect-paths", {
        paths: [path],
        read_mode: focusedReadMode,
        // Spec 131 E / review round 2 (L3): the download permission only after
        // the user chose Download and preview, or with Download without asking.
        // Review round 7 (L1): named, so only this file may download.
        allow_online_only_paths: onlineOnlyAutoDownload || previewDownloadAllowed.has(path) ? [path] : [],
      }, { signal });
      if (result.files[0]) return result.files[0];
      const refusal = previewRefusal(result.failures[0]);
      if (refusal) throw refusal;
      throw new Error(result.failures[0]?.error ?? "This file could not be inspected for preview.");
    },
    enabled: opened && Boolean(focusedCandidate?.path) && !focusedOnlineOnly,
    staleTime: Infinity,
    placeholderData: (previous) => previous,
  });
  useEffect(() => {
    const path = focusedCandidate?.path;
    if (!path || !(previewQuery.error instanceof OnlineOnlyRefusedError)) return;
    setRefusedOnlineOnly((current) => (current.has(path) ? current : new Set([...current, path])));
  }, [focusedCandidate?.path, previewQuery.error]);

  useEffect(() => {
    const newSelectionSession = opened && (
      !selectionSession.current.opened
      || selectionSession.current.candidates !== candidates
    );
    selectionSession.current = {
      opened,
      candidates: opened ? candidates : null,
    };
    if (!newSelectionSession) return;
    const initialSelection = initialSelectedPaths === null
      ? candidates.filter((candidate) => !isFailed(candidate))
      : candidates.filter((candidate) =>
        !isFailed(candidate) && initialSelectedPaths.includes(candidate.path ?? ""),
      );
    setSelected(new Set(initialSelection.map(folderCandidateKey)));
    setSearch("");
    setLastSelected(null);
    const firstPreviewable = candidates.find((candidate) => !isFailed(candidate));
    setFocusedKey(firstPreviewable ? folderCandidateKey(firstPreviewable) : null);
    setRootsExpanded(false);
    setSkippedExpanded(false);
    setTreeScrollTop(0);
  }, [candidates, initialSelectedPaths, isFailed, opened]);

  useEffect(() => {
    if (failures.length === 0) return;
    setSelected((current) => {
      const next = new Set(importSelectableInspectionPaths([...current], failures));
      return next.size === current.size ? current : next;
    });
  }, [failures]);

  useEffect(() => {
    setTreeScrollTop(0);
  }, [search]);

  const visibleCandidates = useMemo(() => {
    const query = search.trim().toLocaleLowerCase();
    const ordered = flattenImportFolderTree(tree);
    if (!query) return ordered;
    const collect = (node: FolderImportNode, parentMatched: boolean): FolderImportCandidate[] => {
      const folderMatched = parentMatched || node.name.toLocaleLowerCase().includes(query);
      const files = folderMatched
        ? node.files
        : node.files.filter((candidate) =>
          importInspectionCandidateMatchesSearch(candidate.filename, candidate.relative_path, query),
        );
      return [
        ...node.children.flatMap((child) => collect(child, folderMatched)),
        ...files,
      ];
    };
    return collect(tree, false);
  }, [tree, search]);
  const visibleAllKeys = useMemo(
    () => visibleCandidates.map(folderCandidateKey),
    [visibleCandidates],
  );
  const visibleSelectableKeys = useMemo(
    () => visibleCandidates.filter((candidate) => !isFailed(candidate)).map(folderCandidateKey),
    [isFailed, visibleCandidates],
  );

  const toggleFile = (candidate: FolderImportCandidate, shiftKey: boolean, ctrlKey: boolean) => {
    const key = folderCandidateKey(candidate);
    setSelected((current) => {
      const next = new Set(current);
      if (shiftKey && lastSelected) {
        const from = visibleSelectableKeys.indexOf(lastSelected);
        const to = visibleSelectableKeys.indexOf(key);
        if (from >= 0 && to >= 0) {
          const [start, end] = from < to ? [from, to] : [to, from];
          const shouldSelect = !next.has(key);
          visibleSelectableKeys.slice(start, end + 1).forEach((item) =>
            shouldSelect ? next.add(item) : next.delete(item)
          );
          return next;
        }
      }
      if (!ctrlKey && !shiftKey) {
        if (next.has(key)) next.delete(key);
        else next.add(key);
        return next;
      }
      if (next.has(key)) next.delete(key);
      else next.add(key);
      return next;
    });
    setLastSelected(key);
  };

  const toggleFolder = (node: FolderImportNode) => {
    const keys = descendantKeysByNode.get(node.key) ?? [];
    setSelected((current) => {
      const next = new Set(current);
      const select = keys.some((key) => !next.has(key));
      keys.forEach((key) => (select ? next.add(key) : next.delete(key)));
      return next;
    });
  };

  const visibleRows = useMemo<FolderImportTreeRow[]>(() => {
    const query = search.trim();
    const visibleKeySet = query ? new Set(visibleAllKeys) : null;
    const rows: FolderImportTreeRow[] = [];
    const append = (node: FolderImportNode, depth: number) => {
      const filteredFiles = visibleKeySet
        ? node.files.filter((file) => visibleKeySet.has(folderCandidateKey(file)))
        : node.files;
      const filteredChildren = visibleKeySet
        ? node.children.filter((child) =>
            (allDescendantKeysByNode.get(child.key) ?? []).some((key) => visibleKeySet.has(key)),
          )
        : node.children;
      if (visibleKeySet && filteredFiles.length === 0 && filteredChildren.length === 0) return;
      rows.push({ kind: "folder", node, depth });
      filteredChildren.forEach((child) => append(child, depth + 1));
      filteredFiles.forEach((candidate) => rows.push({ kind: "file", candidate, depth: depth + 1 }));
    };
    append(tree, 0);
    return rows;
  }, [allDescendantKeysByNode, descendantKeysByNode, search, tree, visibleAllKeys]);
  const firstRenderedRow = Math.max(
    0,
    Math.floor(treeScrollTop / FOLDER_IMPORT_ROW_HEIGHT) - FOLDER_IMPORT_ROW_OVERSCAN,
  );
  const lastRenderedRow = Math.min(
    visibleRows.length,
    firstRenderedRow + Math.ceil(500 / FOLDER_IMPORT_ROW_HEIGHT) + FOLDER_IMPORT_ROW_OVERSCAN * 2,
  );
  const renderedRows = visibleRows.slice(firstRenderedRow, lastRenderedRow);
  const leadingSpacerHeight = firstRenderedRow * FOLDER_IMPORT_ROW_HEIGHT;
  const trailingSpacerHeight = (visibleRows.length - lastRenderedRow) * FOLDER_IMPORT_ROW_HEIGHT;

  const selectedCandidates = candidates.filter(
    (candidate) => !isFailed(candidate) && selected.has(folderCandidateKey(candidate)),
  );
  const selectionSummary = useMemo(
    () => summarizeImportSelection(candidates.filter((candidate) => !isFailed(candidate)), selected),
    [candidates, isFailed, selected],
  );
  const timingEstimate = useMemo(
    () => estimateImportTiming(
      selectionSummary.fileCount,
      selectionSummary.totalBytes,
      readImportTimingHistory(),
    ),
    [selectionSummary.fileCount, selectionSummary.totalBytes],
  );
  const visibleRootSummaries = rootsExpanded ? selectionSummary.roots : [];
  const skippedSummaryText = useMemo(
    () => formatSkippedFolderSourcesSummary(skipped),
    [skipped],
  );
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
      closeDisabled={loading && !onCancelLoading}
      escapeDisabled={onlineOnlyConfirm !== null}
      title="Choose files to import"
      step={2}
      titleInfo="Selected folders are expanded for import selection. Use checkboxes to choose files and Preview to inspect them."
      notice={failures.length > 0 ? (
        <Alert color="orange" icon={<IconAlertTriangle size={17} />} title="Some files were excluded">
          <Text size="sm">
            {failures.length} file{failures.length === 1 ? " was" : "s were"} not readable and {failures.length === 1 ? "has" : "have"} been deselected. You can continue with the remaining {selectedCandidates.length} file{selectedCandidates.length === 1 ? "" : "s"}.
          </Text>
        </Alert>
      ) : null}
      progress={progress ? <Paper withBorder p="xs">{progress}</Paper> : null}
      fill
      actions={
        <>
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
          <ImportModalPrimaryActions>
            <Button
              variant="default"
              leftSection={<IconArrowLeft size={15} />}
              disabled={loading}
              onClick={() => onBack(selectedCandidates)}
            >
              Back
            </Button>
            <Button
              loading={loading}
              disabled={selectedCandidates.length === 0}
              onClick={() => confirmSelection(selectedCandidates)}
            >
              Continue with {selectedCandidates.length} file
              {selectedCandidates.length === 1 ? "" : "s"}
            </Button>
          </ImportModalPrimaryActions>
        </>
      }
    >
      <Stack gap="sm" style={{ height: "100%", minHeight: 0 }}>
        {skippedSummaryText && skipped && (
          <Paper withBorder p="xs" style={{ flex: "none" }}>
            <Group justify="space-between" align="center" gap="xs" wrap="nowrap">
              <Group gap="xs" wrap="nowrap" style={{ flex: 1, minWidth: 0 }}>
                <IconInfoCircle size={15} color="var(--mantine-color-dimmed)" style={{ flex: "none" }} />
                <Text size="xs" fw={600} truncate>
                  {skippedSummaryText}
                </Text>
              </Group>
              <Button
                size="compact-xs"
                variant="subtle"
                style={{ flex: "none" }}
                rightSection={skippedExpanded ? <IconChevronDown size={13} /> : <IconChevronRight size={13} />}
                onClick={() => setSkippedExpanded((current) => !current)}
                aria-expanded={skippedExpanded}
              >
                {skippedExpanded ? "Hide details" : "Show details"}
              </Button>
            </Group>
            <Collapse in={skippedExpanded}>
              <Box mt="xs" style={{ maxHeight: 140, overflowY: "auto" }}>
                <Stack gap={4}>
                  {skipped.items.map((item) => (
                    <Group
                      key={`${item.reason}:${item.path}`}
                      justify="space-between"
                      gap="xs"
                      wrap="nowrap"
                      style={{ minWidth: 0 }}
                    >
                      <Group gap="xs" wrap="nowrap" style={{ flex: 1, minWidth: 0 }}>
                        <Tooltip label={item.path} withArrow>
                          <Text size="xs" fw={500} truncate style={{ flex: "0 1 auto", maxWidth: "40%", minWidth: 0 }}>
                            {item.relative_path || item.filename}
                          </Text>
                        </Tooltip>
                        {item.detail && (
                          <Tooltip label={item.detail} multiline w={320} withArrow>
                            <Text size="xs" c="dimmed" truncate style={{ flex: 1, minWidth: 0 }}>
                              {item.detail}
                            </Text>
                          </Tooltip>
                        )}
                      </Group>
                      <Badge
                        size="xs"
                        variant="light"
                        color={item.reason === "registered" ? "gray" : "orange"}
                        style={{ flex: "none" }}
                      >
                        {item.reason === "registered" ? "Already imported" : "Unsupported"}
                      </Badge>
                    </Group>
                  ))}
                </Stack>
              </Box>
            </Collapse>
          </Paper>
        )}
        <Group justify="space-between">
          <TextInput
            placeholder="Search paths"
            value={search}
            onChange={(event) => setSearch(event.currentTarget.value)}
            style={{ flex: 1 }}
          />
          <Button
            variant="default"
            onClick={() =>
              setSelected((current) => new Set([
                ...current,
                ...visibleCandidates.filter((candidate) => !isFailed(candidate)).map(folderCandidateKey),
              ]))
            }
          >
            Select all
          </Button>
          <Button
            variant="default"
            onClick={() =>
              setSelected((current) => {
                const next = new Set(current);
                visibleCandidates
                  .filter((candidate) => !isFailed(candidate))
                  .forEach((candidate) => next.delete(folderCandidateKey(candidate)));
                return next;
              })
            }
          >
            Clear
          </Button>
        </Group>
        {selectionSummary.fileCount > 0 && (
          <Stack gap={4} style={{ flex: "none" }}>
            <Group justify="space-between" align="center" wrap="nowrap">
              {selectionSummary.isLarge ? (
                <Alert color="orange" p="xs" style={{ flex: 1, minWidth: 0 }}>
                  <Group gap="xs" wrap="nowrap">
                    <IconAlertTriangle size={16} />
                    <Text size="sm" fw={700} style={{ flex: "none" }}>Large import · {selectionSummary.fileCount} files</Text>
                    <Text size="xs" c="dimmed" truncate>
                      {formatImportBytes(selectionSummary.totalBytes)} · {selectionSummary.roots.length} locations · {timingEstimate
                        ? `estimated ${timingEstimate.minimumLabel}–${timingEstimate.maximumLabel}`
                        : "estimate available after two local imports"}
                    </Text>
                  </Group>
                </Alert>
              ) : (
                <Group gap="xs" wrap="nowrap" style={{ minWidth: 0 }}>
                  <Text size="sm" fw={600}>{selectionSummary.fileCount} files · {formatImportBytes(selectionSummary.totalBytes)}</Text>
                  <Text size="xs" c="dimmed" truncate>
                    {selectionSummary.roots.length} locations · {timingEstimate
                      ? `estimated ${timingEstimate.minimumLabel}–${timingEstimate.maximumLabel}`
                      : "estimate appears after two local imports"}
                  </Text>
                </Group>
              )}
              <Button
                size="compact-sm"
                variant="default"
                rightSection={rootsExpanded ? <IconChevronDown size={14} /> : <IconChevronRight size={14} />}
                onClick={() => setRootsExpanded((current) => !current)}
                aria-expanded={rootsExpanded}
              >
                Locations
              </Button>
            </Group>
            <Collapse in={rootsExpanded}>
              <Paper withBorder p="xs" style={{ maxHeight: 104, overflowY: "auto" }}>
                <Box style={{ display: "grid", gridTemplateColumns: "repeat(auto-fit, minmax(min(100%, 320px), 1fr))", gap: "2px 12px" }}>
                  {visibleRootSummaries.map((root) => (
                    <Group key={root.key} justify="space-between" gap="xs" wrap="nowrap" style={{ minWidth: 0 }}>
                      <Tooltip label={root.path ?? root.label} disabled={!root.path}>
                        <Text size="xs" truncate style={{ flex: 1, minWidth: 0 }}>{root.label}</Text>
                      </Tooltip>
                      <Text size="xs" c="dimmed" style={{ whiteSpace: "nowrap" }}>
                        {root.fileCount} file{root.fileCount === 1 ? "" : "s"} · {formatImportBytes(root.totalBytes)}
                      </Text>
                    </Group>
                  ))}
                </Box>
              </Paper>
            </Collapse>
          </Stack>
        )}
        <Group align="stretch" gap="sm" wrap="nowrap" style={{ flex: 1, minHeight: 0 }}>
          <Paper withBorder p="xs" style={{ flex: 1, minWidth: 0, minHeight: 0, display: "flex", flexDirection: "column" }}>
            <ScrollArea style={{ flex: 1, minHeight: 0 }} type="auto" onScrollPositionChange={({ y }) => setTreeScrollTop(y)}>
              <Stack gap={0}>
                <Box h={leadingSpacerHeight} aria-hidden="true" />
                {renderedRows.map((row) => {
                  if (row.kind === "folder") {
                    const nodeKeys = descendantKeysByNode.get(row.node.key) ?? [];
                    const selectedCount = selectedCountsByNode.get(row.node.key) ?? 0;
                    return (
                      <Group
                        key={`folder-${row.node.key || "root"}`}
                        gap="xs"
                        wrap="nowrap"
                        py={4}
                        px="xs"
                        ml={row.depth * 18}
                        style={{ cursor: "pointer", height: FOLDER_IMPORT_ROW_HEIGHT, boxSizing: "border-box" }}
                        onClick={() => toggleFolder(row.node)}
                      >
                        <Checkbox
                          aria-label={`Folder ${row.node.name}`}
                          checked={nodeKeys.length > 0 && selectedCount === nodeKeys.length}
                          indeterminate={selectedCount > 0 && selectedCount < nodeKeys.length}
                          readOnly
                          styles={{ input: { cursor: "pointer" } }}
                        />
                        <IconFolder size={17} color="var(--mantine-primary-color-6)" />
                        <Text size="sm" fw={600} truncate>
                          {row.node.name}
                        </Text>
                        <Badge size="xs" variant="light" color="gray">
                          {selectedCount}/{nodeKeys.length}
                        </Badge>
                      </Group>
                    );
                  }
                  const candidate = row.candidate;
                  const key = folderCandidateKey(candidate);
                  const failed = isFailed(candidate);
                  const failure = failureByPath.get((candidate.path ?? "").toLocaleLowerCase());
                  return (
                    <Group
                      key={key}
                      gap="xs"
                      wrap="nowrap"
                      py={4}
                      px="xs"
                      ml={row.depth * 18}
                      bg={failed ? "light-dark(var(--mantine-color-orange-0), var(--mantine-color-dark-6))" : selected.has(key) ? "light-dark(var(--mantine-primary-color-0), var(--mantine-primary-color-9))" : undefined}
                      style={{
                        cursor: failed ? "not-allowed" : "pointer",
                        borderRadius: 4,
                        height: FOLDER_IMPORT_ROW_HEIGHT,
                        boxSizing: "border-box",
                        outline:
                          focusedKey === key ? "1px solid var(--mantine-primary-color-4)" : undefined,
                      }}
                      onClick={(event) => {
                        if (!failed) toggleFile(candidate, event.shiftKey, event.ctrlKey || event.metaKey);
                      }}
                    >
                      <Checkbox
                        aria-label={candidate.filename}
                        checked={selected.has(key)}
                        disabled={failed}
                        readOnly
                        styles={{ input: { cursor: "pointer" } }}
                        onClick={(event) => {
                          event.stopPropagation();
                          if (!failed) toggleFile(candidate, event.shiftKey, event.ctrlKey || event.metaKey);
                        }}
                      />
                      {candidate.online_only
                        ? <OnlineOnlyFileIcon size={16} color={selected.has(key) ? "currentColor" : undefined} />
                        : <IconFile size={16} color="var(--mantine-color-dimmed)" />}
                      <Text
                        size="sm"
                        truncate
                        style={{
                          flex: 1,
                          color: selected.has(key) ? "var(--mantine-color-text)" : undefined,
                        }}
                      >
                        {candidate.filename}
                      </Text>
                      {failed && (
                        <Tooltip label={failure?.error ?? "This file could not be inspected."} multiline w={320} withArrow>
                          <Badge color="red" variant="light" size="sm">Excluded</Badge>
                        </Tooltip>
                      )}
                      <Text size="xs" c="dimmed">
                        {formatBytes(candidate.size)}
                      </Text>
                      <Button
                        variant={focusedKey === key ? "light" : "default"}
                        size="compact-sm"
                        w={118}
                        leftSection={<IconEye size={15} />}
                        onClick={(event) => {
                          event.stopPropagation();
                          setFocusedKey(key);
                        }}
                        disabled={failed}
                      >
                        {focusedKey === key ? "Previewing" : "Preview"}
                      </Button>
                    </Group>
                  );
                })}
                <Box h={trailingSpacerHeight} aria-hidden="true" />
              </Stack>
            </ScrollArea>
          </Paper>
          <Paper withBorder p="sm" w={400} style={{ flex: "none", minHeight: 0, display: "flex", flexDirection: "column" }}>
            {!focusedCandidate ? (
              <Center h={476}>
                <Text size="sm" c="dimmed">
                  Select a file to preview it.
                </Text>
              </Center>
            ) : (
              <Stack gap="xs" style={{ minHeight: 0, overflowY: "auto" }}>
                <div>
                  <Text fw={700} size="sm" truncate>
                    {focusedCandidate.filename}
                  </Text>
                  <Tooltip label={focusedCandidate.path ?? focusedCandidate.relative_path}>
                    <Text size="xs" c="dimmed" truncate>
                      {focusedCandidate.path ?? focusedCandidate.relative_path}
                    </Text>
                  </Tooltip>
                  <Text size="xs" c="dimmed">
                    {formatBytes(focusedCandidate.size)}
                  </Text>
                </div>
                {focusedOnlineOnly ? (
                  <Alert color="gray" variant="light" icon={<IconCloud size={16} color={ONLINE_ONLY_ICON_COLOR} />} title={ONLINE_ONLY_LABEL}
                    styles={{ title: { color: "var(--mantine-color-bright)" } }}>
                    <Stack gap="xs" align="flex-start">
                      <Text size="sm">This file is stored online only. A preview downloads it to this computer.</Text>
                      <Button size="compact-sm" variant="default" onClick={() => setPreviewDownloadAllowed((current) => new Set([...current, focusedCandidate.path ?? ""]))}>
                        Download and preview
                      </Button>
                    </Stack>
                  </Alert>
                ) : previewQuery.isPending && !previewQuery.data ? (
                  <Center h={390}>
                    <Stack align="center" gap="xs">
                      <Loader size="sm" />
                      <Text size="xs" c="dimmed">
                        Generating preview
                      </Text>
                    </Stack>
                  </Center>
                ) : previewQuery.isError && !previewQuery.data ? (
                  <Alert color="orange">
                    {previewQuery.error instanceof Error
                      ? previewQuery.error.message
                      : "Preview could not be generated."}
                  </Alert>
                ) : previewQuery.data ? (
                  <ImportSourcePreview source={previewQuery.data} />
                ) : (
                  <Alert color="gray">Select a compatible file to preview its voltage curve and cycle capacities.</Alert>
                )}
              </Stack>
            )}
          </Paper>
        </Group>
      </Stack>
      <OnlineOnlyDownloadModal
        download={onlineOnlyConfirm}
        onCancel={() => setOnlineOnlyConfirm(null)}
        onConfirm={() => {
          const files = onlineOnlyConfirm?.files;
          setOnlineOnlyConfirm(null);
          if (files) onConfirm(files);
        }}
      />
    </ImportModalShell>
  );
}

function NoImportableSourcesModal({
  opened,
  registeredCount,
  rejectedCount,
  onBack,
}: {
  opened: boolean;
  registeredCount: number | null;
  rejectedCount: number | null;
  onBack: () => void;
}) {
  return (
    <Modal opened={opened} onClose={() => undefined} title="No importable files found" centered size="md" withCloseButton={false} closeOnClickOutside={false} closeOnEscape={false}>
      <Stack gap="md">
        <Alert color="orange" icon={<IconAlertTriangle size={18} />}>
          <Text size="sm">
            None of the selected folders contains a new supported file that can be added to this import. Files already selected, already registered, unsupported, or unreadable are excluded.
            {registeredCount !== null ? ` ${registeredCount} file${registeredCount === 1 ? " is" : "s are"} already registered.` : " The folders may contain files that are already registered."}
            {rejectedCount !== null && rejectedCount > 0 ? ` ${rejectedCount} file${rejectedCount === 1 ? " was" : "s were"} unsupported or could not be read.` : " Unsupported files are also excluded."}
          </Text>
        </Alert>
        <Text size="sm" c="dimmed">Go back to file selection and choose different files or folders.</Text>
        <Group justify="flex-end">
          <Button color="orange" onClick={onBack}>Back to file selection</Button>
        </Group>
      </Stack>
    </Modal>
  );
}

function formatBytes(n: number) {
  if (!n) return "0 B";
  const units = ["B", "KB", "MB", "GB"];
  const i = Math.min(Math.floor(Math.log(n) / Math.log(1024)), 3);
  return `${(n / 1024 ** i).toFixed(i ? 1 : 0)} ${units[i]}`;
}

function suggestedCellName(file: ImportPreview) {
  return defaultImportCellName(file);
}

function importDraft(file: ImportPreview): ImportDraft {
  return {
    ...file,
    cell_name: suggestedCellName(file),
    description: file.remarks || "",
    metadata: file.metadata,
    preview_state: { status: "idle" },
    preview_loading: false,
    active_mass_mg_override: null,
    nominal_capacity_mah_override: null,
    electrode_area_cm2_override: null,
    active_material_selection: "custom",
    active_material_preset_id: null,
    active_material_name: null,
    active_material_specific_capacity_mah_g: null,
    electrode_area_selection: "custom",
    electrode_area_preset_id: null,
    electrode_area_preset_name: null,
  };
}

function continuedCellDraftFrom(draft: ImportDraft | undefined): ContinuedCellDraft {
  return {
    cell_name: draft?.cell_name ?? "",
    description: draft?.description ?? "",
    metadata: draft?.metadata ?? {},
    active_mass_mg_override: draft?.active_mass_mg_override ?? null,
    nominal_capacity_mah_override: draft?.nominal_capacity_mah_override ?? null,
    electrode_area_cm2_override: draft?.electrode_area_cm2_override ?? null,
    active_material_selection: draft?.active_material_selection ?? "custom",
    active_material_preset_id: draft?.active_material_preset_id ?? null,
    active_material_name: draft?.active_material_name ?? null,
    active_material_specific_capacity_mah_g: draft?.active_material_specific_capacity_mah_g ?? null,
    electrode_area_selection: draft?.electrode_area_selection ?? "custom",
    electrode_area_preset_id: draft?.electrode_area_preset_id ?? null,
    electrode_area_preset_name: draft?.electrode_area_preset_name ?? null,
    source_metadata: draft ?? null,
  };
}

function appendUniqueDrafts(current: ImportDraft[], files: ImportPreview[]): ImportDraft[] {
  // The same path selected twice is one file. A copy with the same contents at
  // another path stays visible as "Duplicate of …" (Spec 129 E) and is skipped
  // by includedReviewDrafts.
  const paths = new Set(
    current
      .map((draft) => draft.source_path?.trim().toLowerCase())
      .filter((path): path is string => Boolean(path))
  );
  const added: ImportDraft[] = [];
  for (const file of files) {
    const path = file.source_path?.trim().toLowerCase() ?? null;
    if (path && paths.has(path)) continue;
    added.push(importDraft(file));
    if (path) paths.add(path);
  }
  return added;
}

/**
 * Undo of a bulk removal (Spec 129 E): puts the drafts back where they were,
 * keeps the active card on the same file, and asks again for a preview that
 * was still loading when the draft was removed.
 */
function restoreStagedDrafts(
  current: ImportDraft[],
  removed: { draft: ImportDraft; index: number }[],
  active: number,
): { drafts: ImportDraft[]; activeIndex: number } {
  const activeName = current[active]?.staged_name;
  const drafts = restoreRemovedDrafts(current, removed.map(({ draft, index }) => ({
    index,
    draft: draft.preview_state.status === "loading" ? { ...draft, preview_state: { status: "idle" } } : draft,
  })));
  const kept = activeName ? drafts.findIndex((draft) => draft.staged_name === activeName) : -1;
  return { drafts, activeIndex: kept >= 0 ? kept : Math.min(active, Math.max(0, drafts.length - 1)) };
}

const RAW_PAGE_SIZE = 100;
// The header X is disabled while registering; it points to the footer Close.
const IMPORT_REGISTERING_X_REASON = "Use Close below. Registration keeps running in the background.";
const IMPORT_REGISTERING_CLOSE_REASON =
  "Registration keeps running in the background after the dialog closes. The new Cells appear in the Cell Database when it finishes.";

function combinedMetadata(draft: ImportDraft) {
  return {
    ...draft.raw_metadata,
    ...draft.metadata,
  };
}

function findFolderName(nodes: Tree["folders"], id: number | null): string | null {
  if (id === null) return null;
  for (const node of nodes) {
    if (node.id === id) return node.name;
    const child = findFolderName(node.children, id);
    if (child) return child;
  }
  return null;
}

function folderOptions(nodes: Tree["folders"], depth = 0): { value: string; label: string }[] {
  return nodes.flatMap((node) => [
    { value: String(node.id), label: `${"  ".repeat(depth)}${node.name}` },
    ...folderOptions(node.children, depth + 1),
  ]);
}

function ImportModal({
  drafts,
  active,
  opened,
  onActive,
  onChange,
  onClose,
  onAddMoreSources,
  onRemoveSource,
  onRemoveSources,
  onRestoreSources,
  onPreviewRequested,
  addingMore,
  onSaved,
  targetFolderId,
  blockingInspectionSeconds,
  onBack,
}: {
  drafts: ImportDraft[];
  active: number;
  opened: boolean;
  onActive: (index: number) => void;
  onChange: (index: number, draft: ImportDraft) => void;
  onClose: () => void;
  onAddMoreSources: () => void;
  onRemoveSource: (stagedName: string) => void;
  onRemoveSources: (stagedNames: string[]) => void;
  onRestoreSources: (removed: { draft: ImportDraft; index: number }[]) => void;
  onPreviewRequested: (draft: ImportPreviewDraftState, retry?: boolean) => void;
  addingMore: boolean;
  onSaved: () => void | Promise<void>;
  targetFolderId: number | null;
  blockingInspectionSeconds: number;
  onBack: () => void;
}) {
  const qc = useQueryClient();
  const draft = drafts[active];
  const [rawOpen, setRawOpen] = useState(false);
  const [rawData, setRawData] = useState<ImportRawDataResult | null>(null);
  const [rawLoading, setRawLoading] = useState(false);
  const [rawError, setRawError] = useState<string | null>(null);
  const rawRequestVersion = useRef(0);
  const rawController = useRef<AbortController | null>(null);
  const [metadataOpen, setMetadataOpen] = useState(false);
  const [destinationFolders, setDestinationFolders] = useState<string[]>(
    targetFolderId === null ? [] : [String(targetFolderId)]
  );
  const [selectedStagedNames, setSelectedStagedNames] = useState<Set<string>>(new Set());
  const [replicateGroups, setReplicateGroups] = useState<ImportReplicateDraft[]>([]);
  const [newGroupName, setNewGroupName] = useState("");
  const [modeOverride, setModeOverride] = useState<boolean | null>(null);
  // A continued Cell never includes an extra in-batch copy (Spec 129 E keeps
  // copies visible as "Duplicate of …"; before, staging dropped them), so the
  // continuation suggestion, tracking and payload use the batch without them.
  const continuedDrafts = useMemo(() => {
    const copies = batchDuplicateOf(drafts);
    return copies.size ? drafts.filter((draft) => !copies.has(draft.staged_name)) : drafts;
  }, [drafts]);
  const suggestedChannel = useMemo(() => continuedImportChannel(continuedDrafts), [continuedDrafts]);
  const continuedMode = modeOverride ?? Boolean(suggestedChannel);
  const [folderWatch, setFolderWatch] = useState<ImportFolderWatchDraft | null>(null);
  const [folderTrackingSettingsOpen, setFolderTrackingSettingsOpen] = useState(false);
  const [registerToken, setRegisterToken] = useState<string | null>(null);
  const navigate = useNavigate();
  const [analysisIntent, setAnalysisIntent] = useState<{ token: string; count: number; title: string } | null>(null);
  const [analysisPrompt, setAnalysisPrompt] = useState<"large" | "rename" | null>(null);
  const [analysisTitle, setAnalysisTitle] = useState("");
  const [analysisFailure, setAnalysisFailure] = useState("");
  const claimedToken = useRef<string | null>(null);
  const [registrationAccepted, setRegistrationAccepted] = useState(false);
  const [handoffPending, setHandoffPending] = useState(false);
  const [closingBranch, setClosingBranch] = useState<"done" | "continue" | null>(null);
  const handoffStarted = useRef(false);
  const [loadedFilesScrollTop, setLoadedFilesScrollTop] = useState(0);
  const loadedFilesViewportRef = useRef<HTMLDivElement | null>(null);
  const registerStartedAt = useRef<number | null>(null);
  const continuedSubmissionLocked = useRef(false);
  const [continuedCellDraft, setContinuedCellDraft] = useState<ContinuedCellDraft>(() => continuedCellDraftFrom(drafts[0]));
  const [continuedSubmissionState, setContinuedSubmissionState] = useState<ContinuedImportSubmissionState>({
    canSubmit: false,
    order: [],
    metadataOnlySourceKeys: [],
    inspectionStatus: "not_started",
    findingAction: null,
    trackingEnabled: false,
  });
  const treeQuery = useQuery({ queryKey: ["tree"], queryFn: () => get<Tree>("/api/tree") });
  const areaPresetsQuery = useQuery({
    queryKey: ["electrode-area-presets"],
    queryFn: () =>
      get<ElectrodeAreaPresetSettings>("/api/settings/electrode-area-presets"),
  });
  const materialPresetsQuery = useQuery({
    queryKey: ["active-material-presets"],
    queryFn: () =>
      get<ActiveMaterialPresetSettings>("/api/settings/active-material-presets"),
  });

  const folderSelectData = useMemo(() => folderOptions(treeQuery.data?.folders ?? []), [treeQuery.data]);
  const areaPresetData = useMemo(
    () =>
      (areaPresetsQuery.data?.presets ?? []).map((preset) => ({
        value: preset.id,
        label: `${preset.name} (${preset.area_cm2} cm²)`,
      })),
    [areaPresetsQuery.data]
  );
  const materialPresetData = useMemo(
    () => [
      { value: "custom", label: "Custom nominal capacity" },
      ...(materialPresetsQuery.data?.presets ?? []).map((preset) => ({
        value: preset.id,
        label: `${preset.name} (${preset.specific_capacity_mah_g} mAh/g)`,
      })),
    ],
    [materialPresetsQuery.data]
  );
  const trackingEligibility = useMemo(() => folderTrackingEligibility(continuedDrafts), [continuedDrafts]);

  // The suggested replicate group name follows the first file while the user
  // has not typed one, so removing that file does not leave its name behind.
  const groupNameEdited = useRef(false);
  useEffect(() => {
    if (!opened || groupNameEdited.current) return;
    // Named after the first file that will be imported, never a skipped one.
    const included = includedReviewDrafts(drafts);
    setNewGroupName(included.length > 1 ? `${included[0]?.cell_name ?? "Imported"} replicates` : "");
  }, [drafts, opened]);
  useEffect(() => {
    if (opened) {
      setDestinationFolders(targetFolderId === null ? [] : [String(targetFolderId)]);
      setSelectedStagedNames(new Set());
      setReplicateGroups([]);
      groupNameEdited.current = false;
      setAnalysisIntent(null);
      setAnalysisPrompt(null);
      setAnalysisFailure("");
      claimedToken.current = null;
      setModeOverride(null);
      setFolderWatch(null);
      setFolderTrackingSettingsOpen(false);
      setRegistrationAccepted(false);
      continuedSubmissionLocked.current = false;
      setHandoffPending(false);
      handoffStarted.current = false;
      setRegisterToken(null);
      setContinuedCellDraft(continuedCellDraftFrom(drafts[0]));
      setContinuedSubmissionState({
        canSubmit: false,
        order: [],
        metadataOnlySourceKeys: [],
        inspectionStatus: "not_started",
        findingAction: null,
        trackingEnabled: false,
      });
      setClosingBranch(null);
    } else {
      // The next opening suggests a name again (its name effect runs before this one).
      groupNameEdited.current = false;
      rawRequestVersion.current += 1;
      rawController.current?.abort();
      rawController.current = null;
      setRawOpen(false);
      setRawData(null);
      setRawLoading(false);
      setRawError(null);
      setRegistrationAccepted(false);
      continuedSubmissionLocked.current = false;
      handoffStarted.current = false;
      setRegisterToken(null);
      setClosingBranch(null);
      setFolderTrackingSettingsOpen(false);
    }
  }, [opened, targetFolderId]);

  useEffect(() => {
    if (!continuedMode || !trackingEligibility.eligible || !trackingEligibility.defaultWatch) {
      setFolderWatch(null);
      return;
    }
    setFolderWatch((current) => {
      if (
        current
        && current.folder_path === trackingEligibility.defaultWatch?.folder_path
        && JSON.stringify(current.extensions) === JSON.stringify(trackingEligibility.defaultWatch?.extensions)
      ) {
        return current;
      }
      return trackingEligibility.defaultWatch;
    });
  }, [continuedMode, trackingEligibility]);

  const loadRawData = (offset = 0, targetDraft = draft) => {
    if (!targetDraft) return;
    rawRequestVersion.current += 1;
    const requestVersion = rawRequestVersion.current;
    rawController.current?.abort();
    const controller = new AbortController();
    rawController.current = controller;
    setRawOpen(true);
    setRawLoading(true);
    setRawError(null);
    addDebugEvent("import:rawDataRequested", {
      staged_name: targetDraft.staged_name,
      filename: targetDraft.filename,
      offset,
      limit: RAW_PAGE_SIZE,
    });
    post<ImportRawDataResult>("/api/imports/raw-data", {
      staged_name: targetDraft.staged_name,
      source_path: targetDraft.source_path,
      read_mode: targetDraft.read_mode,
      offset,
      limit: RAW_PAGE_SIZE,
    }, { signal: controller.signal })
      .then((result) => {
        if (rawRequestVersion.current !== requestVersion) return;
        addDebugEvent("import:rawDataReady", {
          staged_name: targetDraft.staged_name,
          columns: result.columns.length,
          rows: result.rows.length,
          total_rows: result.total_rows,
          offset: result.offset,
        });
        setRawData(result);
      })
      .catch((error: Error) => {
        if (rawRequestVersion.current !== requestVersion) return;
        addDebugEvent("import:rawDataFailed", {
          staged_name: targetDraft.staged_name,
          error: error.message,
        });
        setRawError(error.message);
      })
      .finally(() => {
        if (rawRequestVersion.current === requestVersion) {
          rawController.current = null;
          setRawLoading(false);
        }
      });
  };

  const handleClose = () => {
    rawRequestVersion.current += 1;
    rawController.current?.abort();
    rawController.current = null;
    setRawOpen(false);
    setRawData(null);
    setRawError(null);
    onClose();
  };

  const activateDraft = (index: number) => {
    const target = drafts[index];
    onActive(index);
    if (
      !continuedMode
      && target
      && !isRegisteredExactDuplicate(target)
      && shouldRequestImportPreview(target, true)
    ) {
      onPreviewRequested(target);
    }
  };

  const submitImport = (title?: string) => {
    if (!(continuedMode ? continuedSubmissionState.canSubmit : canSave) ||
        continuedSubmissionLocked.current || save.isPending || registrationAccepted) return;
    // Guard synchronously because a second click can arrive before React has
    // rendered the mutation's pending state.
    continuedSubmissionLocked.current = true;
    const jobToken = newImportJobToken();
    setAnalysisIntent(title ? { token: jobToken, count: continuedMode ? 1 : includedDrafts.length, title } : null);
    setAnalysisPrompt(null);
    registerStartedAt.current = Date.now();
    setRegistrationAccepted(false);
    setRegisterToken(jobToken);
    if (!continuedMode) {
      save.mutate({ mode: "separate", jobToken });
      return;
    }
    save.mutate({
      mode: "continued",
      order: continuedSubmissionState.order,
      metadataOnlySourceKeys: continuedSubmissionState.metadataOnlySourceKeys,
      continuedCellDraft,
      folderWatch,
      jobToken,
    });
  };

  const removeSource = (stagedName: string) => {
    const next = removeStagedDraft(drafts, replicateGroups, active, stagedName);
    setReplicateGroups(next.groups);
    onRemoveSource(stagedName);
  };
  // Spec 131 F2: after a card's X, focus moves to the card that takes its place,
  // or to the list heading when none is left, instead of falling to the page.
  const loadedFilesHeadingRef = useRef<HTMLParagraphElement | null>(null);
  const requestFocusAfterRemoval = useFocusAfterRemoval(
    drafts,
    (item) => item.staged_name,
    (target: DraftRemovalFocus) => {
      const card = target.kind === "card"
        ? loadedFilesViewportRef.current?.querySelector<HTMLElement>(
          `[data-staged-name="${CSS.escape(target.stagedName)}"]`,
        )
        : null;
      (card ?? loadedFilesHeadingRef.current)?.focus();
    },
  );
  const removeCard = (stagedName: string) => {
    requestFocusAfterRemoval(
      stagedName,
      focusAfterDraftRemoval(drafts.map((item) => item.staged_name), stagedName),
    );
    removeSource(stagedName);
  };

  const selectedNames = useMemo(() => Array.from(selectedStagedNames), [selectedStagedNames]);
  const stagedNameToDraft = useMemo(
    () => new Map(drafts.map((item) => [item.staged_name, item])),
    [drafts]
  );
  const stagedNameToGroups = useMemo(() => {
    const map = new Map<string, ImportReplicateDraft[]>();
    replicateGroups.forEach((group) => {
      group.staged_names.forEach((stagedName) => {
        const rows = map.get(stagedName) ?? [];
        rows.push(group);
        map.set(stagedName, rows);
      });
    });
    return map;
  }, [replicateGroups]);

  const includedDrafts = useMemo(() => includedReviewDrafts(drafts), [drafts]);
  const batchDuplicates = useMemo(() => batchDuplicateOf(drafts), [drafts]);
  // Spec 129 J: Cell names already in the library, from the shared startup
  // list, so a conflict shows on its card before Import is pressed.
  const libraryCellNames = useQuery({
    queryKey: ["cells", ""],
    queryFn: () => get<{ id: number; name: string }[]>("/api/cells"),
    enabled: opened,
    staleTime: 10_000,
  });
  const currentCellNames = useMemo(() => existingCellNameIndex(libraryCellNames.data), [libraryCellNames.data]);
  // Once Import is accepted, the Cell list refreshes with the Cells this batch
  // just created; checking against it would report every file as a conflict.
  const acceptedCellNames = useRef(currentCellNames);
  if (!registrationAccepted) acceptedCellNames.current = currentCellNames;
  const existingCellNames = registrationAccepted ? acceptedCellNames.current : currentCellNames;
  const [serverConflicts, setServerConflicts] = useState<{ cell_name: string; cell_id: number | null }[]>([]);
  useEffect(() => {
    if (!opened) setServerConflicts([]);
  }, [opened]);
  // A continued import makes one Cell named in its own editor, so the
  // per-file Cell names cannot conflict there, and removing "conflicting"
  // files would drop sources the user is appending.
  const nameConflicts = useMemo(
    () => reviewNameConflicts(continuedMode ? [] : includedDrafts, existingCellNames, continuedMode ? [] : serverConflicts),
    [continuedMode, existingCellNames, includedDrafts, serverConflicts],
  );
  const hasCellNameConflicts = nameConflicts.groups.length > 0;
  const conflictFiles = useMemo(() => nameConflicts.groups.flatMap((group) => group.files), [nameConflicts]);
  const conflictLabels = useMemo(() => conflictFileLabels(conflictFiles), [conflictFiles]);
  const duplicatePlan = useMemo(() => duplicateRemovalPlan(drafts), [drafts]);
  const duplicateCount = duplicatePlan.alreadyImported.length;
  const removableDuplicateCount = duplicatePlan.all.length;
  // Undo sits in the review's notice area, inside the dialog's focus trap.
  // It must not change a batch that is being registered.
  const [lastRemoval, setLastRemoval] = useState<{
    message: string;
    removed: { draft: ImportDraft; index: number }[];
    groupsBefore: ImportReplicateDraft[];
    groupsAfter: ImportReplicateDraft[];
  } | null>(null);
  useEffect(() => {
    if (!opened) setLastRemoval(null);
  }, [opened]);
  // The removal button may disappear with the files it removed; keep focus in
  // the review on Undo.
  const undoButtonRef = useRef<HTMLButtonElement>(null);
  useEffect(() => {
    if (lastRemoval) undoButtonRef.current?.focus();
  }, [lastRemoval]);
  // After Undo, focus moves to the first restored card once it is back in
  // the list, instead of falling to the page body.
  const [focusAfterUndo, setFocusAfterUndo] = useState<string | null>(null);
  useEffect(() => {
    if (!focusAfterUndo) return;
    const index = drafts.findIndex((item) => item.staged_name === focusAfterUndo);
    if (index < 0) return;
    setFocusAfterUndo(null);
    activateDraft(index);
    const frame = window.requestAnimationFrame(() => {
      loadedFilesViewportRef.current
        ?.querySelector<HTMLElement>(`[data-staged-name="${CSS.escape(focusAfterUndo)}"]`)
        ?.focus();
    });
    return () => window.cancelAnimationFrame(frame);
  }, [drafts, focusAfterUndo]);
  const undoLastRemoval = () => {
    if (!lastRemoval) return;
    onRestoreSources(lastRemoval.removed);
    setFocusAfterUndo(lastRemoval.removed[0]?.draft.staged_name ?? null);
    // Groups edited since the removal stay as the user left them; the
    // restored files then come back ungrouped.
    setReplicateGroups((current) => (current === lastRemoval.groupsAfter ? lastRemoval.groupsBefore : current));
    setLastRemoval(null);
  };
  const bulkRemove = (names: string[], message: string) => {
    if (!names.length) return;
    const removed = removedDraftSnapshot(drafts, names);
    const groupsBefore = replicateGroups;
    const wanted = new Set(names);
    const groupsAfter = cleanupStagedReplicateGroups(
      replicateGroups,
      new Set(drafts.filter((item) => !wanted.has(item.staged_name)).map((item) => item.staged_name)),
    );
    setReplicateGroups(groupsAfter);
    setSelectedStagedNames((current) => new Set([...current].filter((name) => !wanted.has(name))));
    onRemoveSources(names);
    setLastRemoval({ message, removed, groupsBefore, groupsAfter });
  };
  const removeAllDuplicates = () => {
    const count = duplicatePlan.all.length;
    bulkRemove(duplicatePlan.all, `Removed ${count} duplicate${count === 1 ? "" : "s"} from this import.`);
  };
  const removeConflictingFiles = () => {
    const count = nameConflicts.removable.length;
    const copies = skippedCopiesWithSameName(drafts, nameConflicts.removable);
    bulkRemove(
      [...nameConflicts.removable, ...copies],
      `Removed ${count} conflicting file${count === 1 ? "" : "s"}${copies.length ? ` and ${copies.length} skipped cop${copies.length === 1 ? "y" : "ies"}` : ""} from this import.`,
    );
  };
  const revealDraft = (stagedName: string) => {
    const index = drafts.findIndex((item) => item.staged_name === stagedName);
    if (index < 0) return;
    activateDraft(index);
    setSelectedStagedNames(new Set([stagedName]));
  };

  const createGroup = () => {
    const name = newGroupName.trim();
    if (!name) return;
    setReplicateGroups((current) => [
      ...current,
      {
        id: `rep-${Date.now()}-${Math.random().toString(16).slice(2)}`,
        name,
        description: "",
        staged_names: [],
      },
    ]);
    groupNameEdited.current = true;
    setNewGroupName("");
  };

  const assignToGroup = (groupId: string, stagedNames = selectedNames) => {
    const uniqueNames = Array.from(new Set(stagedNames));
    if (!uniqueNames.length) return;
    setReplicateGroups((current) =>
      current.map((group) => ({
        ...group,
        staged_names:
          group.id === groupId
            ? Array.from(new Set([...group.staged_names.filter((name) => !uniqueNames.includes(name)), ...uniqueNames]))
            : group.staged_names.filter((name) => !uniqueNames.includes(name)),
      }))
    );
    setSelectedStagedNames(new Set());
  };

  const removeFromGroup = (groupId: string, stagedName: string) => {
    setReplicateGroups((current) =>
      current.map((group) =>
        group.id === groupId
          ? { ...group, staged_names: group.staged_names.filter((name) => name !== stagedName) }
          : group
      )
    );
  };

  const reviewSelectionAnchor = useRef<string | null>(null);
  const toggleSelectedStagedName = (stagedName: string, shiftKey = false) => {
    const order = drafts.map((item) => item.staged_name);
    const anchor = reviewSelectionAnchor.current;
    setSelectedStagedNames((current) => toggleReviewCardSelection(order, current, anchor, stagedName, shiftKey));
    reviewSelectionAnchor.current = stagedName;
  };

  const handleFileDragStart = (
    event: DragEvent<HTMLDivElement>,
    stagedName: string
  ) => {
    const names = selectedStagedNames.has(stagedName) ? selectedNames : [stagedName];
    event.dataTransfer.effectAllowed = "move";
    event.dataTransfer.setData("application/x-cellxplorer-import-files", JSON.stringify(names));
  };

  const handleDropOnGroup = (event: DragEvent<HTMLDivElement>, groupId: string) => {
    event.preventDefault();
    const raw = event.dataTransfer.getData("application/x-cellxplorer-import-files");
    if (!raw) return;
    assignToGroup(groupId, JSON.parse(raw) as string[]);
  };

  const updateGroup = (groupId: string, patch: Partial<ImportReplicateDraft>) => {
    setReplicateGroups((current) =>
      current.map((group) => (group.id === groupId ? { ...group, ...patch } : group))
    );
  };

  const save = useMutation({
    mutationFn: (variables: {
      mode: "separate" | "continued";
      order?: string[];
      metadataOnlySourceKeys?: string[];
      continuedCellDraft?: ContinuedCellDraft;
      folderWatch?: ImportFolderWatchDraft | null;
      jobToken: string;
    }) => {
      return post<{
        accepted: boolean;
        job_id: number;
        job_token: string | null;
        submitted_cells: number;
        submitted_sources: number;
        status: string;
      }>("/api/imports/cells", {
        job_token: variables.jobToken,
        folder_ids: destinationFolders.map(Number),
        replicate_groups: variables.mode === "continued" ? [] : outgoingGroups
          .filter((group) => group.name.trim() && group.staged_names.length > 0)
          .map((group) => ({
            name: group.name.trim(),
            description: group.description.trim() || null,
            staged_names: group.staged_names,
          })),
        cells: variables.mode === "continued"
          ? [{
              sources: (variables.order ?? continuedDrafts.map((item) => item.staged_name))
                .map((stagedName) => continuedDrafts.find((item) => item.staged_name === stagedName))
                .filter((item): item is ImportDraft => Boolean(item))
                .map((item) => ({
                  staged_name: item.staged_name,
                  source_path: item.source_path,
                  read_mode: item.read_mode,
                  filename: item.filename,
                  inspection: item.inspection,
                  allow_metadata_only: item.metadata_only &&
                    variables.metadataOnlySourceKeys?.includes(item.staged_name) === true,
                })),
              cell_name: variables.continuedCellDraft?.cell_name ?? "",
              description: variables.continuedCellDraft?.description || null,
              metadata: variables.continuedCellDraft?.metadata,
              active_mass_mg_override: variables.continuedCellDraft?.active_mass_mg_override,
              nominal_capacity_mah_override: variables.continuedCellDraft?.nominal_capacity_mah_override,
              electrode_area_cm2_override: variables.continuedCellDraft?.electrode_area_cm2_override,
              active_material_preset_id: variables.continuedCellDraft?.active_material_preset_id,
              active_material_name: variables.continuedCellDraft?.active_material_name,
              active_material_specific_capacity_mah_g:
                variables.continuedCellDraft?.active_material_specific_capacity_mah_g,
              electrode_area_preset_id: variables.continuedCellDraft?.electrode_area_preset_id,
              electrode_area_preset_name: variables.continuedCellDraft?.electrode_area_preset_name,
              folder_watch: variables.folderWatch?.enabled ? variables.folderWatch : null,
            }]
          : includedDrafts.map((d) => ({
          staged_name: d.staged_name,
          source_path: d.source_path,
          read_mode: d.read_mode,
          filename: d.filename,
          inspection: d.inspection,
          allow_metadata_only: d.metadata_only,
          cell_name: d.cell_name,
          description: d.description || null,
          metadata: d.metadata,
          active_mass_mg_override: d.active_mass_mg_override,
          nominal_capacity_mah_override: d.nominal_capacity_mah_override,
          electrode_area_cm2_override: d.electrode_area_cm2_override,
          active_material_preset_id: d.active_material_preset_id,
          active_material_name: d.active_material_name,
          active_material_specific_capacity_mah_g:
            d.active_material_specific_capacity_mah_g,
          electrode_area_preset_id: d.electrode_area_preset_id,
          electrode_area_preset_name: d.electrode_area_preset_name,
        })),
      });
    },
    onSuccess: (result, variables) => {
      const submittedCells = result.submitted_cells
        ?? (variables.mode === "continued" ? 1 : includedDrafts.length);
      recordImportTimingSample({
        recordedAt: new Date().toISOString(),
        fileCount: variables.mode === "continued" ? drafts.length : submittedCells,
        totalBytes: drafts.reduce((total, item) => total + Math.max(0, item.size), 0),
        blockingSeconds: blockingInspectionSeconds + Math.max(
          0,
          (Date.now() - (registerStartedAt.current ?? Date.now())) / 1000,
        ),
      });
      setRegistrationAccepted(true);
      const submittedSources = variables.mode === "continued" ? drafts : includedDrafts;
      notifications.show({
        message: importRegistrationSuccessMessage(submittedCells, submittedSources),
        color: "teal",
        position: "bottom-left",
      });
      qc.invalidateQueries({ queryKey: ["cells"] });
      qc.invalidateQueries({ queryKey: ["files"] });
      qc.invalidateQueries({ queryKey: ["tree"] });
      qc.invalidateQueries({ queryKey: ["replicate-groups"] });
      qc.invalidateQueries({ queryKey: ["background-jobs"] });
      qc.invalidateQueries({ queryKey: ["activity"] });
    },
    onError: (e: Error, variables) => {
      continuedSubmissionLocked.current = false;
      setAnalysisIntent(null);
      const reported = e instanceof ApiError ? serverNameConflicts(e.detail) : [];
      if (variables?.mode === "continued") {
        continuedSubmissionLocked.current = false;
        void qc.invalidateQueries({ queryKey: ["continued-import-inspection"] });
      }
      if (reported.length && variables?.mode !== "continued") {
        // The cards and the name banner say what to fix; a failure panel and
        // a toast would repeat it three times. A continued import has no
        // per-file banner, so it keeps the toast and the failure panel.
        setServerConflicts(reported);
        setRegisterToken(null);
        // Focus goes to the first card to rename instead of the page.
        setFocusAfterUndo(reported[0]?.staged_names[0] ?? null);
        return;
      }
      notifications.show({ message: e.message, color: "red" });
    },
  });
  const registerProgress = useImportJobProgress(registerToken, Boolean(registerToken));

  const registrationStatus = registerProgress.data?.status;
  const registrationCommitted = Boolean(registerProgress.data?.registration_committed);
  const committedRegistrationFailure =
    registrationAccepted && registrationStatus === "failed" && registrationCommitted;
  useEffect(() => {
    if (registrationAccepted && registrationStatus === "failed" && !registrationCommitted) {
      // A server-side registration failure has not created the Cell; return
      // the user to the editable retry path.
      continuedSubmissionLocked.current = false;
      setAnalysisIntent(null);
      setRegistrationAccepted(false);
      setRegisterToken(null);
    }
  }, [registrationAccepted, registrationCommitted, registrationStatus]);
  const linkedCacheJobId = registerProgress.data?.cache_job_id;
  const linkedCachePreparation = useQuery({
    queryKey: ["import-cache-preparation", linkedCacheJobId],
    queryFn: () => get<BackgroundJob>(`/api/background-jobs/${linkedCacheJobId}`),
    enabled: registrationAccepted && registerProgress.data?.cache_handoff_complete === true && linkedCacheJobId != null,
    refetchInterval: query => !query.state.data || query.state.data.status === "running" || query.state.data.status === "paused" ? 500 : false,
  });
  const preparationState = importPreparationState(registerProgress.data, linkedCachePreparation.data);
  const cachePreparationFailed = preparationState === "failed";
  const cachePreparationActive = preparationState !== "ready";
  const registrationUi = importRegistrationUiState(
    registrationAccepted,
    registrationStatus,
    save.isPending,
    registrationCommitted,
    cachePreparationActive,
  );
  const effectiveRegistrationUi = committedRegistrationFailure
    ? { ...registrationUi, editingLocked: true }
    : registrationUi;
  // Spec 129 A: from the moment Import is pressed until registration has
  // committed or failed, the review cannot be resubmitted or left with Back.
  const registering = registrationUi.closeLocked;
  const reviewLocked = effectiveRegistrationUi.editingLocked;
  useEffect(() => {
    if (reviewLocked) setLastRemoval(null);
  }, [reviewLocked]);

  const continueInBackground = useCallback((analysisId?: number) => {
    if (handoffStarted.current || handoffPending) return;
    handoffStarted.current = true;
    setClosingBranch(registrationUi.showDone ? "done" : "continue");
    setHandoffPending(true);
    const created = registerProgress.data?.created_cell_ids;
    if (registrationCommitted && created?.length) {
      qc.setQueryData<ImportedCellHighlight>(importedCellHighlightKey, previous =>
        queueImportedCells(previous, created, Date.now()));
    }
    // The registration job exposes its commit boundary before the modal can
    // be detached. Start the active-library refreshes after that boundary, but
    // do not make the modal wait for them: the query cache remains available
    // after this editor unmounts and can finish refreshing in the background.
    void Promise.all([
      qc.refetchQueries({ queryKey: ["cells"], type: "active" }),
      qc.refetchQueries({ queryKey: ["files"], type: "active" }),
      qc.refetchQueries({ queryKey: ["tree"], type: "active" }),
      qc.refetchQueries({ queryKey: ["replicate-groups"], type: "active" }),
    ]).catch((error: unknown) => {
      addDebugEvent("import:handoffRefreshFailed", {
        error: error instanceof Error ? error.message : String(error),
      });
    });
    // Schedule the close separately so a slow or failed refresh can never keep
    // the user on Step 3. Promise.resolve().then() also captures a synchronous
    // exception from an onSaved implementation without an unhandled rejection.
    void Promise.resolve()
      .then(() => onSaved())
      .then(() => {
        if (analysisId != null) navigate(`/analyses/${analysisId}`);
      })
      .catch((error: unknown) => {
        if (analysisId != null) notifications.show({ color: "orange", message: "Analysis saved. Open it from the Analysis Database." });
        addDebugEvent("import:handoffCloseFailed", {
          error: error instanceof Error ? error.message : String(error),
        });
      });
  }, [handoffPending, navigate, qc, onSaved, registrationUi.showDone, registrationCommitted, registerProgress.data?.created_cell_ids]);

  useEffect(() => {
    if (!registrationAccepted || !registerProgress.data) return;
    if (registerProgress.data.status === "completed") {
      void qc.invalidateQueries({ queryKey: ["cells"] });
      void qc.invalidateQueries({ queryKey: ["files"] });
      void qc.invalidateQueries({ queryKey: ["tree"] });
      void qc.invalidateQueries({ queryKey: ["replicate-groups"] });
      void qc.invalidateQueries({ queryKey: ["background-jobs"] });
      void qc.invalidateQueries({ queryKey: ["activity"] });
    }
  }, [qc, registerProgress.data, registrationAccepted]);

  // onSaved() resets the draft state while the modal is still mounted, so without latching
  // the footer and button would flash the pre-save review state for a moment before closing.
  const shouldShowDone = registrationUi.showDone || closingBranch === "done";
  const shouldShowContinue =
    !shouldShowDone && (registrationUi.showContinue || committedRegistrationFailure || closingBranch === "continue");

  const openingAnalysis = !!analysisIntent && analysisIntent.token === registerToken &&
    registrationAccepted && registrationCommitted && !analysisFailure;
  const createImported = useMutation({
    retry: false,
    mutationFn: async (intent: NonNullable<typeof analysisIntent>) => {
      const entries = importedAnalysisEntries(registerProgress.data?.created_cell_ids, intent.count);
      if (!entries) throw new Error("Missing committed Cell IDs");
      return createAnalysisForCells(intent.title, entries);
    },
    onSuccess: (analysis) => {
      void qc.invalidateQueries({ queryKey: ["analyses"] });
      void qc.invalidateQueries({ queryKey: ["tree"] });
      continueInBackground(analysis.id);
    },
    onError: (error, intent) => {
      if (error instanceof ApiError && error.status === 409) {
        setAnalysisTitle(intent.title);
        setAnalysisPrompt("rename");
      } else {
        setAnalysisFailure("Cells imported. Analysis creation could not be confirmed. Check the Analysis Database before creating another.");
      }
    },
  });
  const { mutate: createForJob } = createImported;
  useEffect(() => {
    if (!analysisIntent) {
      if (registrationUi.showDone) continueInBackground();
      return;
    }
    if (!openingAnalysis || claimedToken.current === analysisIntent.token) return;
    claimedToken.current = analysisIntent.token;
    createForJob(analysisIntent);
  }, [analysisIntent, openingAnalysis, registrationUi.showDone, continueInBackground, createForJob]);

  const groupNames = replicateGroups.map((group) => group.name.trim()).filter(Boolean);
  const duplicateGroupName = new Set(groupNames).size !== groupNames.length;
  const outgoingGroups = cleanupStagedReplicateGroups(
    replicateGroups,
    new Set(includedDrafts.map((item) => item.staged_name)),
  );
  const invalidGroups = outgoingGroups.filter(
    (group) => group.name.trim() && group.staged_names.length > 0 && group.staged_names.length < 2
  );
  const canSave =
    includedDrafts.length > 0 &&
    includedDrafts.every((d) => d.cell_name.trim()) &&
    includedDrafts.every(
      (d) =>
        d.active_material_selection === "custom" ||
        Boolean(
          (d.active_mass_mg_override ?? d.active_mass_mg) &&
            d.nominal_capacity_mah_override
        )
    ) &&
    !hasCellNameConflicts &&
    !duplicateGroupName &&
    invalidGroups.length === 0;
  const importBlocked = registering || registrationAccepted || continuedSubmissionLocked.current ||
    !(continuedMode ? continuedSubmissionState.canSubmit : canSave);
  const sampleCount = continuedMode ? 1 : includedDrafts.length;
  const requestAnalysis = () => {
    const name = continuedMode ? continuedCellDraft.cell_name : includedDrafts[0]?.cell_name;
    const title = defaultAnalysisNameForCells([{ name: name ?? "" }], sampleCount);
    if (sampleCount <= IMPORT_ANALYSIS_CONFIRM_ABOVE) return submitImport(title);
    setAnalysisTitle(title);
    setAnalysisPrompt("large");
  };
  const cancelPrompt = () => {
    if (analysisPrompt === "rename") setAnalysisFailure("Cells imported. No new analysis created.");
    setAnalysisPrompt(null);
  };
  const confirmTitle = () => {
    const title = analysisTitle.trim();
    if (!title) return;
    if (analysisPrompt === "large") submitImport(title);
    else if (analysisPrompt === "rename" && analysisIntent && !createImported.isPending) {
      setAnalysisPrompt(null);
      createForJob({ ...analysisIntent, title });
    }
  };
  const rawRangeStart = rawData && rawData.total_rows > 0 ? rawData.offset + 1 : 0;
  const rawRangeEnd = rawData
    ? Math.min(rawData.offset + rawData.rows.length, rawData.total_rows)
    : 0;
  const metadataRows = draft ? Object.entries(combinedMetadata(draft)) : [];
  const loadedFilesWindow = importDraftWindow(
    drafts.length,
    loadedFilesScrollTop,
    520,
    IMPORT_DRAFT_ROW_HEIGHT,
    IMPORT_DRAFT_ROW_OVERSCAN,
  );
  const loadedFilesStart = loadedFilesWindow.start;
  const loadedFilesEnd = loadedFilesWindow.end;
  const visibleDrafts = drafts.slice(loadedFilesStart, loadedFilesEnd);

  useEffect(() => {
    const viewport = loadedFilesViewportRef.current;
    if (!viewport || drafts.length === 0) return;
    const top = active * IMPORT_DRAFT_ROW_HEIGHT;
    const bottom = top + IMPORT_DRAFT_ROW_HEIGHT;
    if (top < viewport.scrollTop) viewport.scrollTop = top;
    else if (bottom > viewport.scrollTop + viewport.clientHeight) {
      viewport.scrollTop = bottom - viewport.clientHeight;
    }
  }, [active, drafts.length]);


  useEffect(() => {
    if (
      !opened
      || continuedMode
      || !draft
      || isRegisteredExactDuplicate(draft)
      || !shouldRequestImportPreview(draft, true)
    ) return;
    onPreviewRequested(draft);
  }, [continuedMode, draft, onPreviewRequested, opened]);

  return (
    <>
      <ImportModalShell
        opened={opened}
        onClose={registrationAccepted && registrationCommitted ? () => continueInBackground() : handleClose}
        closeDisabled={effectiveRegistrationUi.closeLocked || openingAnalysis}
        escapeDisabled={analysisPrompt !== null}
        closeDisabledReason={registering ? IMPORT_REGISTERING_X_REASON : undefined}
        title="Import cells"
        step={3}
        fill
        notice={
          duplicateCount > 0 || batchDuplicates.size > 0 || hasCellNameConflicts || committedRegistrationFailure || lastRemoval ? (
            <Stack gap="xs">
              {lastRemoval && (
                <Alert color="gray" variant="light" p="xs" icon={<IconCheck size={16} />}>
                  <Group justify="space-between" wrap="nowrap" gap="sm">
                    <Text size="sm">{lastRemoval.message}</Text>
                    <Group gap="xs" wrap="nowrap">
                      <Button ref={undoButtonRef} size="compact-sm" variant="default" onClick={undoLastRemoval}>Undo</Button>
                      <CloseButton
                        size="sm"
                        aria-label="Dismiss"
                        onClick={() => {
                          setLastRemoval(null);
                          // Focus moves to the file list instead of the page.
                          loadedFilesViewportRef.current?.querySelector<HTMLElement>("[data-staged-name]")?.focus();
                        }}
                      />
                    </Group>
                  </Group>
                </Alert>
              )}
              {committedRegistrationFailure && (
                <Alert color="orange" icon={<IconAlertTriangle size={16} />} p="xs">
                  Cell registration committed, but its background handoff reported a failure. Return to the program to inspect the import job; do not resubmit these sources.
                </Alert>
              )}
              {(duplicateCount > 0 || batchDuplicates.size > 0) && (
                <Alert color="orange" icon={<IconAlertTriangle size={16} />} p="xs">
                  <Group justify="space-between" align="center" wrap="nowrap" gap="sm">
                    <Text size="sm">
                      {`${duplicateCount + batchDuplicates.size} file${duplicateCount + batchDuplicates.size === 1 ? "" : "s"} will be skipped: `}
                      {[
                        duplicateCount > 0 ? `${duplicateCount} already imported` : null,
                        batchDuplicates.size > 0
                          ? `${batchDuplicates.size} duplicate${batchDuplicates.size === 1 ? "" : "s"} of another file in this import`
                          : null,
                      ].filter(Boolean).join(", ")}.
                    </Text>
                    <Tooltip label={duplicateRemovalTooltip(duplicatePlan)} multiline w={300} withArrow>
                      <Button
                        size="compact-sm"
                        variant="default"
                        disabled={removableDuplicateCount === 0 || effectiveRegistrationUi.editingLocked}
                        onClick={removeAllDuplicates}
                        style={{ flex: "none" }}
                      >
                        Remove duplicates ({removableDuplicateCount})
                      </Button>
                    </Tooltip>
                  </Group>
                  {includedDrafts.length === 0 && (
                    <Text size="sm" mt={4}>
                      All selected files are already in the Cell Database.
                    </Text>
                  )}
                </Alert>
              )}
              {hasCellNameConflicts && (
                <Alert color="red" icon={<IconAlertTriangle size={16} />} p="xs">
                  <Group justify="space-between" align="center" wrap="nowrap" gap="sm">
                    <Text size="sm">
                      {conflictFiles.length === 1
                        ? "1 file needs another Cell name: "
                        : `${conflictFiles.length} files need another Cell name: `}
                      {conflictFiles.slice(0, 4).map((file, index) => (
                        <span key={file.staged_name}>
                          {index > 0 && ", "}
                          <Anchor
                            component="button"
                            type="button"
                            size="sm"
                            c="inherit"
                            underline="always"
                            onClick={() => revealDraft(file.staged_name)}
                          >
                            {conflictLabels.get(file.staged_name) ?? file.filename}
                          </Anchor>
                        </span>
                      ))}
                      {conflictFiles.length > 4 && ` and ${conflictFiles.length - 4} more`}
                      .
                    </Text>
                    <Tooltip
                      label="Takes out every file whose name is already a Cell, and all but the first file of names used twice in this batch. You can undo it."
                      multiline
                      w={320}
                      withArrow
                    >
                      <Button
                        size="compact-sm"
                        variant="default"
                        disabled={effectiveRegistrationUi.editingLocked || nameConflicts.removable.length === 0}
                        onClick={removeConflictingFiles}
                        style={{ flex: "none" }}
                      >
                        Remove conflicting files ({nameConflicts.removable.length})
                      </Button>
                    </Tooltip>
                  </Group>
                </Alert>
              )}
            </Stack>
          ) : null
        }
        progress={
          registerToken ? (
            <Paper withBorder p="xs">
              <ImportProgressPanel
                stage="register"
                job={registerProgress.data}
                preparationJob={linkedCachePreparation.data}
                error={save.isError && save.error instanceof Error ? save.error.message : null}
              />
            </Paper>
          ) : null
        }
        actions={
          <>
            {analysisFailure ? <Text size="sm" c="red" role="alert">{analysisFailure}</Text>
            : openingAnalysis ? <Text size="sm" role="status">Cells imported. Opening analysis…</Text>
            : shouldShowDone ? (
              <Text size="sm" c="dimmed">Import complete. Cells are ready.</Text>
            ) : shouldShowContinue ? (
              <Text size="sm" c="dimmed">{cachePreparationFailed ? "Registration is committed. Scientific preparation did not finish successfully; review Activity for details." : "Registration is committed. Scientific data preparation continues in the background."}</Text>
            ) : continuedMode ? (
              continuedSubmissionState.inspectionStatus === "error" ? (
                <Text size="sm" c="red">Continuity inspection failed; resolve the source error before importing.</Text>
              ) : continuedSubmissionState.findingAction === "blocking" ? (
                <Text size="sm" c="red">Resolve the blocking continuity findings above before importing.</Text>
              ) : continuedSubmissionState.inspectionStatus === "preparing" ? (
                <Text size="sm" c="dimmed">Continuity inspection is still preparing.</Text>
              ) : continuedSubmissionState.inspectionStatus === "not_started" ? (
                <Text size="sm" c="dimmed">Inspect continuity before importing.</Text>
              ) : trackingEligibility.eligible && folderWatch ? (
                <Text size="xs" c="dimmed" truncate title={folderWatch.folder_path}>
                  {folderWatch.enabled ? "Folder tracking enabled" : "Folder tracking disabled"} · {folderTrackingInlineSummary(folderWatch)}
                </Text>
              ) : (
                <Text size="xs" c="dimmed">{trackingEligibility.reason ?? "Folder tracking is unavailable for this selection."}</Text>
              )
            ) : (
              // While registering, the progress panel names the operation.
              <Text size="sm" c="dimmed">
                {registering ? "" : `Review ${drafts.length} file${drafts.length === 1 ? "" : "s"} before saving.`}
              </Text>
            )}
            <ImportModalPrimaryActions>
              {!shouldShowDone && !shouldShowContinue && (
                <Button
                  variant="default"
                  leftSection={<IconArrowLeft size={15} />}
                  disabled={registering}
                  onClick={onBack}
                >
                  Back
                </Button>
              )}
              {openingAnalysis ? <Button loading>Opening analysis</Button>
              : analysisFailure ? <Button onClick={() => continueInBackground()}>View imported Cells</Button>
              : shouldShowDone ? (
                <Button
                  loading={handoffPending || closingBranch !== null}
                  disabled={handoffPending || closingBranch !== null}
                  onClick={() => void continueInBackground()}
                >
                  Done
                </Button>
              ) : shouldShowContinue ? (
                <Button
                  loading={handoffPending || closingBranch !== null}
                  disabled={handoffPending || closingBranch !== null}
                  onClick={() => void continueInBackground()}
                >
                  {committedRegistrationFailure || cachePreparationFailed ? "Return to program" : "Continue in background"}
                </Button>
              ) : (
                <>
                  {registering && !save.isPending ? (
                    // Closing does not stop the registration job; say so
                    // instead of offering a "Cancel" that cancels nothing.
                    <Tooltip label={IMPORT_REGISTERING_CLOSE_REASON} multiline w={300} withArrow>
                      <Button variant="default" onClick={handleClose}>
                        Close
                      </Button>
                    </Tooltip>
                  ) : (
                    <Button variant="default" disabled={save.isPending} onClick={handleClose}>
                      Cancel
                    </Button>
                  )}
                  <Button variant="light" leftSection={<IconDeviceFloppy size={16} />}
                    disabled={importBlocked} loading={registering && !analysisIntent} onClick={() => submitImport()}>
                    {continuedMode ? "Import one continued cell" : `Import ${sampleCount} cell${sampleCount === 1 ? "" : "s"}`}
                  </Button>
                  <Button disabled={importBlocked} loading={registering && !!analysisIntent} onClick={requestAnalysis}>
                    Import &amp; open analysis
                  </Button>
                </>
              )}
            </ImportModalPrimaryActions>
          </>
        }
      >
        <Modal opened={analysisPrompt !== null} onClose={cancelPrompt}
          title={analysisPrompt === "rename" ? "Choose another analysis title" : "Import & open analysis"}>
          <Stack gap="sm">
            {analysisPrompt === "rename"
              ? <Alert color="orange">Cells imported. An analysis with this title already exists.</Alert>
              : <Alert color="orange">Preparing plots for {sampleCount} new Cells may take longer.
                You can go back and import the Cells without opening an analysis.</Alert>}
            <SelectInitialTitleInput label="Title" value={analysisTitle}
              onChange={event => setAnalysisTitle(event.currentTarget.value)}
              onKeyDown={event => { if (event.key === "Enter") confirmTitle(); }} />
            <Group justify="flex-end">
              <Button variant="default" onClick={cancelPrompt}>{analysisPrompt === "rename" ? "Cancel" : "Back"}</Button>
              <Button onClick={confirmTitle} disabled={!analysisTitle.trim() || (analysisPrompt === "large" && importBlocked)}>
                {analysisPrompt === "rename" ? "Create and open" : "Import & open analysis"}
              </Button>
            </Group>
          </Stack>
        </Modal>
        {draft && (
          <fieldset
            disabled={effectiveRegistrationUi.editingLocked}
            style={{
              border: 0,
              margin: 0,
              minWidth: 0,
              padding: 0,
              // The step owns its scrolling from here down: this column fills
              // the work area and only the panes at the bottom scroll.
              display: "flex",
              flexDirection: "column",
              minHeight: 0,
              flex: 1,
            }}
          >
          <Stack gap="md" style={{ flex: 1, minHeight: 0 }}>
            {drafts.length >= 1 && (
              <Box pos="relative" style={{ flex: "none" }}>
                <SegmentedControl
                  fullWidth
                  value={continuedMode ? "continued" : "separate"}
                  onChange={(value) => {
                    const nextMode = value === "continued";
                    setModeOverride(nextMode);
                    if (nextMode) onActive(0);
                  }}
                  data={[
                    { value: "separate", label: "Separate cells" },
                    { value: "continued", label: "One continued cell" },
                  ]}
                />
                {opened && modeOverride === null && suggestedChannel && (
                  <ContinuedModeNotice key={suggestedChannel} channel={suggestedChannel} />
                )}
              </Box>
            )}
            {continuedMode ? (
              <ContinuedImportEditor
                opened={opened}
                drafts={continuedDrafts}
                cellDraft={continuedCellDraft}
                onCellDraftChange={setContinuedCellDraft}
                onAddMoreSources={onAddMoreSources}
                onRemoveSource={removeSource}
                onSwitchToSeparate={() => setModeOverride(false)}
                addingMore={addingMore || save.isPending}
                destinationFolders={destinationFolders}
                onDestinationFoldersChange={setDestinationFolders}
                folderSelectData={folderSelectData}
                materialPresets={materialPresetsQuery.data?.presets ?? []}
                areaPresets={areaPresetsQuery.data?.presets ?? []}
                onSubmissionStateChange={setContinuedSubmissionState}
                folderWatch={folderWatch}
                onFolderWatchChange={setFolderWatch}
                folderTrackingReason={trackingEligibility.reason}
                onOpenFolderTrackingSettings={() => setFolderTrackingSettingsOpen(true)}
                onRawData={(stagedName) => {
                  const targetIndex = drafts.findIndex((item) => item.staged_name === stagedName);
                  const target = targetIndex >= 0 ? drafts[targetIndex] : undefined;
                  if (!target) return;
                  onActive(targetIndex);
                  loadRawData(0, target);
                }}
                onPreviewRequested={onPreviewRequested}
                importing={save.isPending}
              />
            ) : (
            <Stack gap="sm" style={{ flex: 1, minHeight: 0 }}>
            {/* Step-specific commands only. Cancel/Import live in the footer
                with the other step navigation. Stays put while the panes scroll. */}
            <Group
              justify="flex-end"
              align="center"
              gap="xs"
              wrap="wrap"
              style={{ minWidth: 0, flex: "none" }}
            >
              <Button
                variant="default"
                leftSection={<IconPlus size={16} />}
                loading={addingMore || save.isPending}
                disabled={save.isPending}
                onClick={onAddMoreSources}
              >
                Add more sources
              </Button>
              <MultiSelect
                w={280}
                size="xs"
                placeholder="No folder"
                data={folderSelectData}
                value={destinationFolders}
                onChange={setDestinationFolders}
                clearable
                searchable
              />
            </Group>
            <Group
              align="stretch"
              gap="md"
              wrap="nowrap"
              style={{ minWidth: 0, flex: 1, minHeight: 0 }}
            >
              <Paper
                withBorder
                p="xs"
                w={250}
                style={{ flex: "0 1 250px", minWidth: 190, display: "flex", flexDirection: "column", minHeight: 0 }}
              >
                <Stack gap="xs" style={{ flex: 1, minHeight: 0 }}>
                  <Group justify="space-between" wrap="nowrap">
                    <Text size="sm" fw={700}>
                      Replicates
                    </Text>
                    <Badge size="xs" variant="light">
                      {replicateGroups.length}
                    </Badge>
                  </Group>
                  <Group gap="xs" wrap="nowrap">
                    <TextInput
                      size="xs"
                      placeholder="Group name"
                      value={newGroupName}
                      onChange={(event) => {
                        groupNameEdited.current = true;
                        setNewGroupName(event.currentTarget.value);
                      }}
                      onKeyDown={(event) => {
                        if (event.key === "Enter") createGroup();
                      }}
                      style={{ flex: 1 }}
                    />
                    <Button size="xs" leftSection={<IconPlus size={14} />} onClick={createGroup}>
                      Group
                    </Button>
                  </Group>
                  <ScrollArea style={{ flex: 1, minHeight: 0 }} type="auto">
                    <Stack gap={8}>
                      {replicateGroups.map((group) => (
                        <Paper
                          key={group.id}
                          withBorder
                          p="xs"
                          onDragOver={(event) => event.preventDefault()}
                          onDrop={(event) => handleDropOnGroup(event, group.id)}
                          style={{
                            borderColor: draft && group.staged_names.includes(draft.staged_name)
                              ? "var(--mantine-primary-color-5)"
                              : undefined,
                          }}
                        >
                          <Stack gap={6}>
                            <Group gap={6} wrap="nowrap">
                              <IconGripVertical size={15} color="var(--mantine-color-gray-5)" />
                              <TextInput
                                size="xs"
                                value={group.name}
                                onChange={(event) =>
                                  updateGroup(group.id, { name: event.currentTarget.value })
                                }
                                style={{ flex: 1 }}
                              />
                              <Badge size="xs" variant="light">
                                {group.staged_names.length}
                              </Badge>
                              <Button
                                size="compact-xs"
                                variant="subtle"
                                color="red"
                                onClick={() =>
                                  setReplicateGroups((current) =>
                                    current.filter((item) => item.id !== group.id)
                                  )
                                }
                              >
                                <IconX size={13} />
                              </Button>
                            </Group>
                            <Button
                              size="xs"
                              variant="default"
                              leftSection={<IconArrowLeft size={14} />}
                              disabled={selectedNames.length === 0}
                              onClick={() => assignToGroup(group.id)}
                            >
                              Assign selected
                            </Button>
                            {group.staged_names.length ? (
                              <Stack gap={4}>
                                {group.staged_names.map((stagedName) => {
                                  const item = stagedNameToDraft.get(stagedName);
                                  if (!item) return null;
                                  return (
                                    <Group key={stagedName} gap={4} wrap="nowrap">
                                      <Text size="xs" truncate style={{ flex: 1 }}>
                                        {item.cell_name || item.filename}
                                      </Text>
                                      <Button
                                        size="compact-xs"
                                        variant="subtle"
                                        color="gray"
                                        onClick={() => removeFromGroup(group.id, stagedName)}
                                      >
                                        <IconX size={12} />
                                      </Button>
                                    </Group>
                                  );
                                })}
                              </Stack>
                            ) : (
                              <Paper withBorder p="xs" bg="light-dark(var(--mantine-color-gray-0), var(--mantine-color-dark-6))">
                                <Text size="xs" c="dimmed" ta="center">
                                  Drop selected cells here
                                </Text>
                              </Paper>
                            )}
                          </Stack>
                        </Paper>
                      ))}
                      {replicateGroups.length === 0 && (
                        <Paper withBorder p="sm" bg="light-dark(var(--mantine-color-gray-0), var(--mantine-color-dark-6))">
                          <Text size="xs" c="dimmed" ta="center">
                            Create a group, then assign selected cells.
                          </Text>
                        </Paper>
                      )}
                    </Stack>
                  </ScrollArea>
                </Stack>
              </Paper>

              <Paper
                withBorder
                p="xs"
                w={330}
                style={{ flex: "0 1 330px", minWidth: 240, display: "flex", flexDirection: "column", minHeight: 0 }}
              >
                <Stack gap="xs" style={{ flex: 1, minHeight: 0 }}>
                  <Group justify="space-between" wrap="nowrap" style={{ flex: "none" }}>
                    <Text ref={loadedFilesHeadingRef} size="sm" fw={700} tabIndex={-1}>
                      Loaded files
                    </Text>
                   <Badge size="xs" variant="light">
                     {selectedNames.length} selected
                   </Badge>
                 </Group>
                   <Box
                     ref={loadedFilesViewportRef}
                     onScroll={(event) => setLoadedFilesScrollTop(event.currentTarget.scrollTop)}
                     style={{ flex: 1, minHeight: 0, overflowY: "auto" }}
                   >
                     <Box style={{ position: "relative", height: drafts.length * IMPORT_DRAFT_ROW_HEIGHT }}>
                       <Box
                         style={{
                           position: "absolute",
                           top: loadedFilesStart * IMPORT_DRAFT_ROW_HEIGHT,
                           left: 0,
                           right: 0,
                         }}
                       >
                         {visibleDrafts.map((item, visibleIndex) => {
                           const index = loadedFilesStart + visibleIndex;
                           const groups = stagedNameToGroups.get(item.staged_name) ?? [];
                           const checked = selectedStagedNames.has(item.staged_name);
                           const duplicate = isRegisteredExactDuplicate(item);
                           const copyOf = batchDuplicates.get(item.staged_name);
                           const nameConflict = nameConflicts.byStagedName.get(item.staged_name);
                           const flagged = duplicate || Boolean(copyOf) || Boolean(nameConflict);
                           const previewError = item.preview_state.status === "error"
                             ? item.preview_state.message
                             : null;
                           const stateLabel = duplicate
                             ? "Already imported"
                             // Short labels fit a narrow card; the tooltip,
                             // the detail pane and the banner name the files.
                             : copyOf
                               ? "Duplicate"
                             : nameConflict
                               ? nameConflict.kind === "existing" ? "Name in use" : "Same name"
                             : item.metadata_only
                             ? "Metadata only"
                             : previewError
                              ? "Capacity preview unavailable"
                               : item.import_match?.kind === "possible_update"
                                  ? "Similar library file"
                                 : item.preview_state.status === "loading"
                                   ? "Loading preview"
                                   : item.preview_state.status === "idle"
                                     ? "Preview not loaded"
                                     : "Ready";
                           return (
                             <Box key={item.staged_name} style={{ height: IMPORT_DRAFT_ROW_HEIGHT, paddingBottom: 6 }}>
                               <Paper
                                 withBorder
                                 p="xs"
                                 data-staged-name={item.staged_name}
                                 draggable
                                 onDragStart={(event) => handleFileDragStart(event, item.staged_name)}
                                 style={{
                                   cursor: "pointer",
                                   borderColor: index === active ? "var(--mantine-primary-color-5)" : undefined,
                                   background: checked
                                     ? "light-dark(var(--mantine-primary-color-0), var(--mantine-primary-color-9))"
                                     : undefined,
                                   boxShadow: nameConflict
                                     ? "inset 3px 0 0 var(--mantine-color-red-6)"
                                     : undefined,
                                 }}
                                 tabIndex={0}
                                 onClick={() => activateDraft(index)}
                                 onKeyDown={(event) => {
                                   if (event.key === "ArrowDown" || event.key === "ArrowUp") {
                                     event.preventDefault();
                                     const offset = event.key === "ArrowDown" ? 1 : -1;
                                     const nextIndex = Math.max(0, Math.min(drafts.length - 1, index + offset));
                                     activateDraft(nextIndex);
                                   }
                                 }}
                               >
                                 <Group align="start" wrap="nowrap">
                                   <Checkbox
                                     mt={2}
                                     aria-label={`Select ${item.filename}`}
                                     checked={checked}
                                     onClick={(event) => event.stopPropagation()}
                                     onChange={(event) => toggleSelectedStagedName(item.staged_name, Boolean((event.nativeEvent as MouseEvent).shiftKey))}
                                   />
                                   <Stack gap={2} style={{ flex: 1, minWidth: 0 }}>
                                     <Text size="sm" fw={index === active ? 700 : 500} truncate>
                                       {item.cell_name || item.filename}
                                     </Text>
                                     <Text size="xs" c="dimmed" truncate>
                                       {item.filename}
                                     </Text>
                                     {/* Size and state share a line: two separate
                                         rows made the card taller than its content. */}
                                     <Group gap={4} wrap="nowrap">
                                       <Text size="xs" c="dimmed" style={{ flex: "none" }}>
                                         {formatBytes(item.size)}
                                       </Text>
                                       <Text size="xs" c="dimmed" style={{ flex: "none" }} aria-hidden="true">
                                         ·
                                       </Text>
                                        {item.metadata_only || flagged ? (
                                         // On a checked card the tinted background would make
                                         // red or orange text unreadable; the inset bar and the
                                         // icon still mark the state.
                                         <IconAlertTriangle size={13} color={checked ? "currentColor" : nameConflict ? "var(--mantine-color-red-7)" : "var(--mantine-color-orange-7)"} aria-hidden="true" style={{ flex: "none" }} />
                                       ) : null}
                                        <Tooltip label={
                                          duplicate ? "This exact file is already in the Cell Database. It will be skipped."
                                          : copyOf ? `Same contents as ${stagedFileDisplayName(copyOf, item.filename)}, which stays in the import. This copy will be skipped.`
                                          : nameConflict?.kind === "existing" ? `A Cell named “${nameConflict.cellName}” already exists. Rename this file's Cell before importing.`
                                          : nameConflict ? `${draftConflictLabel(nameConflict, item.filename)}. Give each file its own Cell name before importing.`
                                          : previewError ? `The capacity preview could not be prepared: ${previewError}. Review the source before importing; import may also fail.` : item.import_match?.kind === "possible_update" ? "A library file has a similar name or path. Its checksum differs; importing this file will not replace the existing cell." : stateLabel} multiline w={360} withArrow styles={{ tooltip: { overflowWrap: "anywhere" } }}>
                                          <Text size="xs" truncate c={checked && (nameConflict || flagged || item.metadata_only) ? undefined : nameConflict ? "red" : duplicate || copyOf || item.metadata_only ? "orange" : "dimmed"}>
                                            {stateLabel}
                                          </Text>
                                        </Tooltip>
                                     </Group>
                                     {groups.length > 0 && (
                                       <Group gap={4}>
                                         {groups.map((group) => (
                                           <Badge key={group.id} size="xs" color="var(--mantine-primary-color-6)" variant="light">
                                             {group.name}
                                           </Badge>
                                         ))}
                                       </Group>
                                     )}
                                   </Stack>
                                   <Button
                                     variant="subtle"
                                     color="red"
                                     size="compact-xs"
                                     aria-label={`Remove ${item.filename} from import`}
                                     disabled={save.isPending}
                                     onClick={(event) => {
                                       event.stopPropagation();
                                       removeCard(item.staged_name);
                                     }}
                                   >
                                     <IconX size={14} />
                                   </Button>
                                 </Group>
                               </Paper>
                             </Box>
                           );
                         })}
                       </Box>
                     </Box>
                   </Box>
                </Stack>
              </Paper>

              {/* The detail panel is the tall one. It scrolls inside its own
                  column so it cannot drag the toolbar and column headers with it. */}
              <Paper
                withBorder
                p="xs"
                style={{ flex: "1 1 0", minWidth: 300, maxWidth: 470, display: "flex", flexDirection: "column", minHeight: 0 }}
              >
              {/* Spec 129.2 C: vertical only; the fields below wrap instead of
                  pushing the panel sideways under a horizontal scrollbar. */}
              <ScrollArea style={{ flex: 1, minHeight: 0 }} type="auto" scrollbars="y" offsetScrollbars="y">
              <Stack gap="md" pr="xs" style={{ minWidth: 0 }}>
              <Group justify="space-between" align="start">
                <div>
                  <Text fw={700}>{draft.cell_name || draft.filename}</Text>
                  <Text size="xs" c="dimmed">
                    One selected file will become one cell.
                  </Text>
                </div>
                <Group gap="xs">
                  {draft.import_match && !(draft.import_match.kind === "exact_duplicate" && draft.import_match.registered) && !(draft.import_match.kind === "possible_update" && (batchDuplicates.has(draft.staged_name) || nameConflicts.byStagedName.has(draft.staged_name))) && (
                    <Badge
                      color={draft.import_match.kind === "possible_update" ? "gray" : "orange"}
                      variant="light"
                    >
                      {draft.import_match.kind === "exact_duplicate" ? "indexed" : "similar file"}
                    </Badge>
                  )}
                  {draft.metadata_error && (
                    <Badge color="orange" variant="light">
                      metadata warning
                    </Badge>
                  )}
                  {!draft.metadata_only && (
                    <Button
                      variant="default"
                      size="xs"
                      leftSection={<IconTable size={14} />}
                      onClick={() => loadRawData(0)}
                    >
                      Raw data
                    </Button>
                  )}
                </Group>
              </Group>

              {draft.metadata_only && (
                <Alert color="orange" icon={<IconAlertTriangle size={16} />}>
                  <Stack gap="xs">
                    <Text size="sm" fw={600}>
                      BioLogic metadata-only source
                    </Text>
                    <Text size="sm">
                      {draft.capability_warning ||
                        "This file can be registered with its header metadata, but it cannot be used for canonical cycling analysis yet."}
                    </Text>
                  </Stack>
                </Alert>
              )}

              {/* Both kinds of skipped file get the same alert in the same place. */}
              {draft.import_match?.kind === "exact_duplicate" && draft.import_match.registered ? (
                <Alert color="orange" icon={<IconAlertTriangle size={16} />} p="xs">
                  Already in the Cell Database as <strong>{draft.import_match.cell_name || draft.import_match.filename}</strong>. This file will be skipped.
                </Alert>
              ) : batchDuplicates.get(draft.staged_name) ? (
                <Alert color="orange" icon={<IconAlertTriangle size={16} />} p="xs">
                  Duplicate of <strong>{stagedFileDisplayName(batchDuplicates.get(draft.staged_name)!, draft.filename)}</strong>. This copy has the same contents and will be skipped.
                </Alert>
              ) : null}
              <TextInput
                label="Cell name"
                value={draft.cell_name}
                error={(() => {
                  const conflict = nameConflicts.byStagedName.get(draft.staged_name);
                  if (!conflict) return undefined;
                  return conflict.kind === "existing"
                    ? `A Cell named “${conflict.cellName}” already exists. Choose another name.`
                    : `${draftConflictLabel(conflict, draft.filename)}. Give each file its own name.`;
                })()}
                onChange={(e) =>
                  onChange(active, { ...draft, cell_name: e.currentTarget.value })
                }
              />
              <Textarea
                label="Cell notes"
                autosize
                minRows={3}
                value={draft.description}
                onChange={(e) =>
                  onChange(active, { ...draft, description: e.currentTarget.value })
                }
              />

              <Divider
                label={
                  <Group gap={6} wrap="nowrap">
                    <span>Scientific values</span>
                    <ImportInfoHint label="Cycler values remain preserved as source metadata. Enter an override only when the source value is incorrect or missing." />
                  </Group>
                }
                labelPosition="left"
              />
              <Box style={IMPORT_FIELD_PAIR_STYLE}>
                <CellMassInput sources={[draft]} defaultMassMg={draft.active_mass_mg}
                  label="Active material mass (mg)"
                  description={
                    draft.active_mass_mg === null
                      ? "No source value detected"
                      : `Source value: ${draft.active_mass_mg} mg`
                  }
                  min={0.000001}
                  decimalScale={6}
                  value={draft.active_mass_mg_override ?? ""}
                  placeholder={draft.active_mass_mg?.toString() ?? "Custom value"}
                  error={
                    draft.active_material_selection !== "custom" &&
                    !(draft.active_mass_mg_override ?? draft.active_mass_mg)
                      ? "Enter a mass to calculate nominal capacity"
                      : undefined
                  }
                  onChange={(value) =>
                    {
                      const mass = value === "" ? null : Number(value);
                      const specificCapacity =
                        draft.active_material_specific_capacity_mah_g;
                      onChange(active, {
                        ...draft,
                        active_mass_mg_override: mass,
                        nominal_capacity_mah_override:
                          draft.active_material_selection !== "custom" &&
                          specificCapacity
                            ? nominalCapacityFromMass(
                                mass ?? draft.active_mass_mg,
                                specificCapacity
                              )
                            : draft.nominal_capacity_mah_override,
                      });
                    }
                  }
                />
                <Select
                  label="Active material"
                  description="Preset specific capacity is used with the active material mass"
                  data={materialPresetData}
                  value={draft.active_material_selection}
                  searchable
                  onChange={(selection) => {
                    const nextSelection = selection ?? "custom";
                    if (nextSelection === "custom") {
                      onChange(active, {
                        ...draft,
                        active_material_selection: "custom",
                        active_material_preset_id: null,
                        active_material_name: null,
                        active_material_specific_capacity_mah_g: null,
                      });
                      return;
                    }
                    const preset = materialPresetsQuery.data?.presets.find(
                      (item) => item.id === nextSelection
                    );
                    if (!preset) return;
                    const mass = draft.active_mass_mg_override ?? draft.active_mass_mg;
                    onChange(active, {
                      ...draft,
                      active_material_selection: preset.id,
                      active_material_preset_id: preset.id,
                      active_material_name: preset.name,
                      active_material_specific_capacity_mah_g:
                        preset.specific_capacity_mah_g,
                      nominal_capacity_mah_override:
                        nominalCapacityFromMass(
                          mass,
                          preset.specific_capacity_mah_g
                        ),
                    });
                  }}
                />
              </Box>
              <AddScientificPresetButton kind="material" disabled={save.isPending} onCreated={(preset) => {
                const mass = draft.active_mass_mg_override ?? draft.active_mass_mg;
                onChange(active, { ...draft, active_material_selection: preset.id,
                  active_material_preset_id: preset.id, active_material_name: preset.name,
                  active_material_specific_capacity_mah_g: preset.specific_capacity_mah_g,
                  nominal_capacity_mah_override: nominalCapacityFromMass(mass, preset.specific_capacity_mah_g) });
              }} />
              <NumberInput
                  label="Nominal capacity (mAh)"
                  description={
                    draft.active_material_selection === "custom"
                      ? draft.nominal_capacity_mah === null
                        ? "Custom value; no source value detected"
                        : `Custom value; source: ${draft.nominal_capacity_mah} mAh`
                      : "Calculated from active material mass × preset specific capacity"
                  }
                  min={0.000001}
                  decimalScale={6}
                  value={draft.nominal_capacity_mah_override ?? ""}
                  placeholder={draft.nominal_capacity_mah?.toString() ?? "Custom value"}
                  disabled={draft.active_material_selection !== "custom"}
                  onChange={(value) =>
                    onChange(active, {
                      ...draft,
                      nominal_capacity_mah_override:
                        value === "" ? null : Number(value),
                    })
                  }
                />
              <Box style={{ ...IMPORT_FIELD_PAIR_STYLE, alignItems: "end" }}>
                <Select
                  label="Electrode-area preset"
                  data={[{ value: "custom", label: "Custom" }, ...areaPresetData]}
                  value={draft.electrode_area_selection}
                  searchable
                  onChange={(presetId) => {
                    if (!presetId || presetId === "custom") {
                      onChange(active, {
                        ...draft,
                        electrode_area_selection: "custom",
                        electrode_area_preset_id: null,
                        electrode_area_preset_name: null,
                      });
                      return;
                    }
                    const preset = areaPresetsQuery.data?.presets.find(
                      (item) => item.id === presetId
                    );
                    if (preset) {
                      onChange(active, {
                        ...draft,
                        electrode_area_selection: preset.id,
                        electrode_area_preset_id: preset.id,
                        electrode_area_preset_name: preset.name,
                        electrode_area_cm2_override: preset.area_cm2,
                      });
                    }
                  }}
                />
                <NumberInput
                  label="Electrode area (cm²)"
                  description="Used for current-density calculations"
                  min={0.000001}
                  decimalScale={6}
                  value={draft.electrode_area_cm2_override ?? ""}
                  placeholder="Custom value"
                  disabled={draft.electrode_area_selection !== "custom"}
                  onChange={(value) =>
                    onChange(active, {
                      ...draft,
                      electrode_area_cm2_override:
                        value === "" ? null : Number(value),
                    })
                  }
                />
              </Box>
              <AddScientificPresetButton kind="area" disabled={save.isPending} onCreated={(preset) => onChange(active, {
                ...draft, electrode_area_selection: preset.id, electrode_area_preset_id: preset.id,
                electrode_area_preset_name: preset.name, electrode_area_cm2_override: preset.area_cm2,
              })} />

              {draft.import_match && !(draft.import_match.kind === "exact_duplicate" && draft.import_match.registered) && !(draft.import_match.kind === "possible_update" && (batchDuplicates.has(draft.staged_name) || nameConflicts.byStagedName.has(draft.staged_name))) && (
                <Alert
                  color={draft.import_match.kind === "possible_update" ? "gray" : "orange"}
                  icon={draft.import_match.kind === "possible_update" ? <IconInfoCircle size={16} /> : <IconAlertTriangle size={16} />}
                >
                  {draft.import_match.kind === "exact_duplicate" ? (
                    <>
                      This file has the same checksum as{" "}
                      <strong>{draft.import_match.cell_name || draft.import_match.filename}</strong>
                      {" and already exists in the file index, but it is not registered to an active cell. Import can reuse it."}
                    </>
                  ) : (
                    <>
                      This file has a new checksum, but its name or path resembles{" "}
                      <strong>{draft.import_match.cell_name || draft.import_match.filename}</strong>{" "}
                      by {draft.import_match.matched_on.join(", ")}. Review the match before importing; this import will create a separate cell and will not replace the existing file.
                    </>
                  )}
                </Alert>
              )}

              <Divider label="File metadata" labelPosition="left" />
              <Button
                variant="subtle"
                size="xs"
                leftSection={
                  metadataOpen ? <IconChevronDown size={14} /> : <IconChevronRight size={14} />
                }
                onClick={() => setMetadataOpen((current) => !current)}
              >
                {metadataOpen ? "Hide metadata" : `Show metadata (${metadataRows.length})`}
              </Button>
              <ImportInfoHint label="Metadata detected in the source file is read-only in this import step." />
              <Collapse in={metadataOpen}>
                <Stack gap="xs">
                  {metadataRows.length > 0 ? (
                    <Table withTableBorder>
                      <Table.Thead>
                        <Table.Tr>
                          <Table.Th w="38%">Field</Table.Th>
                          <Table.Th>Value</Table.Th>
                        </Table.Tr>
                      </Table.Thead>
                      <Table.Tbody>
                        {metadataRows.map(([key, value]) => (
                          <Table.Tr key={key}>
                            <Table.Td>
                              <Text size="xs" c="dimmed">
                                {key}
                              </Text>
                            </Table.Td>
                            <Table.Td>
                              <Text size="xs">{value}</Text>
                            </Table.Td>
                          </Table.Tr>
                        ))}
                      </Table.Tbody>
                    </Table>
                  ) : (
                    <Alert color="gray">No metadata fields were detected.</Alert>
                  )}
                </Stack>
              </Collapse>
            </Stack>
            </ScrollArea>
            </Paper>
            <Paper
              withBorder
              p="xs"
              w={450}
              style={{ flex: "0 1 450px", minWidth: 320, display: "flex", flexDirection: "column", minHeight: 0 }}
            >
              <Stack gap="xs" style={{ minHeight: 0, flex: 1 }}>
                <div>
                  <Text size="sm" fw={700} truncate title={draft.filename}>{draft.cell_name || draft.filename}</Text>
                  <Group justify="space-between" gap="xs" wrap="nowrap">
                    <Tooltip label={draft.source_path ?? draft.staged_name} multiline w={480} withArrow>
                      <Text size="xs" c="dimmed" truncate title={draft.source_path ?? draft.staged_name}>
                        {draft.source_path ?? draft.staged_name}
                      </Text>
                    </Tooltip>
                    <Text size="xs" c="dimmed" style={{ flex: "none" }}>{formatBytes(draft.size)} · .{draft.ext}</Text>
                  </Group>
                </div>
                <Box style={{ minHeight: 0, overflowY: "auto", scrollbarGutter: "stable", flex: 1 }}>
                  <ImportSourcePreview
                    source={draft}
                    activeMassMgOverride={draft.active_mass_mg_override}
                    plotHeight={392}
                    stablePlotHeight
                  />
                </Box>
              </Stack>
            </Paper>
            </Group>
            </Stack>
            )}
          </Stack>
          </fieldset>
        )}
      </ImportModalShell>

      <Modal
        opened={rawOpen}
        onClose={() => setRawOpen(false)}
        title={draft ? `Raw cycling data: ${draft.filename}` : "Raw cycling data"}
        size="95rem"
      >
        <Stack gap="sm">
          <Group justify="space-between">
            <Text size="sm" c="dimmed">
              {rawData
                ? `Rows ${rawRangeStart}-${rawRangeEnd} of ${rawData.total_rows} · ${rawData.columns.length} columns`
                : "Loading parsed cycling rows from the original file."}
            </Text>
            <Group gap="xs">
              <Button
                variant="default"
                size="xs"
                disabled={!rawData || rawData.offset <= 0 || rawLoading}
                onClick={() => rawData && loadRawData(Math.max(0, rawData.offset - rawData.limit))}
              >
                Previous
              </Button>
              <Button
                variant="default"
                size="xs"
                disabled={
                  !rawData ||
                  rawLoading ||
                  rawData.offset + rawData.limit >= rawData.total_rows
                }
                onClick={() => rawData && loadRawData(rawData.offset + rawData.limit)}
              >
                Next
              </Button>
            </Group>
          </Group>

          {rawLoading && !rawData ? (
            <Paper withBorder h={420}>
              <Center h="100%">
                <Stack align="center" gap="xs">
                  <Loader />
                  <Text size="sm" c="dimmed">
                    Loading raw data table
                  </Text>
                </Stack>
              </Center>
            </Paper>
          ) : rawError ? (
            <Alert color="red">{rawError}</Alert>
          ) : rawData ? (
            <Paper withBorder>
              <ScrollArea h={520} type="auto">
                <Table withColumnBorders striped highlightOnHover fz="xs">
                  <Table.Thead>
                    <Table.Tr>
                      {rawData.columns.map((column) => (
                        <Table.Th key={column} style={{ whiteSpace: "nowrap" }}>
                          {column}
                        </Table.Th>
                      ))}
                    </Table.Tr>
                  </Table.Thead>
                  <Table.Tbody>
                    {rawData.rows.map((row, rowIndex) => (
                      <Table.Tr key={`${rawData.offset}-${rowIndex}`}>
                        {rawData.columns.map((column) => (
                          <Table.Td key={column} style={{ whiteSpace: "nowrap" }}>
                            {row[column] === null || row[column] === undefined
                              ? ""
                              : String(row[column])}
                          </Table.Td>
                        ))}
                      </Table.Tr>
                    ))}
                  </Table.Tbody>
                </Table>
              </ScrollArea>
            </Paper>
          ) : null}
        </Stack>
      </Modal>

      <FolderTrackingSettingsModal
        opened={folderTrackingSettingsOpen}
        config={folderWatch}
        selectedSourcePaths={drafts.map((draft) => draft.source_path)}
        onClose={() => setFolderTrackingSettingsOpen(false)}
        onSave={(next) => {
          setFolderWatch(next);
          setFolderTrackingSettingsOpen(false);
        }}
      />
    </>
  );
}

function isAbortError(error: unknown): boolean {
  return error instanceof Error && error.name === "AbortError";
}

function buildKnownSizesMap(candidates: readonly FolderImportCandidate[]): Record<string, number> {
  const sizes: Record<string, number> = {};
  for (const candidate of candidates) {
    if (candidate.path && typeof candidate.size === "number" && candidate.size >= 0) {
      sizes[candidate.path] = candidate.size;
    }
  }
  return sizes;
}

function filterKnownSizesForGroup(
  paths: readonly string[],
  knownSizes?: Record<string, number>,
): Record<string, number> | undefined {
  if (!knownSizes) return undefined;
  const filtered: Record<string, number> = {};
  let hasEntry = false;
  for (const path of paths) {
    const size = knownSizes[path];
    if (typeof size === "number" && size >= 0) {
      filtered[path] = size;
      hasEntry = true;
    }
  }
  return hasEntry ? filtered : undefined;
}

function useImportRequestControl(
  onClearProgress: () => void,
  onSetProgressToken: (token: string | null) => void,
) {
  const abortControllerRef = useRef<AbortController | null>(null);
  const cancelTokenRef = useRef<string | null>(null);
  // Spec 129.2 B: the files an inspection read when it also left some out.
  const keptInspectionRef = useRef<ImportPreview[]>([]);
  const keepInspection = useCallback((files: readonly ImportPreview[]) => {
    keptInspectionRef.current = [...files];
  }, []);
  const forgetInspection = useCallback(() => {
    keptInspectionRef.current = [];
  }, []);

  const beginRequest = useCallback((token: string) => {
    abortControllerRef.current?.abort();
    const controller = new AbortController();
    abortControllerRef.current = controller;
    cancelTokenRef.current = token;
    return controller;
  }, []);

  const updateCancelToken = useCallback((controller: AbortController, token: string) => {
    if (abortControllerRef.current === controller) {
      cancelTokenRef.current = token;
    }
  }, []);

  const clearRequest = useCallback((controller?: AbortController) => {
    if (!controller || abortControllerRef.current === controller) {
      abortControllerRef.current = null;
      cancelTokenRef.current = null;
    }
  }, []);

  const cancelActive = useCallback(() => {
    const controller = abortControllerRef.current;
    const token = cancelTokenRef.current;
    abortControllerRef.current = null;
    cancelTokenRef.current = null;
    controller?.abort();
    if (token) {
      void post(`/api/background-jobs/by-token/${encodeURIComponent(token)}/cancel`).catch(() => {});
    }
    onClearProgress();
  }, [onClearProgress]);

  const runInspect = useCallback(({
    paths,
    append,
    jobToken,
    readModes = {},
    knownSizes,
    reuse = false,
    allowOnlineOnlyPaths = [],
  }: {
    paths: string[];
    append: boolean;
    jobToken: string;
    readModes?: MprReadModes;
    knownSizes?: Record<string, number>;
    /** Use the files kept from the previous inspection instead of reading them again. */
    reuse?: boolean;
    /**
     * Review round 2 (L3) / round 7 (L1): the online-only files of this request
     * the user agreed to download; any other online-only file is refused.
     */
    allowOnlineOnlyPaths?: readonly string[];
  }) => {
    const { reused, toInspect } = reuse
      ? reuseImportInspection(paths, keptInspectionRef.current)
      : { reused: [] as ImportPreview[], toInspect: paths };
    if (toInspect.length === 0) {
      return Promise.resolve({ result: { files: reused, failures: [] } as ImportInspectResult, append });
    }
    const controller = beginRequest(jobToken);
    return inspectPathsWithReadModes(toInspect, readModes, (group, read_mode) => {
      if (controller.signal.aborted) {
        return Promise.reject(new DOMException("Import inspection cancelled", "AbortError"));
      }
      const groupToken = `${jobToken}-${read_mode}`;
      onSetProgressToken(groupToken);
      updateCancelToken(controller, groupToken);
      return post<ImportInspectResult>(
        "/api/imports/inspect-paths",
        {
          paths: group,
          job_token: groupToken,
          read_mode,
          known_sizes: filterKnownSizesForGroup(group, knownSizes),
          // The import's registration reuses network inspection copies.
          keep_copies: true,
          // Spec 131 E / review rounds 2 (L3) and 7 (L1): only the files the user agreed to.
          allow_online_only_paths: allowOnlineOnlyPaths.filter((path) => group.includes(path)),
        },
        { signal: controller.signal },
      );
    })
      .then((result) => ({
        result: reused.length ? { ...result, files: orderInspectedFiles(paths, [...reused, ...result.files]) } : result,
        append,
      }))
      .finally(() => clearRequest(controller));
  }, [beginRequest, clearRequest, onSetProgressToken, updateCancelToken]);

  const runList = useCallback(({
    filePaths,
    folderPaths,
    reviewedFiles = [],
    append,
    jobToken,
    readModes = {},
  }: {
    readModes?: MprReadModes;
    filePaths: string[];
    folderPaths: string[];
    reviewedFiles?: ImportFolderFile[];
    append: boolean;
    jobToken: string;
  }) => {
    const controller = beginRequest(jobToken);
    const fromFolders = folderPaths.length > 0 || reviewedFiles.length > 0;
    const origins = new Map(reviewedFiles.map(file => [importSourcePathKey(file.path!), file]));
    return post<ImportFolderSelectionResult>(
      "/api/imports/list-sources",
      {
        file_paths: filePaths,
        folder_paths: folderPaths,
        job_token: jobToken,
        screen_sources: fromFolders,
        // Spec 129.1 B: what the Review panel's walk found seconds ago; the
        // backend does not look those files up again over the network.
        known_files: reviewedFiles.flatMap(file => file.path
          ? [{ path: file.path, size: file.size, online_only: Boolean(file.online_only) }]
          : []),
      },
      { signal: controller.signal },
    )
      .then(result => ({
        result: { ...result, files: result.files.map(file => {
          const original = file.path && origins.get(importSourcePathKey(file.path));
          return original ? { ...file, selection_root: original.selection_root, relative_path: original.relative_path } : file;
        }) },
        append, fromFolders, readModes,
      }))
      .finally(() => clearRequest(controller));
  }, [beginRequest, clearRequest]);

  return {
    cancelActive,
    forgetInspection,
    keepInspection,
    runInspect,
    runList,
  };
}

export function ImportCellsLauncher({
  targetFolderId,
  onSaved,
  children,
}: {
  targetFolderId: number | null;
  onSaved?: () => void | Promise<void>;
  children: (state: {
    open: () => void;
    openIndexedSearch: () => void;
    loading: boolean;
    selectedCount: number;
  }) => ReactNode;
}) {
  const [drafts, setDrafts] = useState<ImportDraft[]>([]);
  const [active, setActive] = useState(0);
  const [modalOpen, setModalOpen] = useState(false);
  const [sourcePickerOpen, setSourcePickerOpen] = useState(false);
  const [sourcePickerKey, setSourcePickerKey] = useState(0);
  const [sourcePickerScope, setSourcePickerScope] = useState<"folder" | "indexed">("folder");
  const [sourceSelection, setSourceSelection] = useState<ImportSourceSelection | null>(null);
  const [sourceAppend, setSourceAppend] = useState(false);
  const [folderModalOpen, setFolderModalOpen] = useState(false);
  const [folderReviewRequired, setFolderReviewRequired] = useState(false);
  const [noImportableCounts, setNoImportableCounts] = useState<{ registered: number | null; rejected: number | null } | null>(null);
  const [folderRootName, setFolderRootName] = useState("Selected folder");
  const [folderCandidates, setFolderCandidates] = useState<FolderImportCandidate[]>([]);
  const [folderSelectedPaths, setFolderSelectedPaths] = useState<string[] | null>(null);
  const [folderSkipped, setFolderSkipped] = useState<ImportSkippedSummary | null>(null);
  const [inspectionFailures, setInspectionFailures] = useState<ImportInspectionFailure[]>([]);
  const [progressStage, setProgressStage] = useState<ImportProgressStage | null>(null);
  const [progressToken, setProgressToken] = useState<string | null>(null);
  const [blockingInspectionSeconds, setBlockingInspectionSeconds] = useState(0);
  const inspectionStartedAt = useRef<number | null>(null);
  const progressQuery = useImportJobProgress(progressToken, Boolean(progressStage));
  const previewLoader = useImportPreviewLoader(setDrafts);
  const clearProgress = useCallback(() => {
    setProgressStage(null);
    setProgressToken(null);
  }, []);
  const requestControl = useImportRequestControl(clearProgress, setProgressToken);

  const closeImportSession = () => {
    previewLoader.cancel();
    setModalOpen(false);
    setDrafts([]);
    setActive(0);
    setInspectionFailures([]);
    setFolderReviewRequired(false);
  };

  const hydrateInspection = (result: ImportInspectResult, append: boolean) => {
    const added = appendUniqueDrafts(append ? drafts : [], result.files);
    if (append && added.length === 0) {
      notifications.show({ message: "Those files are already loaded in this import.", color: "gray" });
      return;
    }
    setDrafts((current) => (append ? [...current, ...added] : added));
    if (!append) setActive(0);
    setModalOpen(added.length > 0 || (append && drafts.length > 0));
  };

  const onlineOnlyGate = useOnlineOnlyImportGate();
  const inspectPaths = useMutation({
    mutationFn: requestControl.runInspect,
    onSuccess: ({ result, append }, variables) => {
      // Review round 2 (L3): files the listing thought local but that are
      // online only were refused, not downloaded. Ask (Spec 129), then read
      // them with permission; the files already read are reused.
      const refused = onlineOnlyRefusals(result.failures, variables.allowOnlineOnlyPaths);
      if (refused) {
        requestControl.keepInspection(result.files);
        setProgressStage(null);
        setProgressToken(null);
        void onlineOnlyGate.askAgain(refused).then((agreed) => {
          if (!agreed) {
            finishInspection(result, append);
            return;
          }
          const jobToken = newImportJobToken();
          setProgressStage("inspect");
          setProgressToken(jobToken);
          inspectPaths.mutate({
            ...variables, jobToken, reuse: true,
            allowOnlineOnlyPaths: withAgreedPaths(variables.allowOnlineOnlyPaths, refused.paths),
          });
        });
        return;
      }
      finishInspection(result, append);
    },
    onError: (e: Error) => {
      clearProgress();
      if (isAbortError(e)) return;
      notifications.show({ message: e.message, color: "red" });
    },
  });
  const finishInspection = (result: ImportInspectResult, append: boolean) => {
    // Keep the file picker visible throughout single-file inspection, then
    // switch directly to the review step in the same render.
    setSourcePickerOpen(false);
    setBlockingInspectionSeconds((current) => current + Math.max(
      0,
      (Date.now() - (inspectionStartedAt.current ?? Date.now())) / 1000,
    ));
    setProgressStage(null);
    setProgressToken(null);
    const accumulatedFailures = mergeImportInspectionFailures(
      inspectionFailures,
      result.failures,
    );
    setInspectionFailures(accumulatedFailures);
    const newImportableCount = countNewImportableInspectionFiles(result.files, drafts, append);
    if (folderReviewRequired && newImportableCount === 0) {
      const registered = result.files.filter(isRegisteredExactDuplicate).length;
      setNoImportableCounts({ registered: registered > 0 ? registered : null, rejected: result.failures.length });
      setFolderModalOpen(false);
      return;
    }
    if (result.failures.length > 0) {
      // Continue on the remaining files uses these results (Spec 129.2 B).
      requestControl.keepInspection(result.files);
      setFolderModalOpen(true);
    } else {
      requestControl.forgetInspection();
      setFolderModalOpen(false);
      hydrateInspection(result, append);
    }
  };

  const listSources = useMutation({
    mutationFn: requestControl.runList,
    onSuccess: ({ result, append, fromFolders, readModes }) => {
      setProgressStage(null);
      setProgressToken(null);
      const candidates = result.files;
      if (candidates.length === 0) {
        setFolderSkipped(null);
        if (fromFolders) {
          setNoImportableCounts({
            registered: result.skipped?.registered ?? null,
            rejected: result.skipped?.unsupported ?? 0,
          });
          setSourcePickerOpen(false);
        } else {
          notifications.show({ message: "No supported cycler files were found.", color: "gray" });
        }
        return;
      }
      setSourceAppend(append);
      setInspectionFailures([]);
      setFolderReviewRequired(fromFolders);
      if (!fromFolders) {
        // Spec 129 I: inspecting reads every file, so ask first, from the
        // fresh online-only flags of this listing. Cancel keeps the picker.
        void onlineOnlyGate.ask(candidates).then((allowed) => {
          if (!allowed) return;
          const jobToken = newImportJobToken();
          inspectionStartedAt.current = Date.now();
          setProgressStage("inspect");
          setProgressToken(jobToken);
          inspectPaths.mutate({
            paths: candidates.map((candidate) => candidate.path).filter((path): path is string => Boolean(path)),
            append,
            jobToken,
            readModes,
            knownSizes: buildKnownSizesMap(candidates),
            allowOnlineOnlyPaths: allowed === "download" ? listedOnlineOnlyPaths(candidates) : [],
          });
        });
        return;
      }
      setFolderRootName("Selected sources");
      setFolderCandidates(candidates);
      setFolderSelectedPaths(null);
      setFolderSkipped(result.skipped ?? null);
      setSourcePickerOpen(false);
      setFolderModalOpen(true);
    },
    onError: (e: Error) => {
      clearProgress();
      if (isAbortError(e)) return;
      notifications.show({ message: e.message, color: "red" });
    },
  });

  const cancelActiveImportWork = () => {
    requestControl.cancelActive();
    listSources.reset();
    inspectPaths.reset();
  };

  const startSourceSelection = (append: boolean) => {
    requestControl.forgetInspection();
    setNoImportableCounts(null);
    setSourceAppend(append);
    setSourceSelection(null);
    setSourcePickerKey((current) => current + 1);
    setInspectionFailures([]);
    setProgressStage(null);
    setProgressToken(null);
    if (!append) {
      setBlockingInspectionSeconds(0);
      setFolderReviewRequired(false);
    }
    setSourcePickerOpen(true);
  };

  const continueSourceSelection = (selection: ImportSourceSelection) => {
    setFolderSkipped(null);
    setSourceSelection(selection);
    const jobToken = newImportJobToken();
    setProgressStage("scan");
    setProgressToken(jobToken);
    listSources.mutate({ ...selection, append: sourceAppend, jobToken });
  };

  const confirmFolderSelection = (selected: FolderImportCandidate[]) => {
    setFolderSelectedPaths(selected.map((candidate) => candidate.path ?? ""));
    setSourceSelection((current) => ({
      filePaths: selected.map((candidate) => candidate.path).filter((path): path is string => Boolean(path)),
      folderPaths: [],
      reviewedFiles: selected.filter(file => file.selection_root?.kind === "folder"),
      readModes: current?.readModes,
      scope: current?.scope,
    }));
    const jobToken = newImportJobToken();
    inspectionStartedAt.current = Date.now();
    setProgressStage("inspect");
    setProgressToken(jobToken);
    inspectPaths.mutate({
      paths: selected.map((candidate) => candidate.path).filter(Boolean) as string[],
      append: sourceAppend,
      jobToken,
      readModes: sourceSelection?.readModes,
      knownSizes: buildKnownSizesMap(selected),
      reuse: true,
      // The folder review asked before calling this when any selected file is
      // online only (Spec 129 I); a file it thought local is not allowed.
      allowOnlineOnlyPaths: folderSelectionAgreedPaths(selected),
    });
  };

  return (
    <>
      {children({
        open: () => { setSourcePickerScope("folder"); startSourceSelection(false); },
        openIndexedSearch: () => { setSourcePickerScope("indexed"); startSourceSelection(false); },
        loading: inspectPaths.isPending || listSources.isPending,
        selectedCount: drafts.length,
      })}
      <SharedImportFilesystemPickerModal
        key={sourcePickerKey}
        opened={sourcePickerOpen}
        initialScope={sourcePickerScope}
        loading={listSources.isPending || inspectPaths.isPending}
        progress={progressStage === "scan" || progressStage === "inspect" ? (
          <ImportProgressPanel
            stage={progressStage}
            job={progressQuery.data}
            error={progressStage === "scan"
              ? listSources.isError && listSources.error instanceof Error ? listSources.error.message : null
              : inspectPaths.isError && inspectPaths.error instanceof Error ? inspectPaths.error.message : null}
          />
        ) : undefined}
        onClose={() => setSourcePickerOpen(false)}
        onCancelLoading={cancelActiveImportWork}
        initialSelection={sourceSelection}
        selectionKey={sourcePickerKey}
        onConfirm={continueSourceSelection}
        escapeBlocked={onlineOnlyGate.asking}
      />
      {onlineOnlyGate.modal}
      <FolderImportSelectionModal
        opened={folderModalOpen}
        rootName={folderRootName}
        candidates={folderCandidates}
        initialSelectedPaths={folderSelectedPaths}
        skipped={folderSkipped}
        failures={inspectionFailures}
        loading={inspectPaths.isPending}
        progress={progressStage === "inspect" ? (
          <ImportProgressPanel
            stage="inspect"
            job={progressQuery.data}
            error={inspectPaths.isError && inspectPaths.error instanceof Error ? inspectPaths.error.message : null}
          />
        ) : undefined}
        onBack={(selected) => {
          setSourceSelection((current) => ({
            filePaths: selected.map((candidate) => candidate.path).filter((path): path is string => Boolean(path)),
            folderPaths: [],
            reviewedFiles: selected.filter(file => file.selection_root?.kind === "folder"),
            readModes: current?.readModes,
            scope: current?.scope,
          }));
          setSourcePickerKey((current) => current + 1);
          setFolderModalOpen(false);
          setFolderSkipped(null);
          setInspectionFailures([]);
          setSourcePickerOpen(true);
        }}
        onClose={() => {
          setFolderModalOpen(false);
          setFolderSkipped(null);
          setInspectionFailures([]);
        }}
        onCancelLoading={cancelActiveImportWork}
        onConfirm={confirmFolderSelection}
      />
      <NoImportableSourcesModal
        opened={noImportableCounts !== null}
        registeredCount={noImportableCounts?.registered ?? null}
        rejectedCount={noImportableCounts?.rejected ?? null}
        onBack={() => {
          setNoImportableCounts(null);
          startSourceSelection(sourceAppend);
        }}
      />
      <ImportModal
        drafts={drafts}
        active={active}
        opened={modalOpen}
        targetFolderId={targetFolderId}
        blockingInspectionSeconds={blockingInspectionSeconds}
        onActive={setActive}
        onPreviewRequested={previewLoader.load}
        onChange={(index, draft) =>
          setDrafts((current) => current.map((item, i) => (i === index ? draft : item)))
        }
        onAddMoreSources={() => startSourceSelection(true)}
        onRemoveSource={(stagedName) => {
          const next = removeStagedDraft(drafts, [], active, stagedName);
          setDrafts(next.drafts);
          setActive(next.activeIndex ?? 0);
        }}
        onRestoreSources={(removed) => {
          setDrafts((current) => {
            const next = restoreStagedDrafts(current, removed, active);
            setActive(next.activeIndex);
            return next.drafts;
          });
        }}
        onRemoveSources={(stagedNames) => {
          const names = new Set(stagedNames);
          setDrafts((current) => {
            const activeName = current[active]?.staged_name;
            const next = current.filter((item) => !names.has(item.staged_name));
            setActive((currentActive) => {
              if (!next.length) return 0;
              if (activeName) {
                const preservedIndex = next.findIndex((item) => item.staged_name === activeName);
                if (preservedIndex >= 0) return preservedIndex;
              }
              return Math.min(currentActive, next.length - 1);
            });
            return next;
          });
        }}
        addingMore={inspectPaths.isPending || listSources.isPending}
        onClose={closeImportSession}
        onBack={() => {
          setModalOpen(false);
          setInspectionFailures([]);
          if (folderReviewRequired) setFolderModalOpen(true);
          else {
            setSourcePickerKey((current) => current + 1);
            setSourcePickerOpen(true);
          }
        }}
        onSaved={async () => {
          closeImportSession();
          await onSaved?.();
        }}
      />
    </>
  );
}

export function InboxPage() {
  const [searchParams] = useSearchParams();
  const [drafts, setDrafts] = useState<ImportDraft[]>([]);
  const [active, setActive] = useState(0);
  const [modalOpen, setModalOpen] = useState(false);
  const [sourcePickerOpen, setSourcePickerOpen] = useState(false);
  const [sourcePickerKey, setSourcePickerKey] = useState(0);
  const [sourceSelection, setSourceSelection] = useState<ImportSourceSelection | null>(null);
  const [sourceAppend, setSourceAppend] = useState(false);
  const [folderModalOpen, setFolderModalOpen] = useState(false);
  const [folderReviewRequired, setFolderReviewRequired] = useState(false);
  const [noImportableCounts, setNoImportableCounts] = useState<{ registered: number | null; rejected: number | null } | null>(null);
  const [folderRootName, setFolderRootName] = useState("Selected folder");
  const [folderCandidates, setFolderCandidates] = useState<FolderImportCandidate[]>([]);
  const [folderSelectedPaths, setFolderSelectedPaths] = useState<string[] | null>(null);
  const [folderSkipped, setFolderSkipped] = useState<ImportSkippedSummary | null>(null);
  const [inspectionFailures, setInspectionFailures] = useState<ImportInspectionFailure[]>([]);
  const [progressStage, setProgressStage] = useState<ImportProgressStage | null>(null);
  const [progressToken, setProgressToken] = useState<string | null>(null);
  const [blockingInspectionSeconds, setBlockingInspectionSeconds] = useState(0);
  const inspectionStartedAt = useRef<number | null>(null);
  const progressQuery = useImportJobProgress(progressToken, Boolean(progressStage));
  const targetFolderId = searchParams.get("folder_id") ? Number(searchParams.get("folder_id")) : null;
  const treeQuery = useQuery({
    queryKey: ["tree"],
    queryFn: () => get<Tree>("/api/tree"),
    enabled: targetFolderId !== null,
  });

  const selectedCount = drafts.length;
  const detectedFields = useMemo(
    () => Array.from(new Set(drafts.flatMap((draft) => Object.keys(draft.metadata)))),
    [drafts]
  );
  const targetFolderName = findFolderName(treeQuery.data?.folders ?? [], targetFolderId);
  const previewLoader = useImportPreviewLoader(setDrafts);
  const clearProgress = useCallback(() => {
    setProgressStage(null);
    setProgressToken(null);
  }, []);
  const requestControl = useImportRequestControl(clearProgress, setProgressToken);

  const closeImportSession = () => {
    previewLoader.cancel();
    setModalOpen(false);
    setDrafts([]);
    setActive(0);
    setInspectionFailures([]);
    setFolderReviewRequired(false);
  };

  const hydrateInspection = (result: ImportInspectResult, append: boolean) => {
    const added = appendUniqueDrafts(append ? drafts : [], result.files);
    if (append && added.length === 0) {
      notifications.show({ message: "Those files are already loaded in this import.", color: "gray" });
      return;
    }
    setDrafts((current) => (append ? [...current, ...added] : added));
    if (!append) setActive(0);
    setModalOpen(added.length > 0 || (append && drafts.length > 0));
  };

  const onlineOnlyGate = useOnlineOnlyImportGate();
  const inspectPaths = useMutation({
    mutationFn: requestControl.runInspect,
    onSuccess: ({ result, append }, variables) => {
      // Review round 2 (L3): files the listing thought local but that are
      // online only were refused, not downloaded. Ask (Spec 129), then read
      // them with permission; the files already read are reused.
      const refused = onlineOnlyRefusals(result.failures, variables.allowOnlineOnlyPaths);
      if (refused) {
        requestControl.keepInspection(result.files);
        setProgressStage(null);
        setProgressToken(null);
        void onlineOnlyGate.askAgain(refused).then((agreed) => {
          if (!agreed) {
            finishInspection(result, append);
            return;
          }
          const jobToken = newImportJobToken();
          setProgressStage("inspect");
          setProgressToken(jobToken);
          inspectPaths.mutate({
            ...variables, jobToken, reuse: true,
            allowOnlineOnlyPaths: withAgreedPaths(variables.allowOnlineOnlyPaths, refused.paths),
          });
        });
        return;
      }
      finishInspection(result, append);
    },
    onError: (e: Error) => {
      clearProgress();
      if (isAbortError(e)) return;
      notifications.show({ message: e.message, color: "red" });
    },
  });
  const finishInspection = (result: ImportInspectResult, append: boolean) => {
    setSourcePickerOpen(false);
    setBlockingInspectionSeconds((current) => current + Math.max(
      0,
      (Date.now() - (inspectionStartedAt.current ?? Date.now())) / 1000,
    ));
    setProgressStage(null);
    setProgressToken(null);
    const accumulatedFailures = mergeImportInspectionFailures(
      inspectionFailures,
      result.failures,
    );
    setInspectionFailures(accumulatedFailures);
    const newImportableCount = countNewImportableInspectionFiles(result.files, drafts, append);
    if (folderReviewRequired && newImportableCount === 0) {
      const registered = result.files.filter(isRegisteredExactDuplicate).length;
      setNoImportableCounts({ registered: registered > 0 ? registered : null, rejected: result.failures.length });
      setFolderModalOpen(false);
      return;
    }
    if (result.failures.length > 0) {
      // Continue on the remaining files uses these results (Spec 129.2 B).
      requestControl.keepInspection(result.files);
      setFolderModalOpen(true);
    } else {
      requestControl.forgetInspection();
      setFolderModalOpen(false);
      hydrateInspection(result, append);
    }
  };

  const listSources = useMutation({
    mutationFn: requestControl.runList,
    onSuccess: ({ result, append, fromFolders, readModes }) => {
      setProgressStage(null);
      setProgressToken(null);
      const candidates = result.files;
      if (candidates.length === 0) {
        setFolderSkipped(null);
        if (fromFolders) {
          setNoImportableCounts({
            registered: result.skipped?.registered ?? null,
            rejected: result.skipped?.unsupported ?? 0,
          });
          setSourcePickerOpen(false);
        } else {
          notifications.show({ message: "No supported cycler files were found.", color: "gray" });
        }
        return;
      }
      setSourceAppend(append);
      setInspectionFailures([]);
      setFolderReviewRequired(fromFolders);
      if (!fromFolders) {
        // Spec 129 I: inspecting reads every file, so ask first, from the
        // fresh online-only flags of this listing. Cancel keeps the picker.
        void onlineOnlyGate.ask(candidates).then((allowed) => {
          if (!allowed) return;
          const jobToken = newImportJobToken();
          inspectionStartedAt.current = Date.now();
          setProgressStage("inspect");
          setProgressToken(jobToken);
          inspectPaths.mutate({
            paths: candidates.map((candidate) => candidate.path).filter((path): path is string => Boolean(path)),
            append,
            jobToken,
            readModes,
            knownSizes: buildKnownSizesMap(candidates),
            allowOnlineOnlyPaths: allowed === "download" ? listedOnlineOnlyPaths(candidates) : [],
          });
        });
        return;
      }
      setFolderRootName("Selected sources");
      setFolderCandidates(candidates);
      setFolderSelectedPaths(null);
      setFolderSkipped(result.skipped ?? null);
      setSourcePickerOpen(false);
      setFolderModalOpen(true);
    },
    onError: (e: Error) => {
      clearProgress();
      if (isAbortError(e)) return;
      notifications.show({ message: e.message, color: "red" });
    },
  });

  const cancelActiveImportWork = () => {
    requestControl.cancelActive();
    listSources.reset();
    inspectPaths.reset();
  };

  const startSourceSelection = (append: boolean) => {
    requestControl.forgetInspection();
    setNoImportableCounts(null);
    setSourceAppend(append);
    setSourceSelection(null);
    setSourcePickerKey((current) => current + 1);
    setInspectionFailures([]);
    setProgressStage(null);
    setProgressToken(null);
    if (!append) {
      setBlockingInspectionSeconds(0);
      setFolderReviewRequired(false);
    }
    setSourcePickerOpen(true);
  };

  const continueSourceSelection = (selection: ImportSourceSelection) => {
    setFolderSkipped(null);
    setSourceSelection(selection);
    const jobToken = newImportJobToken();
    setProgressStage("scan");
    setProgressToken(jobToken);
    listSources.mutate({ ...selection, append: sourceAppend, jobToken });
  };

  const confirmFolderSelection = (selected: FolderImportCandidate[]) => {
    setFolderSelectedPaths(selected.map((candidate) => candidate.path ?? ""));
    setSourceSelection((current) => ({
      filePaths: selected.map((candidate) => candidate.path).filter((path): path is string => Boolean(path)),
      folderPaths: [],
      reviewedFiles: selected.filter(file => file.selection_root?.kind === "folder"),
      readModes: current?.readModes,
      scope: current?.scope,
    }));
    const jobToken = newImportJobToken();
    inspectionStartedAt.current = Date.now();
    setProgressStage("inspect");
    setProgressToken(jobToken);
    inspectPaths.mutate({
      paths: selected.map((candidate) => candidate.path).filter(Boolean) as string[],
      append: sourceAppend,
      jobToken,
      readModes: sourceSelection?.readModes,
      knownSizes: buildKnownSizesMap(selected),
      reuse: true,
      // The folder review asked before calling this when any selected file is
      // online only (Spec 129 I); a file it thought local is not allowed.
      allowOnlineOnlyPaths: folderSelectionAgreedPaths(selected),
    });
  };

  return (
    <Stack>
      <Group justify="space-between" align="end">
        <div>
          <Title order={3}>Import</Title>
          <Text size="sm" c="dimmed">
            Load Neware (.nda, .ndax, structured .xlsx), BioLogic GCPL, CP, OCV and MB (.mpr), or Maccor record exports (.txt, .csv, structured .xlsx) and binary channel files (.001–.999), then choose separate or continued-cell import. CP/OCV voltage curves can be plotted even when a complete charge/discharge cycle is not present. MB impedance operations are excluded.
          </Text>
        </div>
        <Button
          leftSection={<IconUpload size={16} />}
          loading={inspectPaths.isPending || listSources.isPending}
          onClick={() => startSourceSelection(false)}
        >
          Load cells
        </Button>
      </Group>

      <SharedImportFilesystemPickerModal
        key={sourcePickerKey}
        opened={sourcePickerOpen}
        loading={listSources.isPending || inspectPaths.isPending}
        progress={progressStage === "scan" || progressStage === "inspect" ? (
          <ImportProgressPanel
            stage={progressStage}
            job={progressQuery.data}
            error={progressStage === "scan"
              ? listSources.isError && listSources.error instanceof Error ? listSources.error.message : null
              : inspectPaths.isError && inspectPaths.error instanceof Error ? inspectPaths.error.message : null}
          />
        ) : undefined}
        onClose={() => setSourcePickerOpen(false)}
        onCancelLoading={cancelActiveImportWork}
        initialSelection={sourceSelection}
        selectionKey={sourcePickerKey}
        onConfirm={continueSourceSelection}
        escapeBlocked={onlineOnlyGate.asking}
      />
      {onlineOnlyGate.modal}
      <FolderImportSelectionModal
        opened={folderModalOpen}
        rootName={folderRootName}
        candidates={folderCandidates}
        initialSelectedPaths={folderSelectedPaths}
        skipped={folderSkipped}
        failures={inspectionFailures}
        loading={inspectPaths.isPending}
        progress={progressStage === "inspect" ? (
          <ImportProgressPanel
            stage="inspect"
            job={progressQuery.data}
            error={inspectPaths.isError && inspectPaths.error instanceof Error ? inspectPaths.error.message : null}
          />
        ) : undefined}
        onBack={(selected) => {
          setSourceSelection((current) => ({
            filePaths: selected.map((candidate) => candidate.path).filter((path): path is string => Boolean(path)),
            folderPaths: [],
            reviewedFiles: selected.filter(file => file.selection_root?.kind === "folder"),
            readModes: current?.readModes,
            scope: current?.scope,
          }));
          setSourcePickerKey((current) => current + 1);
          setFolderModalOpen(false);
          setFolderSkipped(null);
          setInspectionFailures([]);
          setSourcePickerOpen(true);
        }}
        onClose={() => {
          setFolderModalOpen(false);
          setFolderSkipped(null);
          setInspectionFailures([]);
        }}
        onCancelLoading={cancelActiveImportWork}
        onConfirm={confirmFolderSelection}
      />
      <NoImportableSourcesModal
        opened={noImportableCounts !== null}
        registeredCount={noImportableCounts?.registered ?? null}
        rejectedCount={noImportableCounts?.rejected ?? null}
        onBack={() => {
          setNoImportableCounts(null);
          startSourceSelection(sourceAppend);
        }}
      />

      {targetFolderId !== null && (
        <Alert color="var(--mantine-primary-color-6)">
          Import target: {targetFolderName ?? `folder #${targetFolderId}`}. Imported cells will be
          filed in this folder.
        </Alert>
      )}

      <Paper withBorder p="lg">
        <Group gap="lg" align="start">
          <IconFileImport size={34} color="var(--mantine-primary-color-6)" />
          <Stack gap={6}>
            <Text fw={700}>Start from cycler sources</Text>
            <Text size="sm" c="dimmed" maw={720}>
              Select a single file or a batch. The next step lets you review detected metadata and
              choose whether the sources become separate cells or one ordered continued cell.
            </Text>
            {selectedCount > 0 && (
              <Text size="xs" c="dimmed">
                Last loaded batch: {selectedCount} file{selectedCount === 1 ? "" : "s"}
                {detectedFields.length ? ` · metadata: ${detectedFields.join(", ")}` : ""}
              </Text>
            )}
          </Stack>
        </Group>
      </Paper>

      <ImportModal
        drafts={drafts}
        active={active}
        opened={modalOpen}
        targetFolderId={targetFolderId}
        blockingInspectionSeconds={blockingInspectionSeconds}
        onActive={setActive}
        onPreviewRequested={previewLoader.load}
        onChange={(index, draft) =>
          setDrafts((current) => current.map((item, i) => (i === index ? draft : item)))
        }
        onAddMoreSources={() => startSourceSelection(true)}
        onRemoveSource={(stagedName) => {
          const next = removeStagedDraft(drafts, [], active, stagedName);
          setDrafts(next.drafts);
          setActive(next.activeIndex ?? 0);
        }}
        onRestoreSources={(removed) => {
          setDrafts((current) => {
            const next = restoreStagedDrafts(current, removed, active);
            setActive(next.activeIndex);
            return next.drafts;
          });
        }}
        onRemoveSources={(stagedNames) => {
          const names = new Set(stagedNames);
          setDrafts((current) => {
            const activeName = current[active]?.staged_name;
            const next = current.filter((item) => !names.has(item.staged_name));
            setActive((currentActive) => {
              if (!next.length) return 0;
              if (activeName) {
                const preservedIndex = next.findIndex((item) => item.staged_name === activeName);
                if (preservedIndex >= 0) return preservedIndex;
              }
              return Math.min(currentActive, next.length - 1);
            });
            return next;
          });
        }}
        addingMore={inspectPaths.isPending || listSources.isPending}
        onClose={closeImportSession}
        onBack={() => {
          setModalOpen(false);
          setInspectionFailures([]);
          if (folderReviewRequired) setFolderModalOpen(true);
          else {
            setSourcePickerKey((current) => current + 1);
            setSourcePickerOpen(true);
          }
        }}
        onSaved={() => {
          closeImportSession();
        }}
      />
    </Stack>
  );
}
