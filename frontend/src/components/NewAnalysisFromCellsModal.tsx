import { Alert, Button, Group, Modal, Stack, Text } from "@mantine/core";
import { IconInfoCircle } from "@tabler/icons-react";
import { useMutation, useQueryClient } from "@tanstack/react-query";
import { useEffect, useState } from "react";
import { useNavigate } from "react-router-dom";

import { ApiError, post, type AnalysisFull } from "../api";
import { excludedReplicateGroupsNote } from "../cellAnalysisCreate";
import { SelectInitialTitleInput } from "../features/analyses/SelectInitialTitleInput";

export function createAnalysisForCells(title: string, entries: { kind: "cell"; ref_id: number }[]) {
  return post<AnalysisFull>("/api/analyses", { title, folder_id: null, entries });
}

/**
 * Spec 129 C: name and create an analysis whose samples are the Cells selected
 * in the Cell database, then open it in the editor.
 */
export function NewAnalysisFromCellsModal({
  opened,
  onClose,
  defaultName,
  entries,
  excludedGroupCount,
}: {
  opened: boolean;
  onClose: () => void;
  defaultName: string;
  entries: { kind: "cell"; ref_id: number }[];
  excludedGroupCount: number;
}) {
  const qc = useQueryClient();
  const navigate = useNavigate();
  const [name, setName] = useState(defaultName);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    if (!opened) return;
    setName(defaultName);
    setError(null);
  }, [opened, defaultName]);

  const create = useMutation({
    mutationFn: (title: string) => createAnalysisForCells(title, entries),
    onSuccess: (analysis) => {
      qc.invalidateQueries({ queryKey: ["analyses"] });
      qc.invalidateQueries({ queryKey: ["tree"] });
      onClose();
      navigate(`/analyses/${analysis.id}`);
    },
    onError: (e: Error) => {
      setError(e instanceof ApiError && e.status === 409
        ? "An analysis with this name already exists. Choose another name."
        : e.message);
    },
  });

  const trimmed = name.trim();
  const submit = () => {
    if (!trimmed || create.isPending || !entries.length) return;
    create.mutate(trimmed);
  };
  const note = excludedReplicateGroupsNote(excludedGroupCount);
  const count = entries.length;

  return (
    <Modal
      opened={opened}
      onClose={create.isPending ? () => undefined : onClose}
      title="New analysis"
      size="md"
    >
      {opened && (
        <Stack gap="sm">
          <Text size="sm" c="dimmed">
            {count === 1
              ? "The selected Cell becomes the analysis sample."
              : `The ${count} selected Cells become the analysis samples.`}
          </Text>
          <SelectInitialTitleInput
            label="Title"
            value={name}
            error={error}
            onChange={(event) => {
              setName(event.currentTarget.value);
              setError(null);
            }}
            onKeyDown={(event) => {
              if (event.key === "Enter") submit();
            }}
          />
          {note && (
            <Alert color="gray" variant="light" icon={<IconInfoCircle size={16} />} p="xs">
              <Text size="sm">{note}</Text>
            </Alert>
          )}
          <Group justify="flex-end" gap="sm">
            <Button variant="default" onClick={onClose} disabled={create.isPending}>
              Cancel
            </Button>
            <Button onClick={submit} loading={create.isPending} disabled={!trimmed || !count}>
              Create and open
            </Button>
          </Group>
        </Stack>
      )}
    </Modal>
  );
}
