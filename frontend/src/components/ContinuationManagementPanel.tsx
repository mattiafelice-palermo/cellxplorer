import { inspectPathsWithReadModes } from "../mprReadMode";
import {
  Alert,
  Badge,
  Button,
  Group,
  Modal,
  Stack,
  Text,
} from "@mantine/core";
import { notifications } from "@mantine/notifications";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { IconAlertTriangle, IconArrowUp, IconDeviceFloppy, IconPlus, IconStack2, IconTrash } from "@tabler/icons-react";
import { useNavigate } from "react-router-dom";
import { useEffect, useMemo, useRef, useState } from "react";

import {
  ApiError,
  CellSource,
  CellDetail,
  ContinuationInspectResult,
  ContinuationInspectSource,
  ImportFolderSelectionResult,
  ImportInspectResult,
  ImportPreview,
  ImportFolderWatchDraft,
  CellFolderWatchResponse,
  getCellFolderWatch,
  updateCellFolderWatch,
  retryCellFolderWatchCandidate,
  ignoreCellFolderWatchCandidate,
  appendCellFolderWatchCandidate,
  SourceChangeImpactPreview,
  attachCellContinuations,
  detachCellSource,
  inspectCellContinuationSources,
  post,
  previewCellSourceChange,
  reorderCellSources,
} from "../api";
import { findingSummary, moveSource } from "../continuationPolicy";
import {
  finishedFolderAppends,
  folderAppendStalled,
  folderCandidateView,
  folderTrackingInlineSummary,
  folderWatchAppendPending,
  nextFolderAppendStallAt,
  trackFolderAppendsSince,
} from "../folderTrackingPolicy";
import {
  invalidateAnalysisQueries,
  invalidateSourceScientificQueries,
} from "../features/analyses/workspace/analysisQueryCache";
import { ImportFilesystemPickerModal, ImportSourceSelection } from "./ImportFilesystemPickerModal";
import { OnlineOnlyFileIcon, useOnlineOnlyImportGate } from "./OnlineOnlyDownload";
import { listedOnlineOnlyPaths, onlineOnlyRefusals } from "../cloudFiles";
import { orderInspectedFiles } from "../importInspectionPolicy";
import { ContinuationSourceList } from "./ContinuationSourceList";
import { FolderTrackingSettingsModal } from "./FolderTrackingSettingsModal";
import { MergeCellModal } from "./MergeCellModal";

type SourceChainFile = Omit<CellSource, "position" | "tracked_tail">;

function sourceFromFile(file: SourceChainFile): ContinuationInspectSource {
  const metadataOnly = file.metadata_only || file.parse_status === "metadata_only";
  return {
    key: `existing-${file.id}`,
    kind: "existing",
    source_file_id: file.id,
    filename: file.filename,
    source_path: file.path,
    read_mode: file.read_mode,
    exploratory: file.exploratory,
    hash: file.hash,
    start_time: file.start_time,
    end_time: null,
    local_cycle_start: null,
    local_cycle_end: null,
    local_cycle_count: file.cycle_count,
    protocol_signature: null,
    device_info: file.device_info,
    channel: file.channel,
    nominal_capacity_mah: file.nominal_capacity_mah,
    active_mass_mg: file.active_mass_mg,
    inspection_status: file.parse_status === "error" ? "error" : metadataOnly || file.parse_status === "parsed" ? "ready" : "pending",
    inspection_error: file.parse_error,
    location_status: file.location_status,
    parse_status: file.parse_status,
    row_count: file.row_count,
    canonical_cycling: file.canonical_cycling,
    metadata_only: metadataOnly,
    capability_warning: file.capability_warning ?? (metadataOnly ? file.parse_error : null),
  };
}

function stagedSource(source: ImportPreview) {
  return {
    staged_name: source.staged_name,
    source_path: source.source_path,
    read_mode: source.read_mode,
    inspection: source.inspection,
    allow_metadata_only: source.metadata_only,
  };
}

function flattenFiles(cell: CellDetail): CellSource[] {
  return cell.sources.slice().sort((left, right) => left.position - right.position);
}

function reorderStaged(items: ImportPreview[], index: number, direction: -1 | 1): ImportPreview[] {
  const next = [...items];
  const target = index + direction;
  if (index < 0 || target < 0 || target >= next.length) return next;
  [next[index], next[target]] = [next[target], next[index]];
  return next;
}

function impactSummary(impact: SourceChangeImpactPreview, sourceName: (id: number | null) => string) {
  const oldTail = sourceName(impact.old_tracked_source_id);
  const newTail = impact.new_tracked_source_id === null
    ? impact.new_tracked_filename ?? impact.new_tracked_staged_name ?? "Unknown"
    : sourceName(impact.new_tracked_source_id);
  return `${oldTail} → ${newTail}. ${impact.analysis_count} analyses and ${impact.saved_plot_count} saved plots will be invalidated.`;
}

type Mode = "attach" | "reorder" | "detach" | null;

export function ContinuationManagementPanel({
  cell,
  onChanged,
  onUpdateFile,
  updating = false,
  focusedSourceId,
}: {
  cell: CellDetail;
  onChanged: () => void;
  onUpdateFile?: (file: CellSource) => void;
  updating?: boolean;
  focusedSourceId?: number | null;
}) {
  const navigate = useNavigate();
  const queryClient = useQueryClient();
  const files = useMemo(() => flattenFiles(cell), [cell]);
  const fileById = useMemo(() => new Map(files.map((file) => [file.id, file])), [files]);
  const currentFileIds = useMemo(() => files.map((file) => file.id), [files]);
  const [order, setOrder] = useState<number[]>(currentFileIds);
  const [draggedIndex, setDraggedIndex] = useState<number | null>(null);
  const [pickerOpen, setPickerOpen] = useState(false);
  const [pickerLoading, setPickerLoading] = useState(false);
  const [stagedSources, setStagedSources] = useState<ImportPreview[]>([]);
  const [mode, setMode] = useState<Mode>(null);
  const [detachFileId, setDetachFileId] = useState<number | null>(null);
  const [trackingSettingsOpen, setTrackingSettingsOpen] = useState(false);
  const [mergeOpen, setMergeOpen] = useState(false);

  useEffect(() => {
    setOrder(currentFileIds);
  }, [cell.id, currentFileIds.join(",")]);

  const currentInspection = useQuery<ContinuationInspectResult>({
    queryKey: ["cell-continuation-details", cell.id, currentFileIds],
    queryFn: () => inspectCellContinuationSources(cell.id, {
      sources: [],
      proposed_order: currentFileIds.map((fileId) => `existing-${fileId}`),
    }),
    enabled: currentFileIds.length > 0,
    refetchInterval: (query) => query.state.status === "success" && !query.state.data?.inspection_complete ? 1000 : false,
  });

  // Review round 3 (L2): when each Append started, so one that never finishes
  // stops the checking and offers Append again.
  const folderAppendsSinceRef = useRef<ReadonlyMap<number, number>>(new Map());
  const [folderAppendClock, setFolderAppendClock] = useState(() => Date.now());
  const folderWatchQuery = useQuery<CellFolderWatchResponse>({
    queryKey: ["cell-folder-watch", cell.id],
    queryFn: () => getCellFolderWatch(cell.id),
    enabled: cell.id > 0,
    // Spec 131 E: while an Append downloads and appends, look again until it ends.
    refetchInterval: (query) => {
      const data = query.state.data;
      // Review round 9 (M1): a file an Append left preparing may still be appended by the watcher.
      const trackingActive = Boolean(data?.watch?.enabled && data.global_monitor_enabled && !data.automation_paused);
      return folderWatchAppendPending(
        data?.watch?.candidates, folderAppendsSinceRef.current, Date.now(), undefined, trackingActive,
      ) ? 3000 : false;
    },
  });
  const folderWatch = folderWatchQuery.data?.watch ?? null;
  const folderWatchCandidatesRef = useRef(folderWatch?.candidates ?? []);
  useEffect(() => {
    const now = Date.now();
    folderAppendsSinceRef.current = trackFolderAppendsSince(folderAppendsSinceRef.current, folderWatch?.candidates, now);
    setFolderAppendClock(now);
  }, [folderWatch?.candidates]);
  useEffect(() => {
    const at = nextFolderAppendStallAt(folderAppendsSinceRef.current, folderAppendClock);
    if (at === null) return;
    const timer = window.setTimeout(() => setFolderAppendClock(Date.now()), at - Date.now() + 50);
    return () => window.clearTimeout(timer);
  }, [folderAppendClock]);
  useEffect(() => {
    const candidates = folderWatch?.candidates ?? [];
    const finished = finishedFolderAppends(folderWatchCandidatesRef.current, candidates);
    folderWatchCandidatesRef.current = candidates;
    if (finished.length === 0) return;
    // An appended file changes the Cell's sources and everything drawn from them.
    for (const key of ["cell", "cells", "files", "analyses", "activity"]) {
      void queryClient.invalidateQueries({ queryKey: key === "cell" ? [key, cell.id] : [key] });
    }
    void invalidateAnalysisQueries(queryClient);
    void invalidateSourceScientificQueries(queryClient, { cellIds: [cell.id] });
  }, [cell.id, folderWatch?.candidates, queryClient]);
  const folderWatchDraft = useMemo<ImportFolderWatchDraft | null>(() => {
    if (!folderWatch) return null;
    return {
      enabled: folderWatch.enabled,
      folder_path: folderWatch.folder_path,
      pattern_kind: folderWatch.pattern_kind,
      pattern: folderWatch.pattern,
      extensions: folderWatch.extensions,
      source_formats: folderWatch.source_formats,
      ordering_rule: folderWatch.ordering_rule,
    };
  }, [folderWatch]);

  const setFolderWatchResponse = (response: CellFolderWatchResponse) => {
    queryClient.setQueryData(["cell-folder-watch", cell.id], response);
  };
  const folderWatchMutation = useMutation({
    mutationFn: (config: ImportFolderWatchDraft) => updateCellFolderWatch(cell.id, config),
    onSuccess: (response) => {
      setFolderWatchResponse(response);
      setTrackingSettingsOpen(false);
      notifications.show({ message: "Folder tracking settings saved.", color: "teal" });
    },
    onError: (error: Error) => notifications.show({ message: error.message, color: "red" }),
  });
  const folderWatchRetryMutation = useMutation({
    mutationFn: (candidateId: number) => retryCellFolderWatchCandidate(cell.id, candidateId),
    onSuccess: setFolderWatchResponse,
    onError: (error: Error) => notifications.show({ message: error.message, color: "red" }),
  });
  const folderWatchAppendMutation = useMutation({
    mutationFn: (candidateId: number) => appendCellFolderWatchCandidate(cell.id, candidateId),
    onMutate: (candidateId: number) => {
      // A new Append starts its own wait.
      const since = new Map(folderAppendsSinceRef.current);
      since.delete(candidateId);
      folderAppendsSinceRef.current = since;
    },
    onSuccess: setFolderWatchResponse,
    onError: (error: Error) => notifications.show({ message: error.message, color: "red" }),
  });
  const folderWatchIgnoreMutation = useMutation({
    mutationFn: (candidateId: number) => ignoreCellFolderWatchCandidate(cell.id, candidateId),
    onSuccess: setFolderWatchResponse,
    onError: (error: Error) => notifications.show({ message: error.message, color: "red" }),
  });

  const proposalQuery = useQuery<SourceChangeImpactPreview>({
    queryKey: [
      "cell-source-change-proposal",
      cell.id,
      mode,
      order,
      stagedSources.map((source) => `${source.staged_name}:${source.source_path ?? ""}`).join("|"),
      detachFileId,
    ],
    queryFn: () => {
      if (mode === "attach") {
        return previewCellSourceChange(cell.id, {
          operation: "attach",
          sources: stagedSources.map(stagedSource),
        });
      }
      if (mode === "reorder") {
        return previewCellSourceChange(cell.id, { operation: "reorder", file_ids: order });
      }
      return previewCellSourceChange(cell.id, { operation: "detach", detach_file_id: detachFileId });
    },
    enabled: mode === "attach"
      ? stagedSources.length > 0
      : mode === "reorder"
        ? order.length > 0
        : mode === "detach" && detachFileId !== null,
    refetchInterval: (query) => query.state.status === "success" && !query.state.data?.inspection?.inspection_complete ? 1000 : false,
  });

  const proposal = proposalQuery.data;
  const proposalInspection = proposal?.inspection;
  const displayedSources = useMemo(() => {
    if (mode === "attach") {
      return proposalInspection?.sources ?? stagedSources.map((source) => ({
        ...sourceFromFile({
          id: 0,
          hash: source.hash,
          path: source.source_path ?? source.staged_name,
          filename: source.filename,
          size: source.size,
          ext: source.ext,
          nda_version: source.nda_version,
          device_info: source.device_info,
          channel: source.channel,
          barcode: source.barcode,
          remarks: source.remarks,
          start_time: source.start_time,
          active_mass_mg: source.active_mass_mg,
          nominal_capacity_mah: source.nominal_capacity_mah,
          location_status: "online",
          parse_status: "parsing",
          parse_error: null,
          parser_version: null,
          row_count: null,
          cycle_count: null,
          registered: false,
          cell_id: null,
          cell_name: null,
          created_at: "",
          canonical_cycling: !source.metadata_only,
          metadata_only: source.metadata_only,
          capability_warning: source.capability_warning,
          source_format: source.source_format,
          technique: source.technique,
          software_version: source.software_version,
          reference_electrode: source.reference_electrode,
          voltage_capabilities: source.voltage_capabilities,
          voltage_v_origin: source.voltage_capabilities?.voltage_v_origin ?? null,
          voltage_v_derived: source.voltage_capabilities?.voltage_v_derived ?? null,
        }),
        key: source.staged_name,
        kind: "staged" as const,
        source_file_id: null,
      })) as ContinuationInspectSource[];
    }
    const sourceMap = new Map((currentInspection.data?.sources ?? []).map((source) => [source.key, source]));
    return order.map((fileId) => sourceMap.get(`existing-${fileId}`) ?? sourceFromFile(fileById.get(fileId)!)).filter(Boolean);
  }, [currentInspection.data?.sources, fileById, mode, order, proposalInspection?.sources, stagedSources]);

  const sourceName = (id: number | null) => id === null ? "Unknown" : fileById.get(id)?.filename ?? `Source ${id}`;
  const proposalReady = Boolean(
    proposalInspection?.inspection_complete &&
      proposalInspection.can_submit,
  );

  const closeProposal = () => {
    setMode(null);
    setDetachFileId(null);
    setStagedSources([]);
  };

  const lifecycleMutation = useMutation({
    mutationFn: (action: { mode: Exclude<Mode, null>; order?: number[]; sources?: ReturnType<typeof stagedSource>[]; fileId?: number; confirmationToken?: string }) => {
      if (action.mode === "attach") return attachCellContinuations(cell.id, { sources: action.sources ?? [] });
      if (action.mode === "reorder") return reorderCellSources(cell.id, { file_ids: action.order ?? [] });
      return detachCellSource(cell.id, action.fileId ?? 0, { confirm: true, confirmation_token: action.confirmationToken });
    },
    onSuccess: (result, action) => {
      notifications.show({
        message: action.mode === "attach" ? `Added ${result.sources.length} source${result.sources.length === 1 ? "" : "s"} to ${result.cell.name}` : action.mode === "reorder" ? `Saved source order for ${result.cell.name}` : `Detached source from ${result.cell.name}`,
        color: "teal",
      });
      for (const key of ["cell", "cells", "files", "tree", "analyses", "analysis-database-thumbnail", "activity", "background-jobs", "source-check-job"]) {
        void queryClient.invalidateQueries({ queryKey: key === "cell" ? [key, cell.id] : [key] });
      }
      void invalidateAnalysisQueries(queryClient);
      void invalidateSourceScientificQueries(queryClient, { cellIds: [cell.id] });
      closeProposal();
      onChanged();
    },
    onError: (error: Error) => {
      if (error instanceof ApiError && (error.status === 409 || error.status === 422)) {
        void queryClient.invalidateQueries({ queryKey: ["cell-source-change-proposal"] });
      }
      notifications.show({ message: error.message, color: "red" });
    },
  });

  const onlineOnlyGate = useOnlineOnlyImportGate();
  const loadStagedSources = async ({ filePaths, folderPaths, readModes = {} }: ImportSourceSelection) => {
    setPickerLoading(true);
    try {
      // Listing also stats each file, so the online-only question uses fresh
      // flags for direct files and folder members alike (Spec 129 I).
      const listed = await post<ImportFolderSelectionResult>("/api/imports/list-sources", { file_paths: filePaths, folder_paths: folderPaths, screen_sources: folderPaths.length > 0 });
      const paths = folderPaths.length
        ? listed.files.map((file) => file.path).filter((path): path is string => Boolean(path))
        : filePaths;
      const decision = await onlineOnlyGate.ask(listed.files);
      if (!decision) return;
      // Spec 131 review rounds 2 (L3) and 7 (L1): the download permission only
      // for the files the user agreed to above (Download without asking is read
      // by the server itself); any other online-only file is refused.
      const agreed = decision === "download" ? listedOnlineOnlyPaths(listed.files) : [];
      const inspect = (targets: string[], allowPaths: readonly string[]) => inspectPathsWithReadModes(targets, readModes, (group, read_mode) => post<ImportInspectResult>("/api/imports/inspect-paths", {
        paths: group,
        read_mode,
        allow_online_only_paths: allowPaths.filter((path) => group.includes(path)),
      }));
      let inspected = await inspect(paths, agreed);
      // A file the listing thought local but that is online only: ask, then read it.
      const refused = onlineOnlyRefusals(inspected.failures, agreed);
      if (refused && await onlineOnlyGate.askAgain(refused)) {
        const retried = await inspect(refused.paths, refused.paths);
        const retriedPaths = new Set(refused.paths);
        inspected = {
          files: orderInspectedFiles(paths, [...inspected.files, ...retried.files]),
          failures: [...inspected.failures.filter((failure) => !retriedPaths.has(failure.path)), ...retried.failures],
        };
      }
      if (inspected.failures.length > 0) {
        const details = inspected.failures
          .map((failure) => `${failure.filename}: ${failure.error}`)
          .join("; ");
        throw new Error(`Some continuation sources could not be inspected: ${details}`);
      }
      setStagedSources(inspected.files);
      setPickerOpen(false);
      setMode("attach");
    } catch (error) {
      notifications.show({ message: error instanceof Error ? error.message : "Sources could not be inspected.", color: "red" });
    } finally {
      setPickerLoading(false);
    }
  };

  const mainSources = useMemo(() => {
    const details = new Map((currentInspection.data?.sources ?? []).map((source) => [source.key, source]));
    return order.map((fileId) => details.get(`existing-${fileId}`) ?? sourceFromFile(fileById.get(fileId)!)).filter(Boolean);
  }, [currentInspection.data?.sources, fileById, order]);
  const dirty = order.join(",") !== currentFileIds.join(",");
  const actionInProgress = lifecycleMutation.isPending || proposalQuery.isFetching;

  return (
    <Stack gap="sm">
      <Group justify="space-between">
        <div>
          <Text fw={700}>Cell source chain</Text>
          <Text size="xs" c="dimmed">Original files stay separate. The final source is the tracked tail; earlier sources are historical.</Text>
        </div>
        <Group gap="xs">
          {dirty && <Button size="xs" leftSection={<IconDeviceFloppy size={14} />} loading={proposalQuery.isFetching} onClick={() => { setMode("reorder"); }}>Review order</Button>}
          <Button size="xs" leftSection={<IconPlus size={14} />} onClick={() => setPickerOpen(true)}>Add continuation</Button>
          <Button size="xs" variant="default" leftSection={<IconStack2 size={14} />} onClick={() => setMergeOpen(true)}>Merge another cell into this one</Button>
        </Group>
      </Group>
      {folderWatch && (
        <Alert
          color={folderWatch.status === "active" ? "teal" : folderWatch.status === "paused" ? "yellow" : "gray"}
          title={folderWatch.status === "active" ? "Folder tracking active" : folderWatch.status === "paused" ? "Folder tracking paused" : "Folder tracking disabled"}
        >
          <Group justify="space-between" align="flex-start" wrap="nowrap">
            <div style={{ minWidth: 0 }}>
              <Text size="xs" c="dimmed" truncate title={folderWatch.folder_path}>
                {folderTrackingInlineSummary(folderWatch)}
              </Text>
              <Text size="xs">{folderWatch.status_message ?? folderWatch.last_status ?? "Waiting for the next source-monitor pass."}</Text>
              <Text size="xs" c="dimmed">
                {folderWatch.last_scan_at
                  ? `Last scan: ${new Date(folderWatch.last_scan_at).toLocaleString()}`
                  : "No scan has run yet."}
              </Text>
              {folderWatch.last_error && <Text size="xs" c="red">{folderWatch.last_error}</Text>}
            </div>
            <Group gap={4} wrap="nowrap">
              {folderWatch.status === "paused" && !folderWatchQuery.data?.global_monitor_enabled && (
                <Button size="compact-xs" variant="subtle" onClick={() => navigate("/settings/monitoring")}>
                  Source monitoring settings
                </Button>
              )}
              <Button size="compact-xs" variant="subtle" onClick={() => setTrackingSettingsOpen(true)}>
                Settings
              </Button>
            </Group>
          </Group>
          {folderWatch.candidates.length > 0 && (
            <Stack gap={4} mt="xs">
              <Text size="xs" fw={700}>Files needing attention</Text>
              {folderWatch.candidates.map((candidate) => {
                const view = folderCandidateView(
                  candidate.status,
                  candidate.can_append === true,
                  folderAppendStalled(candidate.id, folderAppendsSinceRef.current, folderAppendClock),
                  candidate.stability_state,
                );
                const busy = folderWatchRetryMutation.isPending || folderWatchIgnoreMutation.isPending || folderWatchAppendMutation.isPending;
                return (
                  <Group key={candidate.id} justify="space-between" gap="xs" wrap="nowrap">
                    <div style={{ minWidth: 0, flex: 1 }}>
                      <Group gap={4} wrap="nowrap">
                        {view.onlineOnly && <OnlineOnlyFileIcon size={14} />}
                        <Text size="xs" fw={600} truncate title={candidate.filename}>{candidate.filename}</Text>
                        <Badge size="xs" variant="light" color={view.onlineOnly ? "gray" : undefined}>{view.label}</Badge>
                      </Group>
                      {candidate.message && <Text size="xs" c="dimmed">{candidate.message}</Text>}
                    </div>
                    <Group gap={4} wrap="nowrap">
                      {view.canAppend && (
                        <Button
                          size="compact-xs"
                          variant="default"
                          disabled={busy}
                          aria-label={`Append ${candidate.filename}, downloading it to this computer`}
                          onClick={() => folderWatchAppendMutation.mutate(candidate.id)}
                        >
                          Append
                        </Button>
                      )}
                      {view.canRetry && (
                        <Button
                          size="compact-xs"
                          variant="default"
                          disabled={busy}
                          onClick={() => folderWatchRetryMutation.mutate(candidate.id)}
                        >
                          Retry
                        </Button>
                      )}
                      <Button
                        size="compact-xs"
                        variant="subtle"
                        color="red"
                        disabled={busy}
                        onClick={() => folderWatchIgnoreMutation.mutate(candidate.id)}
                      >
                        Ignore
                      </Button>
                    </Group>
                  </Group>
                );
              })}
            </Stack>
          )}
        </Alert>
      )}
      {currentInspection.isError && <Alert color="red">{currentInspection.error instanceof Error ? currentInspection.error.message : "Source details could not be prepared."}</Alert>}
      {currentInspection.data && !currentInspection.data.inspection_complete && <Alert color="blue">Preparing source details from the current Cell caches…</Alert>}
      <ContinuationSourceList
        sources={mainSources}
        focusedSourceId={focusedSourceId}
        findings={[]}
        onMove={(index, direction) => setOrder((current) => moveSource(current, index, direction))}
        onDragStart={setDraggedIndex}
        onDrop={(index) => {
          if (draggedIndex === null) return;
          setOrder((current) => {
            const next = [...current];
            const [item] = next.splice(draggedIndex, 1);
            next.splice(index, 0, item);
            return next;
          });
          setDraggedIndex(null);
        }}
        onUpdateSource={(sourceKey) => {
          const fileId = Number(sourceKey.replace("existing-", ""));
          const file = fileById.get(fileId);
          if (file && onUpdateFile) onUpdateFile(file);
        }}
        updateDisabled={updating}
        onRemove={(sourceKey) => {
          const fileId = Number(sourceKey.replace("existing-", ""));
          setMode("detach");
          setDetachFileId(fileId);
        }}
        disabled={lifecycleMutation.isPending}
      />

      <MergeCellModal opened={mergeOpen} cell={cell} onClose={() => setMergeOpen(false)} onMerged={onChanged} />
      <ImportFilesystemPickerModal opened={pickerOpen} loading={pickerLoading} onClose={() => setPickerOpen(false)} onConfirm={loadStagedSources} escapeBlocked={onlineOnlyGate.asking} />
      {onlineOnlyGate.modal}
      <FolderTrackingSettingsModal
        opened={trackingSettingsOpen}
        config={folderWatchDraft}
        onClose={() => setTrackingSettingsOpen(false)}
        onSave={(config) => folderWatchMutation.mutate(config)}
        statusMessage={folderWatch?.status_message}
      />
      <Modal opened={mode !== null} onClose={closeProposal} title={mode === "attach" ? "Review added sources" : mode === "reorder" ? "Review source order" : "Review source detachment"} size="70rem">
        <Stack gap="sm">
          {proposalQuery.isPending && <Alert color="blue">Preparing the complete Cell proposal…</Alert>}
          {proposalQuery.isError && <Alert color="red">{proposalQuery.error instanceof Error ? proposalQuery.error.message : "The Cell proposal could not be prepared."}</Alert>}
          {proposalInspection && !proposalInspection.inspection_complete && <Alert color="blue">Preparation is still pending. This review will update automatically.</Alert>}
          {proposalInspection?.findings.filter((finding) => finding.severity === "blocking").map((finding) => <Alert key={finding.id} color="red" icon={<IconAlertTriangle size={16} />}>{finding.message}</Alert>)}
          {proposal && <Text size="sm" c="dimmed">{impactSummary(proposal, sourceName)} {proposal.global_cycle_numbering_changes ? "Global cycle numbering will change." : "Global cycle numbering is unchanged."} {proposal.destructive ? "The source row will be detached, but the original disk file will remain." : "This change is reversible by changing the order."}</Text>}
          {mode === "attach" && proposalInspection && proposalInspection.suggested_order.length > 0 && <Group justify="flex-end"><Button size="compact-xs" variant="default" leftSection={<IconArrowUp size={13} />} disabled={actionInProgress} onClick={() => setStagedSources((current) => { const byKey = new Map(current.map((source) => [source.staged_name, source])); return proposalInspection.suggested_order.map((key) => byKey.get(key)).filter((source): source is ImportPreview => Boolean(source)); })}>Use suggested order</Button></Group>}
          <ContinuationSourceList
            sources={displayedSources}
            findings={proposalInspection?.findings ?? []}
            onMove={(index, direction) => {
              if (mode !== "attach") return;
              const existingCount = (proposalInspection?.sources.length ?? stagedSources.length) - stagedSources.length;
              setStagedSources((current) => reorderStaged(current, index - existingCount, direction));
            }}
            onRemove={mode === "attach" ? (sourceKey) => setStagedSources((current) => current.filter((source) => source.staged_name !== sourceKey)) : undefined}
            canRemoveSource={mode === "attach" ? (sourceKey) => stagedSources.some((source) => source.staged_name === sourceKey) : undefined}
            disabled={actionInProgress || mode !== "attach"}
            emptyMessage="No sources remain in this proposal."
          />
          {proposalInspection?.sources.some((source) => source.metadata_only) && <Alert color="orange" title="Some sources are metadata-only">One or more sources has readable metadata but no verified cycling rows. These sources can be registered, but will not contribute cycling curves or analysis data.</Alert>}
          {proposalInspection?.findings.some((finding) => finding.severity === "confirmation") && (
            <Alert color="orange" title="Source-chain warnings">
              <Stack gap={2}>
                {proposalInspection.findings
                  .filter((finding) => finding.severity === "confirmation")
                  .map((finding) => <Text key={finding.id} size="xs">{findingSummary(finding)}</Text>)}
              </Stack>
            </Alert>
          )}
          <Group justify="flex-end" gap="xs">
            <Button variant="default" onClick={closeProposal}>Cancel</Button>
            <Button
              leftSection={mode === "attach" ? <IconPlus size={14} /> : mode === "reorder" ? <IconArrowUp size={14} /> : <IconTrash size={14} />}
              color={mode === "detach" ? "red" : undefined}
              disabled={!proposalReady || actionInProgress || (mode === "attach" && stagedSources.length === 0)}
              loading={lifecycleMutation.isPending}
              onClick={() => {
                if (!mode || !proposal) return;
                lifecycleMutation.mutate(mode === "attach"
                  ? { mode, sources: stagedSources.map(stagedSource) }
                  : mode === "reorder"
                    ? { mode, order }
                    : { mode, fileId: detachFileId ?? 0, confirmationToken: proposal.confirmation_token });
              }}
            >
              {mode === "attach" ? "Add sources" : mode === "reorder" ? "Save order" : "Detach source"}
            </Button>
          </Group>
        </Stack>
      </Modal>
    </Stack>
  );
}
