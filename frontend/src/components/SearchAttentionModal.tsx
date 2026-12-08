import {
  Alert, Button, Group, Loader, Modal, Pagination, ScrollArea, SegmentedControl, Stack, Table, Text,
} from "@mantine/core";
import { IconAlertTriangle, IconCircleCheck, IconCloud, IconInfoCircle, IconRefresh } from "@tabler/icons-react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useEffect, useRef, useState } from "react";

import { get, post } from "../api";
import {
  attentionFileFolder, attentionKeepsWaiting, attentionRelativeFolder, attentionTotalsUsable, defaultAttentionReason,
  formatAttentionSize, SEARCH_ATTENTION_INFO, visibleAttentionReasons, type SearchAttentionReason, type SearchAttentionResult,
} from "../searchAttention";
import { ONLINE_ONLY_ICON_COLOR } from "../cloudFiles";

const PAGE_SIZE = 50;

/**
 * Spec 129 F: the files of one search location that are not fully indexed,
 * grouped by reason, with Retry where the user can act. Damaged files
 * (Spec 131 D) are listed in a gray group without Retry.
 *
 * While the location is checked (a scan, or a Retry), the counts are live and
 * the list area says the files are being checked; the rows come back when the
 * check ends. A scan first moves the files it reads again to "Waiting", so
 * rows drawn mid-scan would be misleading.
 */
export function SearchAttentionModal({
  rootId, rootPath, scanning, paused = false, onClose, onExited,
}: {
  rootId: string | null;
  rootPath: string;
  /** The location is queued or being scanned. */
  scanning: boolean;
  /** Indexing is paused: a Retry waits until it resumes. */
  paused?: boolean;
  onClose: () => void;
  /** Called once the dialog has finished closing. */
  onExited?: () => void;
}) {
  const queryClient = useQueryClient();
  const [reason, setReason] = useState<SearchAttentionReason | null>(null);
  const [reasonChosen, setReasonChosen] = useState(false);
  const [page, setPage] = useState(1);
  const [retried, setRetried] = useState(false);
  // A Retry scan can be queued and finish between two settings polls, so the
  // list keeps polling for a while after Retry even if no scan is seen.
  const [awaitingScan, setAwaitingScan] = useState(false);
  // After any scan the list saw (or a Retry), files still waiting for their
  // header keep it polling, within attentionKeepsWaiting's limit.
  const [followWaiting, setFollowWaiting] = useState(false);
  const [waitingAfterScan, setWaitingAfterScan] = useState(false);
  const checking = scanning || awaitingScan || (waitingAfterScan && !paused);

  // Set during render, so the first render of a new opening already knows
  // which location it is for and that cached totals predate it.
  const openedFor = useRef<string | null>(null);
  const openedAt = useRef(0);
  if (openedFor.current !== rootId) {
    openedFor.current = rootId;
    openedAt.current = Date.now();
  }
  const pendingSeen = useRef({ count: -1, unchanged: 0 });
  const focusInside = useRef(false);
  useEffect(() => {
    setReason(null);
    setReasonChosen(false);
    setPage(1);
    setRetried(false);
    setAwaitingScan(false);
    setFollowWaiting(false);
    setWaitingAfterScan(false);
    pendingSeen.current = { count: -1, unchanged: 0 };
    focusInside.current = false;
    retry.reset();
    // eslint-disable-next-line react-hooks/exhaustive-deps -- only a new location resets the list
  }, [rootId]);

  // When a check ends, both lists are read again.
  const wasScanning = useRef(scanning);
  useEffect(() => {
    if (wasScanning.current && !scanning) {
      setAwaitingScan(false);
      setFollowWaiting(true);
      pendingSeen.current = { count: -1, unchanged: 0 };
    }
    wasScanning.current = scanning;
  }, [scanning]);
  useEffect(() => {
    if (!awaitingScan) return;
    const timer = window.setTimeout(() => setAwaitingScan(false), 20_000);
    return () => window.clearTimeout(timer);
  }, [awaitingScan]);
  // Totals read before a check ended may still be its half-done counts.
  const wasChecking = useRef(checking);
  const checkEndedAt = useRef(0);
  useEffect(() => {
    if (wasChecking.current && !checking) {
      checkEndedAt.current = Date.now();
      void queryClient.invalidateQueries({ queryKey: ["search-attention", rootId] });
    }
    wasChecking.current = checking;
  }, [checking, queryClient, rootId]);

  const totals = useQuery({
    queryKey: ["search-attention", rootId, "totals"],
    queryFn: () => get<SearchAttentionResult>(`/api/import-search/roots/${encodeURIComponent(rootId ?? "")}/attention`),
    enabled: rootId !== null,
    refetchInterval: checking ? 2000 : false,
  });
  const counts = attentionTotalsUsable(totals.dataUpdatedAt, openedAt.current) ? totals.data?.totals : undefined;
  useEffect(() => {
    if (!followWaiting || !counts) return;
    const seen = pendingSeen.current;
    seen.unchanged = counts.pending === seen.count ? seen.unchanged + 1 : 0;
    seen.count = counts.pending;
    setWaitingAfterScan(attentionKeepsWaiting(seen));
  }, [counts, followWaiting]);

  // The reason shown: the user's pick, else the first non-empty reason. While
  // a check runs it stays put; once the check ends it moves on by itself only
  // when it emptied and the user did not pick it.
  // (The ref read marks the render where a check ended, before its effect.)
  const settled = !checking && !(wasChecking.current && !checking) && totals.dataUpdatedAt > checkEndedAt.current;
  const emptied = reason !== null && !reasonChosen && settled && Boolean(counts) && counts![reason] === 0;
  const shown = reason !== null && !emptied ? reason : defaultAttentionReason(counts);
  useEffect(() => {
    if (!counts || reasonChosen || (reason !== null && !settled)) return;
    if (reason === null || counts[reason] === 0) {
      const next = defaultAttentionReason(counts);
      if (next !== reason) {
        setReason(next);
        setPage(1);
      }
    }
  }, [counts, reason, reasonChosen, settled]);

  const files = useQuery({
    queryKey: ["search-attention", rootId, shown, page],
    queryFn: () => get<SearchAttentionResult>(
      `/api/import-search/roots/${encodeURIComponent(rootId ?? "")}/attention?reason=${shown}&offset=${(page - 1) * PAGE_SIZE}&limit=${PAGE_SIZE}`,
    ),
    enabled: rootId !== null && Boolean(counts) && !checking,
    // Another page or reason of this location keeps its rows dimmed while
    // the next loads; another location's rows never show here.
    placeholderData: (previous, previousQuery) => (previousQuery?.queryKey[1] === rootId ? previous : undefined),
  });

  // A Retry answered after the list moved to another location is ignored.
  const retry = useMutation({
    mutationFn: (root: string) => post("/api/import-search/refresh", { root_id: root }),
    onSuccess: (_data, root) => {
      if (root !== openedFor.current) return;
      setRetried(true);
      setAwaitingScan(true);
      setFollowWaiting(true);
      pendingSeen.current = { count: -1, unchanged: 0 };
      void queryClient.invalidateQueries({ queryKey: ["file-search-settings"] });
      void queryClient.invalidateQueries({ queryKey: ["search-attention", rootId] });
    },
  });

  const info = SEARCH_ATTENTION_INFO[shown];
  const rows = !checking && files.data?.reason === shown ? files.data : undefined;
  const total = rows ? rows.total : counts?.[shown] ?? 0;
  const pages = Math.max(1, Math.ceil(total / PAGE_SIZE));
  // Retry can shrink the list; never stay on a page past its end.
  useEffect(() => {
    if (!checking && page > pages) setPage(pages);
  }, [checking, page, pages]);
  const tabReasons = visibleAttentionReasons(counts, shown);
  // Every file indexed (a Retry that fixed the last one): no reason to show.
  const allClear = !checking && Boolean(counts) && Object.values(counts!).every((count) => count === 0);
  // During a check an actionable reason stays orange with Retry spinning,
  // even while its files wait to be read again.
  const orange = info.actionable && (checking || total > 0);
  const retryRunning = retry.isPending || (checking && !paused);
  const showRetry = orange && !allClear;

  // The Retry button stays focusable while it spins. When an update removes
  // the focused element (Retry, or the reason tabs), focus goes to the
  // dialog's close button, so it never falls to the page behind the dialog.
  const contentRef = useRef<HTMLDivElement>(null);
  useEffect(() => {
    if (rootId === null || !focusInside.current || document.activeElement !== document.body) return;
    const dialog = contentRef.current?.closest<HTMLElement>('[role="dialog"]');
    (dialog?.querySelector<HTMLElement>(".mantine-Modal-close") ?? dialog)?.focus();
  });

  const statusText = retry.isPending || (checking && !paused) ? "Checking again…"
    : checking || (paused && retried) ? "Indexing is paused. Retry runs when it resumes."
    : !retried ? null
    : files.isError ? "The list could not be read again."
    : "Checked again.";
  const statusFailed = statusText === "The list could not be read again.";

  return (
    <Modal
      opened={rootId !== null}
      onClose={onClose}
      onExitTransitionEnd={onExited}
      title={allClear ? "All files indexed" : "Files not fully indexed"}
      size="xl"
    >
      <Stack gap="sm" ref={contentRef} onFocusCapture={() => { focusInside.current = true; }}>
        <Text size="sm" c="dimmed" style={{ overflowWrap: "anywhere" }}>{rootPath}</Text>
        {totals.isError && !counts ? (
          <Alert color="red" title="The file list could not be loaded">
            <Group gap="xs">
              <Text size="sm">{totals.error.message}</Text>
              <Button size="compact-sm" variant="default" onClick={() => void totals.refetch()}>Retry</Button>
            </Group>
          </Alert>
        ) : !counts ? (
          // The list area at its usual height, with one loader, until the
          // first totals read since opening arrive.
          <ScrollArea h={360} offsetScrollbars>
            <Group gap="xs" px="xs" py="sm" role="status"><Loader size="xs" /><Text size="sm" c="dimmed">Loading files…</Text></Group>
          </ScrollArea>
        ) : (
          <>
            {tabReasons.length > 1 && !allClear && <SegmentedControl
              fullWidth
              value={shown}
              onChange={(value) => { setReason(value as SearchAttentionReason); setReasonChosen(true); setPage(1); }}
              data={tabReasons.map((item) => ({
                value: item,
                label: `${SEARCH_ATTENTION_INFO[item].label} (${(counts[item] ?? 0).toLocaleString()})`,
              }))}
            />}
            {!allClear && <Alert
              color={orange ? "orange" : "gray"}
              variant="light"
              icon={orange ? <IconAlertTriangle size={16} />
                : shown === "online_only" ? <IconCloud size={16} color={ONLINE_ONLY_ICON_COLOR} />
                : shown === "damaged" ? <IconInfoCircle size={16} />
                : <IconCircleCheck size={16} />}
              p="xs"
            >
              <Group justify="space-between" wrap="nowrap" gap="sm" align="center">
                <Text size="sm" style={{ flex: 1, minWidth: 0 }}>{info.explanation}</Text>
                {showRetry && (
                  <Button
                    size="compact-sm"
                    variant="default"
                    leftSection={retryRunning ? <Loader size={14} color="currentColor" /> : <IconRefresh size={14} />}
                    aria-busy={retryRunning}
                    disabled={checking && !retryRunning}
                    onClick={() => { if (!retryRunning && rootId !== null) retry.mutate(rootId); }}
                    style={{ flex: "none" }}
                  >
                    Retry
                  </Button>
                )}
              </Group>
            </Alert>}
            {retry.isError && <Text size="xs" c="red">{retry.error.message}</Text>}
            {/* One fixed-height list area in every state, so the dialog keeps
                its height while a check runs. */}
            <ScrollArea h={360} offsetScrollbars>
              {allClear ? (
                <Stack align="center" justify="center" gap="xs" h={340}>
                  <IconCircleCheck size={28} color="var(--mantine-color-teal-6)" />
                  <Text size="sm">Nothing in this location needs attention.</Text>
                </Stack>
              ) : checking ? (
                <Text size="sm" c="dimmed" p="sm">These files are being checked. The list updates when the check ends.</Text>
              ) : total === 0 ? (
                <Text size="sm" c="dimmed" p="sm">No files here.</Text>
              ) : !rows && files.isError ? (
                <Text size="sm" c="red" p="sm">The file list could not be loaded: {files.error.message}</Text>
              ) : !rows ? (
                <Group gap="xs" px="xs" py="sm"><Loader size="xs" /><Text size="sm" c="dimmed">Loading files…</Text></Group>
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
                  <Table.Tbody style={{ opacity: files.isPlaceholderData ? 0.55 : 1 }}>
                    {rows.files.map((file) => (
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
            {/* The status shares the footer line with the count, so it never
                changes the dialog's height. */}
            {!allClear && (
              <Group justify="space-between">
                <Text size="xs" c="dimmed" role="status">
                  {total <= PAGE_SIZE || checking
                    ? `${total.toLocaleString()} file${total === 1 ? "" : "s"}`
                    : `${((page - 1) * PAGE_SIZE + 1).toLocaleString()}–${Math.min(page * PAGE_SIZE, total).toLocaleString()} of ${total.toLocaleString()} files`}
                  {statusText && " · "}
                  {statusText && <Text span inherit c={statusFailed ? "red" : undefined}>{statusText}</Text>}
                </Text>
                {pages > 1 && !checking && <Pagination size="sm" total={pages} value={page} onChange={setPage} />}
              </Group>
            )}
          </>
        )}
      </Stack>
    </Modal>
  );
}
