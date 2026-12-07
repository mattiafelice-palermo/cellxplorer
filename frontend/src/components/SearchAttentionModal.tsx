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
  // The hold: a Retry scan first moves the files it reads again to "Waiting",
  // which made an unresolved reason look resolved for the whole scan. From a
  // Retry (or a scan that starts while the list is open) until polling has
  // stopped and both lists were read again, the list shows what it showed
  // when the hold began; the Retry button spins meanwhile.
  const [snapshot, setSnapshot] = useState<{
    totals?: SearchAttentionResult; files?: SearchAttentionResult; shown: SearchAttentionReason; page: number;
  } | null>(null);
  const [retryActive, setRetryActive] = useState(false);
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
    // Opening the list during a scan shows that scan live; only a scan that
    // starts while the list is open holds it.
    sawScanning.current = scanning;
    // eslint-disable-next-line react-hooks/exhaustive-deps -- only a new location resets the list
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
  // A held list (retryActive) never moves on by itself: it moves once the
  // hold ends, on the same totals that decide everything else.
  const scanJustEnded = wasScanning.current && !scanning;
  const emptiedAfterScan = reason !== null && !reasonChosen && !polling && !retryActive && !scanJustEnded && Boolean(totals.data)
    && totals.data!.totals[reason] === 0 && totals.dataUpdatedAt > scanEndedAt.current;
  const shown = reason === null || emptiedAfterScan ? defaultAttentionReason(totals.data?.totals) : reason;
  // Keep the reason shown while a scan runs; once it ends, move on by itself
  // only when that reason emptied (a successful Retry) and the user did not
  // pick it.
  useEffect(() => {
    if (!totals.data || reasonChosen || (reason !== null && (polling || retryActive))) return;
    if (reason !== null && totals.dataUpdatedAt <= scanEndedAt.current) return;
    if (reason === null || totals.data.totals[reason] === 0) {
      const next = defaultAttentionReason(totals.data.totals);
      if (next !== reason) {
        setReason(next);
        setPage(1);
      }
    }
  }, [polling, reason, reasonChosen, retryActive, totals.data, totals.dataUpdatedAt]);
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
  const holdSnapshot = () => ({
    totals: totals.data,
    files: !files.isPlaceholderData && files.data?.reason === shown ? files.data : undefined,
    shown,
    page,
  });
  const retry = useMutation({
    mutationFn: () => post("/api/import-search/refresh", { root_id: rootId }),
    onMutate: () => setSnapshot(holdSnapshot()),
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

  // A scan that starts while the dialog is open (a scheduled refresh, or a
  // Rescan elsewhere) holds the list the same way as the user's own Retry,
  // and afterwards keeps polling while files still wait for their header.
  const sawScanning = useRef(scanning);
  useEffect(() => {
    if (scanning && !sawScanning.current && !retryActive && totals.data) {
      setSnapshot(holdSnapshot());
      setRetryActive(true);
      setRetried(true);
      pendingSeen.current = { count: -1, unchanged: 0 };
    }
    sawScanning.current = scanning;
    // eslint-disable-next-line react-hooks/exhaustive-deps -- holdSnapshot reads this render's view
  }, [retryActive, scanning, totals.data]);
  useEffect(() => {
    if (!retryActive) return;
    // The waiting-files effect above may have just asked polling to resume
    // in this same commit; `polling` here is still the render's value.
    const seen = pendingSeen.current;
    const resuming = retried && !paused && seen.count > 0 && seen.unchanged < 5;
    if (attentionRetrySettled({
      polling: polling || resuming,
      pollingEndedAt: pollingEndedAt.current,
      totalsUpdatedAt: Math.max(totals.dataUpdatedAt, totals.errorUpdatedAt),
      filesUpdatedAt: Math.max(files.dataUpdatedAt, files.errorUpdatedAt),
    })) {
      setRetryActive(false);
      setSnapshot(null);
    }
  }, [files.dataUpdatedAt, files.errorUpdatedAt, paused, polling, retried, retryActive, totals.dataUpdatedAt, totals.errorUpdatedAt]);
  const snapshotUse = attentionSnapshotUse({
    retryActive,
    hasSnapshot: Boolean(snapshot?.totals),
    hasSnapshotFiles: Boolean(snapshot?.files),
    sameView: snapshot?.shown === shown && snapshot?.page === page,
  });
  const held = snapshotUse.totals;
  const viewTotals = held ? snapshot!.totals : totals.data;
  // While held, another reason or page shows the held count and a
  // "checking" row instead of the scan's half-done rows.
  const viewFiles = snapshotUse.files ? snapshot!.files : held ? undefined : files.data;
  const info = SEARCH_ATTENTION_INFO[shown];
  const total = viewFiles?.reason === shown ? viewFiles.total : viewTotals?.totals[shown] ?? 0;
  const pages = Math.max(1, Math.ceil(total / PAGE_SIZE));
  // Retry can shrink the list; never stay on a page past its end.
  useEffect(() => {
    if (!held && page > pages) setPage(pages);
  }, [held, page, pages]);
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
  const showRetry = info.actionable && total > 0 && !allClear;
  // The Retry button stays focusable while it spins; if a Retry removes it,
  // focus moves to the status line instead of the page.
  const retryFocused = useRef(false);
  const statusRef = useRef<HTMLParagraphElement>(null);
  useEffect(() => {
    if (!showRetry && retryFocused.current) {
      retryFocused.current = false;
      statusRef.current?.focus();
    }
  }, [showRetry]);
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
            {!allClear && <Alert
              color={orange ? "orange" : "gray"}
              variant="light"
              icon={orange ? <IconAlertTriangle size={16} />
                : shown === "online_only" ? <IconCloud size={16} color={ONLINE_ONLY_ICON_COLOR} />
                : <IconCircleCheck size={16} />}
              p="xs"
            >
              <Group justify="space-between" wrap="nowrap" gap="sm" align="center">
                <Text size="sm" style={{ flex: 1, minWidth: 0 }}>{info.explanation}</Text>
                {showRetry && (
                  <Button
                    size="compact-sm"
                    variant="default"
                    leftSection={retryRunning ? <Loader size={14} /> : <IconRefresh size={14} />}
                    aria-busy={retryRunning}
                    disabled={scanning && !retryRunning}
                    onClick={() => { if (!retryRunning) retry.mutate(); }}
                    onFocus={() => { retryFocused.current = true; }}
                    onBlur={() => { retryFocused.current = false; }}
                    style={{ flex: "none" }}
                  >
                    Retry
                  </Button>
                )}
              </Group>
            </Alert>}
            {retry.isError && <Text size="xs" c="red">{retry.error.message}</Text>}
            {/* One fixed-height list area in every state, so the dialog never
                changes height while a Retry updates it. */}
            <ScrollArea h={360} offsetScrollbars>
              {allClear ? (
                <Stack align="center" justify="center" gap="xs" h={340}>
                  <IconCircleCheck size={28} color="var(--mantine-color-teal-6)" />
                  <Text size="sm">Every file in this location is indexed.</Text>
                </Stack>
              ) : total === 0 ? (
                <Text size="sm" c="dimmed" p="sm">No files here.</Text>
              ) : !viewFiles ? (
                <Group gap="xs" px="xs" py="sm"><Loader size="xs" /><Text size="sm" c="dimmed">Checking again…</Text></Group>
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
                    <Table.Tbody style={{ opacity: !snapshotUse.files && files.isPlaceholderData ? 0.55 : 1 }}>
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
              <Text ref={statusRef} tabIndex={-1} size="xs" c="dimmed" role="status" style={{ outline: "none" }}>
                {allClear ? statusText : total <= PAGE_SIZE
                  ? `${total.toLocaleString()} file${total === 1 ? "" : "s"}`
                  : `${((page - 1) * PAGE_SIZE + 1).toLocaleString()}–${Math.min(page * PAGE_SIZE, total).toLocaleString()} of ${total.toLocaleString()} files`}
                {!allClear && statusText && ` · ${statusText}`}
              </Text>
              {pages > 1 && <Pagination size="sm" total={pages} value={page} onChange={setPage} />}
            </Group>
          </>
        )}
      </Stack>
    </Modal>
  );
}
