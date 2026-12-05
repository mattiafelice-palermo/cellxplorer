import { Alert, Button, Checkbox, Collapse, Group, List, Loader, Modal, Select, Stack, Text, UnstyledButton } from "@mantine/core";
import { notifications } from "@mantine/notifications";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useEffect, useMemo, useState } from "react";

import {
  CellMergePreview,
  CellSummary,
  get,
  mergeCellFrom,
  previewCellMerge,
} from "../api";
import {
  MERGE_EXPLANATION,
  acceptedFindingCodes,
  confirmationKey,
  confirmedFindingIds,
  earlierGroupForced,
  earlierGroupOpen,
  entryLabel,
  mergeFoldersText,
  mergeNotesText,
  mergeConfirmState,
  mergeFindingColor,
  mergeFindingText,
  mergeFindingTitle,
  mergeGapText,
  mergeSuccessMessage,
  otherCellChoices,
  splitMergeFindings,
} from "../cellMergePolicy";
import {
  invalidateAnalysisQueries,
  invalidateSourceScientificQueries,
} from "../features/analyses/workspace/analysisQueryCache";

/** Spec 126.17: merge a separately imported continuation cell into this cell, after a visible check. */
export function MergeCellModal({
  opened,
  cell,
  onClose,
  onMerged,
}: {
  opened: boolean;
  cell: { id: number; name: string };
  onClose: () => void;
  onMerged: () => void;
}) {
  const queryClient = useQueryClient();
  const [otherId, setOtherId] = useState<string | null>(null);
  // The tick belongs to the set of confirmation findings it was given for; new findings need it again.
  const [acknowledgedFor, setAcknowledgedFor] = useState<string | null>(null);
  const [showEarlier, setShowEarlier] = useState(false);

  const cells = useQuery({
    queryKey: ["cells", ""],
    queryFn: () => get<CellSummary[]>("/api/cells"),
    enabled: opened,
    staleTime: 60_000,
  });
  const choices = useMemo(() => otherCellChoices(cells.data ?? [], cell.id), [cells.data, cell.id]);

  useEffect(() => {
    if (!opened) {
      setOtherId(null);
      setAcknowledgedFor(null);
    }
  }, [opened]);
  useEffect(() => {
    setAcknowledgedFor(null);
    setShowEarlier(false);
  }, [otherId]);

  const preview = useQuery<CellMergePreview>({
    queryKey: ["cell-merge-preview", cell.id, otherId],
    queryFn: () => previewCellMerge(cell.id, Number(otherId)),
    enabled: opened && otherId !== null,
    // Sources of the other cell may still be preparing; ask again until the check is complete.
    refetchInterval: (query) => (query.state.data && !query.state.data.inspection_complete ? 3000 : false),
    retry: false,
  });
  // When the check could not be refreshed, the old answer is not shown and nothing can be confirmed.
  const shown = otherId === null || preview.isError ? undefined : preview.data;
  const currentKey = confirmationKey(shown);
  const acknowledged = acknowledgedFor !== null && acknowledgedFor === currentKey;
  const state = mergeConfirmState(shown, acknowledged);
  const gap = shown ? mergeGapText(shown) : null;
  const notesText = shown ? mergeNotesText(shown) : null;
  const groups = shown ? splitMergeFindings(shown) : null;
  // A confirmation finding the tick covers is never left hidden.
  const earlierOpen = groups ? earlierGroupOpen(groups.alreadyInCell, showEarlier) : false;

  const merge = useMutation({
    mutationFn: () =>
      mergeCellFrom(
        cell.id,
        Number(otherId),
        shown ? acceptedFindingCodes(shown) : [],
        shown ? confirmedFindingIds(shown) : [],
      ),
    onSuccess: (result) => {
      notifications.show({ message: mergeSuccessMessage(result), color: result.note ? "orange" : "teal" });
      for (const key of ["cells", "files", "tree", "analyses", "replicate-groups", "analysis-database-thumbnail", "activity", "background-jobs", "source-check-job"]) {
        void queryClient.invalidateQueries({ queryKey: [key] });
      }
      void queryClient.invalidateQueries({ queryKey: ["cell", cell.id] });
      queryClient.removeQueries({ queryKey: ["cell", result.removed_cell.id] });
      queryClient.removeQueries({ queryKey: ["cell-merge-preview"] });
      void invalidateAnalysisQueries(queryClient);
      void invalidateSourceScientificQueries(queryClient, { cellIds: [cell.id, result.removed_cell.id] });
      onMerged();
      onClose();
    },
    onError: (error: Error) => {
      void queryClient.invalidateQueries({ queryKey: ["cell-merge-preview"] });
      notifications.show({ message: error.message, color: "red" });
    },
  });

  return (
    <Modal
      opened={opened}
      onClose={() => {
        if (!merge.isPending) onClose();
      }}
      closeOnClickOutside={!merge.isPending}
      closeOnEscape={!merge.isPending}
      withCloseButton={!merge.isPending}
      title="Merge another cell into this one"
      size="lg"
    >
      <Stack gap="sm">
        <Text size="sm">{MERGE_EXPLANATION}</Text>
        <Select
          label="Cell to merge into this one"
          placeholder={cells.isPending ? "Loading cells…" : "Search cells"}
          searchable
          limit={50}
          clearable
          nothingFoundMessage="No other cell found"
          data={choices}
          value={otherId}
          onChange={setOtherId}
          disabled={merge.isPending}
        />
        {otherId !== null && preview.isPending && (
          <Group gap="xs"><Loader size="xs" /><Text size="xs" c="dimmed">Checking the continuation…</Text></Group>
        )}
        {preview.isError && (
          <Alert color="red">{preview.error instanceof Error ? preview.error.message : "The merge could not be checked."}</Alert>
        )}
        {shown && groups && (
          <Stack gap="xs">
            <Text size="sm" fw={600}>
              {shown.moves_sources.length} source{shown.moves_sources.length === 1 ? "" : "s"} of {shown.other.name} would follow {shown.cell.name}
            </Text>
            <List size="xs" spacing={2}>
              {shown.moves_sources.map((source) => <List.Item key={source.source_file_id}>{source.filename}</List.Item>)}
            </List>
            {gap && <Text size="xs" c="dimmed">Time between the last point of this cell and the first point of {shown.other.name}: {gap}.</Text>}
            {state.preparing && <Alert color="gray">Preparing the sources for the check… this updates by itself.</Alert>}
            {shown.status_change && <Alert color="orange">{shown.status_change}</Alert>}
            {mergeFoldersText(shown) && <Alert color="gray">{mergeFoldersText(shown)}</Alert>}
            {notesText && (
              <Alert color="gray" title={notesText.title}>
                {notesText.body && <Text size="xs" style={{ whiteSpace: "pre-wrap" }}>{notesText.body}</Text>}
              </Alert>
            )}
            {groups.involvingMoved.map((finding) => (
              <Alert key={finding.id} color={mergeFindingColor(finding.severity)} title={mergeFindingTitle(finding.severity)}>
                {mergeFindingText(finding)}
              </Alert>
            ))}
            {groups.alreadyInCell.length > 0 && (
              <Stack gap={4}>
                {earlierGroupForced(groups.alreadyInCell) ? (
                  <Text size="xs" c="dimmed">Already in this cell ({groups.alreadyInCell.length})</Text>
                ) : (
                  <UnstyledButton
                    onClick={() => setShowEarlier((value) => !value)}
                    aria-expanded={earlierOpen}
                    aria-controls="merge-earlier-findings"
                  >
                    <Text size="xs" c="dimmed">
                      {earlierOpen ? "Hide" : "Show"} already in this cell ({groups.alreadyInCell.length})
                    </Text>
                  </UnstyledButton>
                )}
                <Collapse in={earlierOpen} id="merge-earlier-findings">
                  <Stack gap="xs">
                    {groups.alreadyInCell.map((finding) => (
                      <Alert key={finding.id} color={mergeFindingColor(finding.severity)} title={mergeFindingTitle(finding.severity)}>
                        {mergeFindingText(finding)}
                      </Alert>
                    ))}
                  </Stack>
                </Collapse>
              </Stack>
            )}
            {shown.entries_not_kept && shown.entries_not_kept.length > 0 && (
              <Alert color="gray" title="These entries of the merged cell are not kept">
                <Text size="xs">
                  {shown.entries_not_kept.map((entry) => entryLabel(entry.key)).join(", ")} differ from this cell's values; this cell's values stay.
                </Text>
              </Alert>
            )}
            {state.blockers.length > 0 && (
              <Alert color="red" title="This merge cannot go ahead">
                <List size="xs" spacing={2}>
                  {state.blockers.map((reason) => <List.Item key={reason}>{reason}</List.Item>)}
                </List>
              </Alert>
            )}
            {state.needsTick && (
              <Checkbox
                size="xs"
                label="I checked these findings"
                checked={acknowledged}
                onChange={(event) => setAcknowledgedFor(event.currentTarget.checked ? currentKey : null)}
              />
            )}
          </Stack>
        )}
        <Group justify="flex-end">
          <Button variant="default" onClick={onClose} disabled={merge.isPending}>Cancel</Button>
          <Button color="red" disabled={!state.canConfirm} loading={merge.isPending} onClick={() => merge.mutate()}>
            Merge and remove the empty cell
          </Button>
        </Group>
      </Stack>
    </Modal>
  );
}
