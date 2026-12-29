import { Alert, Badge, Button, Checkbox, Group, Loader, Modal, Paper, Stack, Text } from "@mantine/core";
import { notifications } from "@mantine/notifications";
import { IconAlertTriangle, IconCloud } from "@tabler/icons-react";
import { useQueryClient } from "@tanstack/react-query";
import { useEffect, useRef, useState } from "react";

import { ApiError, get, post, type BackgroundJob, type ImportInspectResult } from "../api";
import { ONLINE_ONLY_ICON_COLOR } from "../cloudFiles";
import {
  analysisCellCount, changedCellName, committedCellIds, DESK_STATUS, deskAnalysisEntries, deskCellDetails, deskImportPlan,
  deskRegistrationCells, notYetInspected, onlineOnlyChoiceLabel, onlineOnlyFiles, pathsToImport, unreadableFiles,
  withInspected, withUnreadableFiles, type DeskAnswer, type DeskCell, type InspectedFiles,
} from "../deskLink";
import { SelectInitialTitleInput } from "../features/analyses/SelectInitialTitleInput";
import { newImportJobToken } from "../importProgress";
import { useImportJobProgress } from "../useImportJobProgress";
import { DESK_FOLDER_QUERY, DeskFolderField, saveDeskFolder } from "./DeskFolderField";
import { ImportProgressPanel } from "./ImportProgressPanel";
import { createAnalysisForCells } from "./NewAnalysisFromCellsModal";

type Phase = "list" | "check" | "inspect" | "register" | "create";
type Entries = { kind: "cell"; ref_id: number }[];

const NAME_TAKEN = "An analysis with this name already exists. Choose another name.";
const messageOf = (error: unknown) => (error instanceof Error ? error.message : String(error));
const jobByToken = (token: string) => `/api/background-jobs/by-token/${encodeURIComponent(token)}`;

function DeskCellRow({ cell, first }: { cell: DeskCell; first: boolean }) {
  const status = DESK_STATUS[cell.status];
  const details = deskCellDetails(cell);
  const renamed = changedCellName(cell);
  const note = [cell.reason, renamed && `A Cell already has this file's name. The new Cell will be “${renamed}”.`].filter(Boolean).join(" ");
  return (
    <Stack gap={2} px="sm" py={6} role="listitem"
      style={{ borderTop: first ? undefined : "1px solid var(--mantine-color-default-border)" }}>
      <Group gap="sm" wrap="nowrap" justify="space-between">
        <Group gap="xs" wrap="nowrap" style={{ flex: 1, minWidth: 0 }}>
          <Text size="sm" truncate title={cell.file} style={{ minWidth: 0 }}>{cell.sample}</Text>
          {details && <Text size="xs" c="dimmed" truncate title={details} style={{ flexShrink: 0, maxWidth: "45%" }}>{details}</Text>}
        </Group>
        {cell.status === "searching"
          ? <Group gap={6} wrap="nowrap" style={{ flexShrink: 0 }}><Loader size={12} color="gray" /><Text size="xs" c="dimmed">{status.label}</Text></Group>
          : <Badge size="sm" variant="light" color={status.color} style={{ flexShrink: 0 }}
              leftSection={cell.status === "online_only" ? <IconCloud size={12} color={ONLINE_ONLY_ICON_COLOR} aria-hidden="true" /> : undefined}>
              {status.label}
            </Badge>}
      </Group>
      {note && <Text size="xs" c="dimmed" style={{ overflowWrap: "anywhere" }}>{note}</Text>}
    </Stack>
  );
}

function DeskNewAnalysisBody({ link, onClose, onCreated, onBusyChange, onBrowsingChange, closeRequest }: {
  link: string;
  onClose: () => void;
  onCreated: (analysisId: number) => void;
  onBusyChange: (busy: boolean) => void;
  onBrowsingChange: (open: boolean) => void;
  closeRequest: { current: () => void };
}) {
  const qc = useQueryClient();
  const [answer, setAnswer] = useState<DeskAnswer | null>(null);
  const [linkError, setLinkError] = useState<string | null>(null);
  const [cells, setCells] = useState<DeskCell[]>([]);
  const [locating, setLocating] = useState(false);
  const [name, setName] = useState("");
  const [nameError, setNameError] = useState<string | null>(null);
  const [folder, setFolder] = useState("");
  const [folderError, setFolderError] = useState<string | null>(null);
  const [downloadOnline, setDownloadOnline] = useState(false);
  const [phase, setPhase] = useState<Phase>("list");
  const [problem, setProblem] = useState<string | null>(null);
  const [inspectToken, setInspectToken] = useState<string | null>(null);
  const [registerJob, setRegisterJob] = useState<BackgroundJob | null>(null);
  // Kept when only creating the analysis failed, so nothing is imported twice.
  const [imported, setImported] = useState<Entries | null>(null);
  const inspected = useRef<InspectedFiles>(new Map());
  // Aborted when the user cancels or another link takes over.
  const running = useRef<AbortController | null>(null);
  const closedWhileImporting = useRef(false);
  const inspectJob = useImportJobProgress(inspectToken, phase === "inspect");

  const locate = async ({ signal, notice = null }: { signal?: AbortSignal; notice?: string | null } = {}) => {
    setLocating(true);
    setProblem(notice);
    try {
      const found = await post<DeskAnswer>("/api/desk-links/locate", { link }, { signal });
      inspected.current = new Map();
      setCells(found.cells);
      setDownloadOnline(false);
    } catch (error) {
      if (signal?.aborted) return;
      setCells((current) => current.map((cell) => cell.status === "searching"
        ? { ...cell, status: "not_found", reason: "The files could not be looked for." } : cell));
      setProblem(notice ?? messageOf(error));
    }
    setLocating(false);
  };

  useEffect(() => {
    const reading = new AbortController();
    void (async () => {
      try {
        const first = await post<DeskAnswer>("/api/desk-links/read", { link }, { signal: reading.signal });
        setAnswer(first);
        setName(first.name);
        setFolder(first.folder ?? "");
        setCells(first.cells);
        if (first.cells.some((cell) => cell.status === "searching")) await locate({ signal: reading.signal });
      } catch (error) {
        if (!reading.signal.aborted) setLinkError(messageOf(error));
      }
    })();
    return () => reading.abort();
  }, [link]);

  const busy = phase !== "list";
  useEffect(() => {
    onBusyChange(busy);
    return () => onBusyChange(false);
  }, [busy, onBusyChange]);

  const checkAgain = async () => {
    if (locating || busy) return;
    setFolderError(null);
    if (folder.trim() !== (answer?.folder ?? "")) {
      try {
        const saved = await saveDeskFolder(folder);
        qc.setQueryData(DESK_FOLDER_QUERY, saved);
        setFolder(saved.folder ?? "");
        setAnswer((current) => current && { ...current, folder: saved.folder });
      } catch (error) {
        setFolderError(messageOf(error));
        return;
      }
    }
    setCells((current) => current.map((cell) => cell.status === "in_library" ? cell
      : { ...cell, status: "searching", reason: null, path: null, new_cell_name: null }));
    await locate();
  };

  const refreshLibrary = () => {
    for (const key of ["cells", "files", "tree", "replicate-groups", "analyses", "background-jobs", "activity"]) {
      void qc.invalidateQueries({ queryKey: [key] });
    }
  };

  const createAnalysis = async (title: string, entries: Entries) => {
    setPhase("create");
    try {
      const analysis = await createAnalysisForCells(title, entries);
      refreshLibrary();
      onClose();
      onCreated(analysis.id);
    } catch (error) {
      if (error instanceof ApiError && error.status === 409) setNameError(NAME_TAKEN);
      else setProblem(`The analysis could not be created: ${messageOf(error)}`);
      setPhase("list");
    }
  };

  /** Returns the samples, or null when the user has to decide again or cancelled. */
  const importCells = async (run: AbortController): Promise<Entries | null> => {
    const wanted = pathsToImport(cells, downloadOnline);
    const unread = notYetInspected(wanted, inspected.current);
    if (unread.length) {
      const token = newImportJobToken();
      setInspectToken(token);
      setPhase("inspect");
      const cancel = () => void post(`${jobByToken(token)}/cancel`).catch(() => undefined);
      run.signal.addEventListener("abort", cancel, { once: true });
      const sizes = new Map(cells.map((cell) => [cell.path, cell.size]));
      const result = await post<ImportInspectResult>("/api/imports/inspect-paths", {
        paths: unread,
        job_token: token,
        known_sizes: Object.fromEntries(unread.map((path) => [path, sizes.get(path) ?? 0])),
        keep_copies: true,
        // Only the files whose download the user agreed to in this dialog.
        allow_online_only_paths: downloadOnline ? onlineOnlyFiles(cells).paths : [],
      }, { signal: run.signal });
      run.signal.removeEventListener("abort", cancel);
      if (run.signal.aborted) return null;
      inspected.current = withInspected(inspected.current, result, unread);
      const unreadable = unreadableFiles(result);
      if (unreadable.length) {
        setCells(withUnreadableFiles(cells, unreadable));
        const count = unreadable.length;
        setProblem(`${count === 1 ? "1 file" : `${count} files`} could not be read. Nothing has been imported yet.`);
        return null;
      }
    }
    const plan = deskImportPlan(cells, downloadOnline, inspected.current);
    if (!plan) throw new Error("Some files were not checked. Try again.");
    let createdIds: number[] = [];
    if (plan.register.length) {
      const token = newImportJobToken();
      setRegisterJob(null);
      setPhase("register");
      await post("/api/imports/cells", {
        job_token: token, folder_ids: [], replicate_groups: [], cells: deskRegistrationCells(plan),
      });
      createdIds = await committedCellIds(
        () => get<BackgroundJob | null>(jobByToken(token)),
        () => new Promise((resolve) => window.setTimeout(resolve, 300)),
        setRegisterJob,
      );
      refreshLibrary();
    }
    if (run.signal.aborted) return null;
    const entries = deskAnalysisEntries(plan, createdIds);
    if (!entries) throw new Error("The cells were imported, but not all of them could be matched to the link. Create the analysis from the Cell database.");
    if (plan.register.length) {
      setImported(entries);
      setCells(cells.map((cell) => pathsToImport([cell], downloadOnline).length ? { ...cell, status: "in_library", reason: null } : cell));
    }
    return entries;
  };

  const submit = async () => {
    const title = name.trim();
    if (!title || busy || locating || !count) return;
    const run = new AbortController();
    running.current = run;
    setProblem(null);
    setNameError(null);
    if (imported) return createAnalysis(title, imported);
    setPhase("check");
    try {
      const { available } = await post<{ available: boolean }>("/api/desk-links/name-check", { title });
      if (run.signal.aborted) return;
      if (!available) setNameError(NAME_TAKEN);
      const entries = available ? await importCells(run) : null;
      if (entries) return await createAnalysis(title, entries);
    } catch (error) {
      if (run.signal.aborted) {
        // The dialog was closed during the import; its outcome still belongs to the user.
        if (closedWhileImporting.current) notifications.show({ color: "red", message: `The cells from Electrolyte Desk were not imported: ${messageOf(error)}` });
        return;
      }
      // Files, Cell names and the library itself may have changed since the list was made.
      setPhase("list");
      return locate({ notice: messageOf(error) });
    }
    setPhase("list");
  };

  const cancel = () => {
    if (phase === "create") return;
    if (phase === "register") {
      closedWhileImporting.current = true;
      notifications.show({ color: "orange", message: "The cells are still being imported. No analysis will be created." });
    }
    running.current?.abort();
    onClose();
  };
  closeRequest.current = cancel;

  if (linkError) {
    return (
      <Stack gap="md">
        <Alert color="red" icon={<IconAlertTriangle size={16} />} title="This link could not be opened">{linkError}</Alert>
        <Group justify="flex-end"><Button variant="default" onClick={onClose}>Close</Button></Group>
      </Stack>
    );
  }
  if (!answer) return <Group gap="xs" py="md" role="status"><Loader size="xs" /><Text size="sm" c="dimmed">Reading the link…</Text></Group>;

  const count = imported ? imported.length : analysisCellCount(cells, downloadOnline);
  const online = onlineOnlyFiles(cells);
  const leftOut = cells.filter((cell) => cell.status === "not_found" || cell.status === "ambiguous" || (cell.status === "online_only" && !downloadOnline)).length;
  const importing = phase === "inspect" || phase === "register";
  return (
    <Stack gap="sm">
      <SelectInitialTitleInput
        label="Name" required withAsterisk={false} maxLength={200}
        value={name} error={nameError} disabled={busy}
        onChange={(event) => { setName(event.currentTarget.value); setNameError(null); }}
        onKeyDown={(event) => { if (event.key === "Enter") void submit(); }}
      />
      {importing
        ? <Paper withBorder><ImportProgressPanel stage={phase} job={phase === "inspect" ? inspectJob.data : registerJob} /></Paper>
        : <Stack gap={4}>
            <Group justify="space-between" gap="xs">
              <Text size="sm" fw={500}>{cells.length === 1 ? "1 cell" : `${cells.length} cells`}</Text>
              {!locating && leftOut > 0 && <Text size="xs" c="dimmed">{leftOut} left out</Text>}
            </Group>
            <Paper withBorder>
              <div className="cx-vertical-scroll" role="list" aria-label="Cells in the link" aria-busy={locating}
                tabIndex={0} style={{ maxHeight: 300, overflowY: "auto" }}>
                {cells.map((cell, position) => <DeskCellRow key={cell.index} cell={cell} first={position === 0} />)}
              </div>
            </Paper>
          </Stack>}
      {!importing && !imported && online.paths.length > 0 && (
        <Checkbox size="sm" label={onlineOnlyChoiceLabel(online)} checked={downloadOnline} disabled={busy || locating}
          onChange={(event) => setDownloadOnline(event.currentTarget.checked)} />
      )}
      {!importing && !imported && !locating && cells.some((cell) => cell.status === "not_found") && (
        <DeskFolderField value={folder} error={folderError} disabled={busy} onBrowsingChange={onBrowsingChange}
          onChange={(value) => { setFolder(value); setFolderError(null); }} onEnter={() => void checkAgain()}
          action={<Button variant="default" disabled={busy} onClick={() => void checkAgain()}>Check again</Button>} />
      )}
      {problem && <Alert color="orange" p="xs" icon={<IconAlertTriangle size={16} />}>
        <Text size="sm" style={{ overflowWrap: "anywhere" }}>{imported ? `The cells were imported. ${problem}` : problem}</Text>
      </Alert>}
      <Group justify="flex-end" gap="sm">
        <Button variant="default" disabled={phase === "create"} onClick={cancel}>{imported && !busy ? "Close" : "Cancel"}</Button>
        <Button loading={busy} disabled={!name.trim() || locating || !count} onClick={() => void submit()}>
          Create analysis ({count === 1 ? "1 cell" : `${count} cells`})
        </Button>
      </Group>
    </Stack>
  );
}

/** Spec 139: confirms what an Electrolyte Desk link asks for before anything is imported or created. */
export function DeskNewAnalysisModal({ opened, request, onClose, onCreated, onBusyChange }: {
  opened: boolean;
  /** A new `id` for every link, so another link starts over. */
  request: { id: number; link: string };
  onClose: () => void;
  onCreated: (analysisId: number) => void;
  onBusyChange: (busy: boolean) => void;
}) {
  const [browsing, setBrowsing] = useState(false);
  const closeRequest = useRef<() => void>(onClose);
  return (
    <Modal opened={opened} onClose={() => closeRequest.current()} title="New analysis from Electrolyte Desk" size="lg"
      closeOnClickOutside={false} closeOnEscape={!browsing}>
      {/* The Modal unmounts it once it has closed, so its list stays while it fades out. */}
      <DeskNewAnalysisBody key={request.id} link={request.link} onClose={onClose} onCreated={onCreated}
        onBusyChange={onBusyChange} onBrowsingChange={setBrowsing} closeRequest={closeRequest} />
    </Modal>
  );
}
