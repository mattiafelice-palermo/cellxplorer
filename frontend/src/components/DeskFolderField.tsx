import { Button, Group, Paper, Stack, Text, TextInput, Title } from "@mantine/core";
import { IconFolderOpen } from "@tabler/icons-react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { lazy, Suspense, useState, type ReactNode } from "react";

import { get, put } from "../api";

const FolderPicker = lazy(() => import("./ImportFilesystemPickerModal").then((module) => ({ default: module.ImportFilesystemPickerModal })));

type DeskFolder = { folder: string | null };
export const DESK_FOLDER_QUERY = ["desk-folder"] as const;
export const saveDeskFolder = (folder: string) => put<DeskFolder>("/api/desk-links/folder", { folder });

/** Spec 139: where the Electrolyte Desk's cycler files are, typed or chosen. */
export function DeskFolderField({ value, onChange, onChoose = onChange, onEnter, error, disabled = false, action, onBrowsingChange }: {
  value: string;
  onChange: (value: string) => void;
  /** A folder picked in the chooser; by default the same as typing it. */
  onChoose?: (value: string) => void;
  onEnter?: () => void;
  error?: string | null;
  disabled?: boolean;
  action?: ReactNode;
  /** The chooser is a dialog of its own; the dialog under it must not answer Escape. */
  onBrowsingChange?: (open: boolean) => void;
}) {
  const [browsing, setBrowsing] = useState(false);
  const browse = (open: boolean) => { setBrowsing(open); onBrowsingChange?.(open); };
  return <>
    <TextInput
      label="Electrolyte Desk folder (optional)"
      description="Only needed when the cycler files are outside your File search locations and tracked folders."
      placeholder="Drive or network folder"
      value={value}
      error={error}
      disabled={disabled}
      onChange={(event) => onChange(event.currentTarget.value)}
      onKeyDown={(event) => { if (event.key === "Enter") onEnter?.(); }}
      // The buttons belong to the input, so an error below it does not move them.
      inputContainer={(input) => <Group gap="xs" wrap="nowrap" align="flex-end">
        <div style={{ flex: 1, minWidth: 0 }}>{input}</div>
        <Button variant="default" leftSection={<IconFolderOpen size={16} />} disabled={disabled} onClick={() => browse(true)}>Browse</Button>
        {action}
      </Group>}
    />
    {browsing && <Suspense fallback={<Text size="sm">Opening folder chooser…</Text>}>
      <FolderPicker opened loading={false} mode="folder" folderPurpose="source" initialPath={value || null}
        onClose={() => browse(false)} onFolderConfirm={(folder) => { onChoose(folder); browse(false); }} />
    </Suspense>}
  </>;
}

/** Settings → File search: the same folder the link dialog asks for. */
export function DeskFolderSettings() {
  const queryClient = useQueryClient();
  const saved = useQuery({ queryKey: DESK_FOLDER_QUERY, queryFn: () => get<DeskFolder>("/api/desk-links/folder") });
  const [draft, setDraft] = useState<string | null>(null);
  const save = useMutation({
    mutationFn: saveDeskFolder,
    onSuccess: (result) => { queryClient.setQueryData(DESK_FOLDER_QUERY, result); setDraft(null); },
  });
  const current = saved.data?.folder ?? "";
  const value = draft ?? current;
  const changed = value.trim() !== current;
  return <Stack gap="md">
    <Title order={4}>Electrolyte Desk</Title>
    <Paper withBorder p="md"><DeskFolderField value={value} disabled={!saved.data || save.isPending}
      error={save.isError ? save.error.message : saved.isError ? "The saved folder could not be loaded." : null}
      onChange={(next) => { setDraft(next); save.reset(); }}
      onChoose={(folder) => { setDraft(folder); save.mutate(folder); }}
      onEnter={() => changed && save.mutate(value)}
      action={<Button disabled={!changed} loading={save.isPending} onClick={() => save.mutate(value)}>Save</Button>} /></Paper>
  </Stack>;
}
