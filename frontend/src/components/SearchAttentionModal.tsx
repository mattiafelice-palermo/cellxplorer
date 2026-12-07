import {
  Alert, Button, Group, Loader, Modal, Pagination, ScrollArea, SegmentedControl, Stack, Table, Text,
} from "@mantine/core";
import { IconAlertTriangle, IconCircleCheck, IconCloud, IconRefresh } from "@tabler/icons-react";
import { keepPreviousData, useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useEffect, useRef, useState } from "react";

import { get, post } from "../api";
import {
  attentionFileFolder, attentionRelativeFolder, defaultAttentionReason, formatAttentionSize,
  attentionRetrySettled, attentionSnapshotUse, SEARCH_ATTENTION_INFO, visibleAttentionReasons, type SearchAttentionReason, type SearchAttentionResult,
} from "../searchAttention";
import { ONLINE_ONLY_ICON_COLOR } from "../cloudFiles";

const PAGE_SIZE = 50;

/**
 * Spec 129 F: the files of one search location that are not fully indexed,
 * grouped by reason, with Retry where the user can act.
 */
export function SearchAttentionModal({
  rootId, rootPath, scanning, paused = false, onClose,
}: {
  rootId: string | null;
  rootPath: string;
  /** The location is queued or being scanned. */
  scanning: boolean;
  /** Indexing is paused: a Retry waits until it resumes. */
  paused?: boolean;
  onClose: () => void;
}) {
  const queryClient = useQueryClient();
  const [reason, setReason] = useState<SearchAttentionReason | null>(null);
  const [reasonChosen, setReasonChosen] = useState(false);
  const [page, setPage] = useState(1);
  const [retried, setRetried] = useState(false);
  // A Retry scan can be queued and finish between two settings polls, so the
  // list keeps polling for a while after Retry even if no scan is seen, and
  // refreshes once more when a seen scan ends.
  const [awaitingScan, setAwaitingScan] = useState(false);
  // Files still waiting for their header after a Retry keep the list polling,
  // even once the location no longer reports a scan.
  const [waitingAfterRetry, setWaitingAfterRetry] = useState(false);
  const polling = scanning || awaitingScan || (waitingAfterRetry && !paused);
  const wasScanning = useRef(scanning);
  // When the last scan ended: totals fetched before then may still be the
  // scan's half-done counts and must not move the list to another reason.
  const scanEndedAt = useRef(0);
  useEffect(() => {
    if (wasScanning.current && !scanning) {
      scanEndedAt.current = Date.now();
      setAwaitingScan(false);
      void queryClient.invalidateQueries({ queryKey: ["search-attention", rootId] });
    }
    wasScanning.current = scanning;
  }, [queryClient, rootId, scanning]);
  useEffect(() => {
    if (!awaitingScan) return;
    const timer = window.setTimeout(() => setAwaitingScan(false), 20_000);
    return () => window.clearTimeout(timer);
  }, [awaitingScan]);

  useEffect(() => {
    setReason(null);
    setReasonChosen(false);
    setPage(1);
    setRetried(false);
    setAwaitingScan(false);
    setWaitingAfterRetry(false);
    scanEndedAt.current = 0;
    pendingSeen.current = { count: -1, unchanged: 0 };
    setSnapshot(null);
    setRetryActive(false);
  }, [rootId]);

  const totals = useQuery({
    queryKey: ["search-attention", rootId, "totals"],
    queryFn: () => get<SearchAttentionResult>(`/api/import-search/roots/${encodeURIComponent(rootId ?? "")}/attention`),
    enabled: rootId !== null,
    refetchInterval: polling ? 2000 : false,
  });
  // The fall-back to the next reason is worked out here as well as in the
  // effect below, so an emptied reason is never drawn for a frame.
  // A scan that ended this render has not reached the effect below yet:
  // its totals are still the scan's half-done counts.
  const scanJustEnded = wasScanning.current && !scanning;
  const emptiedAfterScan = reason !== null && !reasonChosen && !polling && !scanJustEnded && Boolean(totals.data)
    && totals.data!.totals[reason] === 0 && totals.dataUpdatedAt > scanEndedAt.current;
  const shown = reason === null || emptiedAfterScan ? defaultAttentionReason(totals.data?.totals) : reason;
  // Keep the reason shown while a scan runs; once it ends, move on by itself
  // only when that reason emptied (a successful Retry) and the user did not
  // pick it.
  useEffect(() => {
    if (!totals.data || reasonChosen || (reason !== null && polling)) return;
    if (reason !== null && totals.dataUpdatedAt <= scanEndedAt.current) return;
    if (reason === null || totals.data.totals[reason] === 0) {
      const next = defaultAttentionReason(totals.data.totals);
      if (next !== reason) {
        setReason(next);
        setPage(1);
      }
    }
  }, [polling, reason, reasonChosen, totals.data, totals.dataUpdatedAt]);
  // ...but not forever: a scan that stopped early (an offline location)
  // leaves files waiting, so polling ends once the waiting count stays the
  // same for five polls.
  const pendingSeen = useRef({ count: -1, unchanged: 0 });
  useEffect(() => {
    if (!retried || !totals.data || totals.dataUpdatedAt <= scanEndedAt.current) return;
    const pending = totals.data.totals.pending;
    const seen = pendingSeen.current;
    seen.unchanged = pending === seen.count ? seen.unchanged + 1 : 0;
    seen.count = pending;
    setWaitingAfterRetry(pending > 0 && seen.unchanged < 5);
  }, [retried, totals.data, totals.dataUpdatedAt]);
  const files = useQuery({
    queryKey: ["search-attention", rootId, shown, page],
    queryFn: () => get<SearchAttentionResult>(
      `/api/import-search/roots/${encodeURIComponent(rootId ?? "")}/attention?reason=${shown}&offset=${(page - 1) * PAGE_SIZE}&limit=${PAGE_SIZE}`,
    ),
    enabled: rootId !== null && totals.isSuccess,
    placeholderData: keepPreviousData,
    refetchInterval: polling ? 2000 : false,
  });
  // A Retry scan first moves the files it reads again to "Waiting", which
  // made an unresolved reason look resolved for the whole scan. While more
  // files wait than before the Retry, the list keeps showing what it showed
  // when Retry was pressed; the Retry button spins meanwhile.
  const [snapshot, setSnapshot] = useState<{
    totals?: SearchAttentionResult; files?: SearchAttentionResult; shown: SearchAttentionReason; page: number;
  } | null>(null);
  // The user's own Retry: from its success until polling has stopped and
  // both lists were read again since (polling's end asks for that read).
  const [retryActive, setRetryActive] = useState(false);
  const pollingEndedAt = useRef(0);
  const wasPolling = useRef(polling);
  useEffect(() => {
    if (wasPolling.current && !polling) {
      pollingEndedAt.current = Date.now();
      void queryClient.invalidateQueries({ queryKey: ["search-attention", rootId] });
    }
    if (polling) pollingEndedAt.current = 0;
    wasPolling.current = polling;
  }, [polling, queryClient, rootId]);
  const retry = useMutation({
    mutationFn: () => post("/api/import-search/refresh", { root_id: rootId }),
    onMutate: () => setSnapshot({ totals: totals.data, files: files.data, shown, page }),
    onError: () => setSnapshot(null),
    onSuccess: () => {
      setRetried(true);
      setRetryActive(true);
      setAwaitingScan(true);
      pendingSeen.current = { count: -1, unchanged: 0 };
      void queryClient.invalidateQueries({ queryKey: ["file-search-settings"] });
      void queryClient.invalidateQueries({ queryKey: ["search-attention", rootId] });
    },
  });

  // A scan that starts while the dialog is open (a scheduled refresh) holds
  // the list the same way as the user's own Retry.
  const sawScanning = useRef(scanning);
  useEffect(() => {
    if (scanning && !sawScanning.current && !retryActive && totals.data) {
      setSnapshot({ totals: totals.data, files: files.data, shown, page });
      setRetryActive(true);
    }
    sawScanning.current = scanning;
  }, [files.data, page, retryActive, scanning, shown, totals.data]);
  useEffect(() => {
    if (!retryActive) return;
    if (attentionRetrySettled({
      polling,
      pollingEndedAt: pollingEndedAt.current,
      totalsUpdatedAt: totals.dataUpdatedAt,
      filesUpdatedAt: files.dataUpdatedAt,
    })) {
      setRetryActive(false);
      setSnapshot(null);
    }
  }, [files.dataUpdatedAt, polling, retryActive, totals.dataUpdatedAt]);
  const snapshotUse = attentionSnapshotUse({
    retryActive,
    hasSnapshot: Boolean(snapshot?.totals),
    sameView: snapshot?.shown === shown && snapshot?.page === page,
  });
  const frozen = snapshotUse.files;
  const viewTotals = snapshotUse.totals ? snapshot!.totals : totals.data;
  const viewFiles = snapshotUse.files ? snapshot!.files : files.data;
  const info = SEARCH_ATTENTION_INFO[shown];
  const total = viewFiles?.reason === shown ? viewFiles.total : viewTotals?.totals[shown] ?? 0;
  const pages = Math.max(1, Math.ceil(total / PAGE_SIZE));
  // Retry can shrink the list; never stay on a page past its end.
  useEffect(() => {
    if (page > pages) setPage(pages);
  }, [page, pages]);
  const counts = viewTotals?.totals;
  // While a Retry scan runs, a tab never disappears or jumps: the tabs are
  // the reasons seen since the scan started.
  const heldReasons = useRef<Set<SearchAttentionReason>>(new Set());
  const visibleNow = visibleAttentionReasons(counts, shown);
  if (!polling) heldReasons.current = new Set(visibleNow);
  else visibleNow.forEach((item) => heldReasons.current.add(item));
  const tabReasons = (Object.keys(SEARCH_ATTENTION_INFO) as SearchAttentionReason[])
    .filter((item) => heldReasons.current.has(item));
  const orange = info.actionable && total > 0;
  // Every file indexed (a Retry that fixed the last one): no reason to show.
  const allClear = Boolean(counts) && Object.values(counts!).every((count) => count === 0);
  const retryRunning = retry.isPending || (retryActive && !paused);
  const statusText = !(retried || scanning) ? null
    : scanning || (retryActive && !paused) ? "Checking again…"
    : paused ? "Indexing is paused. Retry runs when it resumes."
    : "Checked again.";

  return (
    <Modal opened={rootId !== null} onClose={onClose} title="Files not fully indexed" size="xl">
      <Stack gap="sm">
        <Text size="sm" c="dimmed" style={{ overflowWrap: "anywhere" }}>{rootPath}</Text>
        {totals.isPending ? (
          <Group gap="xs" px="xs" py="sm" role="status"><Loader size="xs" /><Text size="sm" c="dimmed">Loading files…</Text></Group>
        ) : totals.isError ? (
          <Alert color="red" title="The file list could not be loaded">
            <Group gap="xs">
              <Text size="sm">{totals.error.message}</Text>
              <Button size="compact-sm" variant="default" onClick={() => void totals.refetch()}>Retry</Button>
            </Group>
          </Alert>
        ) : (
          <>
            {tabReasons.length > 1 && !allClear && <SegmentedControl
              fullWidth
              value={shown}
              onChange={(value) => { setReason(value as SearchAttentionReason); setReasonChosen(true); setPage(1); }}
              data={tabReasons.map((item) => ({
                value: item,
                label: `${SEARCH_ATTENTION_INFO[item].label} (${(counts?.[item] ?? 0).toLocaleString()})`,
              }))}
            />}
            <Alert
              color={orange ? "orange" : "gray"}
              variant="light"
              icon={orange ? <IconAlertTriangle size={16} />
                : shown === "online_only" && !allClear ? <IconCloud size={16} color={ONLINE_ONLY_ICON_COLOR} />
                : <IconCircleCheck size={16} />}
              p="xs"
            >
              <Group justify="space-between" wrap="nowrap" gap="sm" align="center">
                <Text size="sm" style={{ flex: 1, minWidth: 0 }}>
                  {allClear ? "Every file in this location is indexed." : info.explanation}
                </Text>
                {info.actionable && total > 0 && (
                  <Button
                    size="compact-sm"
                    variant="default"
                    leftSection={<IconRefresh size={14} />}
                    loading={retryRunning}
                    disabled={scanning && !retryRunning}
                    onClick={() => retry.mutate()}
                    style={{ flex: "none" }}
                  >
                    Retry
                  </Button>
                )}
              </Group>
            </Alert>
            {retry.isError && <Text size="xs" c="red">{retry.error.message}</Text>}
            {/* One fixed-height list area in every state, so the dialog never
                changes height while a Retry updates it. */}
            <ScrollArea h={360} offsetScrollbars>
              {total === 0 ? (
                allClear ? null : <Text size="sm" c="dimmed" p="sm">No files here.</Text>
              ) : (
                  <Table highlightOnHover verticalSpacing={4} fz="sm" layout="fixed">
                    <Table.Thead>
                      <Table.Tr>
                        <Table.Th w="32%">File</Table.Th>
                        <Table.Th w="34%">Folder</Table.Th>
                        <Table.Th w="12%" ta="right">Size</Table.Th>
                        <Table.Th w="22%">Modified</Table.Th>
                      </Table.Tr>
                    </Table.Thead>
                    <Table.Tbody style={{ opacity: !frozen && files.isPlaceholderData ? 0.55 : 1 }}>
                      {(viewFiles?.files ?? []).map((file) => (
                        <Table.Tr key={file.path}>
                          <Table.Td style={{ overflowWrap: "anywhere" }}>{file.name}</Table.Td>
                          <Table.Td>
                            {attentionRelativeFolder(file.path, rootPath) ? (
                              <Text size="xs" c="dimmed" truncate="start" title={attentionFileFolder(file.path)}>
                                {attentionRelativeFolder(file.path, rootPath)}
                              </Text>
                            ) : (
                              <Text size="xs" c="dimmed" title={attentionFileFolder(file.path)}>—</Text>
                            )}
                          </Table.Td>
                          <Table.Td ta="right" style={{ whiteSpace: "nowrap" }}>{formatAttentionSize(file.size)}</Table.Td>
                          <Table.Td style={{ whiteSpace: "nowrap" }}>{new Date(file.modified_at).toLocaleString()}</Table.Td>
                        </Table.Tr>
                      ))}
                    </Table.Tbody>
                  </Table>
              )}
            </ScrollArea>
            {/* The Retry status shares the footer line with the count, so it
                never changes the dialog's height. */}
            <Group justify="space-between">
              <Text size="xs" c="dimmed" role="status">
                {total <= PAGE_SIZE
                  ? `${total.toLocaleString()} file${total === 1 ? "" : "s"}`
                  : `${((page - 1) * PAGE_SIZE + 1).toLocaleString()}–${Math.min(page * PAGE_SIZE, total).toLocaleString()} of ${total.toLocaleString()} files`}
                {statusText && ` · ${statusText}`}
              </Text>
              {pages > 1 && <Pagination size="sm" total={pages} value={page} onChange={setPage} />}
            </Group>
          </>
        )}
      </Stack>
    </Modal>
  );
}
