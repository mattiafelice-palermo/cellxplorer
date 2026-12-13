import {
  Alert,
  Badge,
  Box,
  Button,
  Center,
  Checkbox,
  CloseButton,
  Group,
  Modal,
  Paper,
  Stack,
  Text,
  TextInput,
} from "@mantine/core";
import { modals } from "@mantine/modals";
import {
  IconDeviceFloppy,
  IconPalette,
  IconPencil,
  IconPhoto,
  IconSearch,
  IconTrash,
} from "@tabler/icons-react";
import { useEffect, useMemo, useRef, useState } from "react";

import type {
  AnalysisDraftPlot,
  AnalysisSpec,
  AnalysisTabKey,
  SavedAnalysisPlot,
} from "../../../../api";
import { draftAsSavedPlot, draftPlotFromWorkspace } from "../policies/analysisDraftPolicy";
import {
  SAVED_PLOT_NAME_MAX_LENGTH,
  shouldOpenSavedPlotCardFromKey,
  validateSavedPlotName,
} from "../policies/analysisPlotPolicy";
import {
  filterSavedPlots,
  pruneSavedPlotSelection,
  SAVED_PLOT_FILTER_THRESHOLD,
  SAVED_PLOT_VISIBLE_CARDS,
  savedPlotListMaxHeight,
  savedPlotSelectAllState,
  toggleAllSavedPlots,
  toggleSavedPlotSelection,
} from "../policies/savedPlotSelection";
import { DraftPlotCard } from "./DraftPlotCard";
import {
  SavedPlotPreview,
  SavedTimeCapacityPreview,
} from "./SavedPlotPreviews";

/**
 * The checkbox column of the header and of every card: the same width and a
 * line on its right, so the select-all box sits above the card boxes.
 */
const CHECKBOX_COLUMN_STYLE: React.CSSProperties = {
  width: 36,
  flexShrink: 0,
  display: "flex",
  alignItems: "center",
  justifyContent: "flex-start",
  borderRight: "1px solid var(--mantine-color-default-border)",
};

function tabLabel(tab: AnalysisTabKey): string {
  switch (tab) {
    case "cycles":
      return "Cycles";
    case "steps":
      return "Steps";
    case "dcir":
      return "DCIR";
    case "chargeability":
      return "Chargeability";
    case "crate":
      return "C-rate";
    case "recap":
      return "Recap";
    case "time_capacity":
      return "Time/capacity";
    case "settings":
      return "Settings";
    default:
      return tab;
  }
}

function TabDraftPlotCard({
  analysisId,
  tab,
  baseSpec,
  draft,
  liveUnsaved,
  allowPreviewGeneration,
  onOpen,
}: {
  analysisId: number;
  tab: AnalysisTabKey;
  baseSpec: AnalysisSpec;
  draft: AnalysisDraftPlot | null;
  liveUnsaved: boolean;
  allowPreviewGeneration: boolean;
  onOpen: () => void;
}) {
  const previewSource = useMemo(() => {
    if (liveUnsaved) {
      return draftPlotFromWorkspace(baseSpec, tab, draft?.name ?? null, draft?.updated_at ?? "1970-01-01T00:00:00.000Z");
    }
    return draft;
  }, [baseSpec, draft, liveUnsaved, tab]);

  const [stableDraft, setStableDraft] = useState(previewSource);
  useEffect(() => {
    if (!liveUnsaved) {
      setStableDraft(previewSource);
      return;
    }
    const timer = window.setTimeout(() => setStableDraft(previewSource), 700);
    return () => window.clearTimeout(timer);
  }, [liveUnsaved, previewSource]);

  const previewPlot = useMemo(
    () => (stableDraft ? draftAsSavedPlot(stableDraft) : null),
    [stableDraft],
  );

  const preview =
    previewPlot == null ? null : tab === "time_capacity" ? (
      <SavedTimeCapacityPreview
        analysisId={analysisId}
        baseSpec={baseSpec}
        plot={previewPlot}
        allowGeneration={allowPreviewGeneration}
      />
    ) : tab === "cycles" ||
      tab === "recap" ||
      tab === "dcir" ||
      tab === "steps" ||
      tab === "crate" ||
      tab === "chargeability" ? (
      <SavedPlotPreview
        analysisId={analysisId}
        baseSpec={baseSpec}
        plot={previewPlot}
        allowGeneration={allowPreviewGeneration}
      />
    ) : (
      <Center h={130}>
        <Text size="xs" c="dimmed">
          Draft preview
        </Text>
      </Center>
    );

  return (
    <DraftPlotCard
      draft={draft}
      liveUnsaved={liveUnsaved}
      activeTab={tab}
      preview={preview}
      onOpen={onOpen}
    />
  );
}


/** Mantine's `xs` spacing, the gap between saved-plot cards. */
const SAVED_PLOT_LIST_GAP = 10;

function savedPlotCardElements(list: HTMLElement | null): HTMLElement[] {
  return list ? Array.from(list.querySelectorAll<HTMLElement>("[data-saved-plot-id]")) : [];
}

export function SavedPlotsPanel({
  analysisId,
  activeTab,
  baseSpec,
  plots,
  activeSavedPlotId,
  activePlotDirty,
  onSaveNew,
  onOpen,
  onRename,
  onDelete,
  onExportImages,
  onApplyStyle,
  allowPreviewGeneration,
  hasSamples,
  canSaveNew,
  showSaveNew,
  draft,
  liveUnsaved,
  onOpenDraft,
}: {
  analysisId: number;
  activeTab: AnalysisTabKey;
  baseSpec: AnalysisSpec;
  plots: SavedAnalysisPlot[];
  activeSavedPlotId: string | null;
  activePlotDirty: boolean;
  onSaveNew: () => void;
  onOpen: (plot: SavedAnalysisPlot) => void;
  onRename: (plotId: string, name: string) => void;
  /** Spec 125 D3: one call, and one save, for every deleted plot. */
  /** False when nothing was deleted (for example while a save is in flight). */
  onDelete: (plotIds: string[]) => boolean | void;
  onExportImages?: (plots: SavedAnalysisPlot[]) => void;
  onApplyStyle?: (plots: SavedAnalysisPlot[]) => void;
  allowPreviewGeneration: boolean;
  hasSamples: boolean;
  canSaveNew: boolean;
  showSaveNew: boolean;
  draft: AnalysisDraftPlot | null;
  liveUnsaved: boolean;
  onOpenDraft: () => void;
}) {
  const tabPlots = useMemo(() => plots.filter((plot) => plot.tab === activeTab), [plots, activeTab]);
  const tabPlotKey = tabPlots.map((plot) => plot.id).join("|");
  const [filter, setFilter] = useState("");
  const filterAvailable = tabPlots.length > SAVED_PLOT_FILTER_THRESHOLD;
  const visiblePlots = useMemo(
    () => (filterAvailable ? filterSavedPlots(tabPlots, filter) : tabPlots),
    [filter, filterAvailable, tabPlots],
  );
  const visiblePlotKey = visiblePlots.map((plot) => plot.id).join("|");
  const shownIds = useMemo(() => (visiblePlotKey ? visiblePlotKey.split("|") : []), [visiblePlotKey]);
  const [selected, setSelected] = useState<ReadonlySet<string>>(() => new Set());
  const [selectionAnchor, setSelectionAnchor] = useState<string | null>(null);
  const selectedPlots = tabPlots.filter((plot) => selected.has(plot.id));
  const selectAllState = savedPlotSelectAllState(shownIds, selected);
  const listRef = useRef<HTMLDivElement>(null);
  const [cardHeight, setCardHeight] = useState(0);
  const [nearIds, setNearIds] = useState<ReadonlySet<string>>(() => new Set());
  const [generationPlotIds, setGenerationPlotIds] = useState<Set<string>>(new Set());
  const generationRef = useRef(generationPlotIds);
  const [renamePlot, setRenamePlot] = useState<SavedAnalysisPlot | null>(null);
  const [renameName, setRenameName] = useState("");
  const renameInputRef = useRef<HTMLInputElement>(null);
  const renameValidation = validateSavedPlotName(renameName);
  const focusRenameInput = () => {
    renameInputRef.current?.focus();
    renameInputRef.current?.select();
  };

  useEffect(() => {
    if (!renamePlot) return;
    const frame = window.requestAnimationFrame(focusRenameInput);
    return () => window.cancelAnimationFrame(frame);
  }, [renamePlot]);

  // Selection and the filter belong to one visit of one tab: the editor
  // mounts a new panel each time a tab is shown, so they start empty.
  useEffect(() => {
    setSelected((current) => pruneSavedPlotSelection(current, tabPlotKey ? tabPlotKey.split("|") : []));
  }, [tabPlotKey]);

  const closeRename = () => {
    setRenamePlot(null);
    setRenameName("");
  };

  const submitRename = () => {
    if (!renamePlot || renameValidation.error) return;
    onRename(renamePlot.id, renameValidation.value);
    closeRename();
  };

  // D1: the list shows four and a half cards, measured from the first card.
  useEffect(() => {
    const first = savedPlotCardElements(listRef.current)[0];
    if (!first || typeof ResizeObserver === "undefined") return;
    const measure = () => setCardHeight(first.getBoundingClientRect().height);
    measure();
    const observer = new ResizeObserver(measure);
    observer.observe(first);
    return () => observer.disconnect();
  }, [visiblePlotKey]);
  const listMaxHeight = visiblePlots.length > Math.ceil(SAVED_PLOT_VISIBLE_CARDS)
    ? savedPlotListMaxHeight(cardHeight, SAVED_PLOT_LIST_GAP)
    : null;

  // D1: only cards in or near the visible part of the list may generate a thumbnail.
  useEffect(() => {
    const list = listRef.current;
    const cards = savedPlotCardElements(list);
    if (!list || typeof IntersectionObserver === "undefined") {
      setNearIds(new Set(shownIds));
      return;
    }
    const observer = new IntersectionObserver(
      (entries) => {
        setNearIds((current) => {
          const next = new Set(current);
          for (const entry of entries) {
            const id = (entry.target as HTMLElement).dataset.savedPlotId;
            if (!id) continue;
            if (entry.isIntersecting) next.add(id);
            else next.delete(id);
          }
          return next;
        });
      },
      { root: list, rootMargin: "200px 0px" },
    );
    cards.forEach((card) => observer.observe(card));
    return () => observer.disconnect();
  }, [shownIds]);

  // Opening a plot brings its card into view inside the list, never by scrolling the page.
  useEffect(() => {
    const list = listRef.current;
    if (!list || !activeSavedPlotId) return;
    const card = savedPlotCardElements(list).find((element) => element.dataset.savedPlotId === activeSavedPlotId);
    if (!card) return;
    const top = card.offsetTop;
    const bottom = top + card.offsetHeight;
    if (top < list.scrollTop) list.scrollTop = top;
    else if (bottom > list.scrollTop + list.clientHeight) list.scrollTop = bottom - list.clientHeight;
  }, [activeSavedPlotId, listMaxHeight]);

  useEffect(() => {
    const ids = tabPlotKey ? tabPlotKey.split("|") : [];
    const prioritized = activeSavedPlotId && ids.includes(activeSavedPlotId) ? activeSavedPlotId : null;
    const initial = allowPreviewGeneration && prioritized ? new Set([prioritized]) : new Set<string>();
    generationRef.current = initial;
    setGenerationPlotIds(initial);
  }, [activeSavedPlotId, allowPreviewGeneration, tabPlotKey]);

  const nearOrder = shownIds.filter((id) => nearIds.has(id)).join("|");
  useEffect(() => {
    if (!allowPreviewGeneration) return;
    const order = nearOrder ? nearOrder.split("|") : [];
    let cancelled = false;
    let timer: number | null = null;
    let idleCallback: number | null = null;
    const pending = () => order.filter((id) => !generationRef.current.has(id));
    const schedule = () => {
      if (cancelled || pending().length === 0) return;
      const admitOne = () => {
        idleCallback = null;
        if (cancelled) return;
        const nextId = pending()[0];
        if (nextId) {
          const next = new Set(generationRef.current).add(nextId);
          generationRef.current = next;
          setGenerationPlotIds(next);
        }
        if (pending().length > 0) timer = window.setTimeout(schedule, 250);
      };
      if ("requestIdleCallback" in window) {
        idleCallback = window.requestIdleCallback(admitOne, { timeout: 1500 });
      } else {
        timer = globalThis.setTimeout(admitOne, 250) as unknown as number;
      }
    };
    schedule();
    return () => {
      cancelled = true;
      if (timer !== null) window.clearTimeout(timer);
      if (idleCallback !== null && "cancelIdleCallback" in window) {
        window.cancelIdleCallback(idleCallback);
      }
    };
  }, [activeSavedPlotId, allowPreviewGeneration, tabPlotKey, nearOrder]);

  // D3: the safe answer has focus, and unsaved edits to the open plot are named.
  const onDeleteRef = useRef(onDelete);
  onDeleteRef.current = onDelete;
  const confirmDelete = (targets: SavedAnalysisPlot[]) => {
    if (targets.length === 0) return;
    const single = targets.length === 1;
    const openDirty = activePlotDirty
      ? targets.find((plot) => plot.id === activeSavedPlotId) ?? null
      : null;
    modals.openConfirmModal({
      title: single ? "Delete this saved plot?" : `Delete ${targets.length} saved plots?`,
      children: (
        <Stack gap="xs">
          {single ? (
            <Text size="sm">&quot;{targets[0].name}&quot; will be removed from this analysis.</Text>
          ) : (
            <Box
              component="ul"
              className="cx-vertical-scroll"
              m={0}
              pl="md"
              style={{ maxHeight: 8 * 22 }}
              aria-label="Saved plots to delete"
            >
              {targets.map((plot) => (
                <Text component="li" size="sm" key={plot.id} truncate title={plot.name}>
                  {plot.name}
                </Text>
              ))}
            </Box>
          )}
          {openDirty ? (
            <Alert color="yellow" variant="light" p="xs">
              <Text size="sm">
                The open plot &quot;{openDirty.name}&quot; has unsaved changes, which will be lost.
              </Text>
            </Alert>
          ) : null}
          <Text size="sm">This cannot be undone.</Text>
        </Stack>
      ),
      labels: { confirm: "Delete", cancel: "No" },
      confirmProps: { color: "red" },
      cancelProps: { "data-autofocus": "true" },
      onConfirm: () => {
        const ids = targets.map((plot) => plot.id);
        // The dialog may stay open across renders: call the current handler.
        if (onDeleteRef.current(ids) === false) return;
        setSelected((current) => new Set([...current].filter((id) => !ids.includes(id))));
      },
    });
  };

  if (activeTab === "settings") return null;

  return (
    <>
      <TabDraftPlotCard
        analysisId={analysisId}
        tab={activeTab}
        baseSpec={baseSpec}
        draft={draft}
        liveUnsaved={liveUnsaved}
        allowPreviewGeneration={allowPreviewGeneration}
        onOpen={onOpenDraft}
      />
      <Paper p="sm" withBorder>
      <Group justify="space-between" mb="xs" wrap="wrap" gap="xs" data-saved-plot-header>
        <Group gap={0} wrap="nowrap" align="stretch">
          {visiblePlots.length > 0 ? (
            <Box
              style={{
                ...CHECKBOX_COLUMN_STYLE,
                // The cards' checkbox column starts inside their border and padding.
                marginLeft: "calc(var(--mantine-spacing-xs) + 1px)",
              }}
            >
              <Checkbox
                size="sm"
                radius="xs"
                aria-label={selectedPlots.length > 0 ? "Clear the selection" : "Select all shown plots"}
                checked={selectAllState === "all"}
                indeterminate={selectAllState === "some"}
                onChange={() => {
                  setSelected(toggleAllSavedPlots(shownIds, selected));
                  setSelectionAnchor(null);
                }}
              />
            </Box>
          ) : null}
          <div style={{ paddingLeft: visiblePlots.length > 0 ? "var(--mantine-spacing-md)" : undefined }}>
            <Text fw={700} size="sm">
              Saved plots
            </Text>
            <Text size="xs" c="dimmed" data-saved-plot-header-summary>
              {selectedPlots.length > 0
                ? `${selectedPlots.length} of ${tabPlots.length} selected`
                : `${tabLabel(activeTab)} (${tabPlots.length})`}
            </Text>
          </div>
        </Group>
        <Group gap="xs" wrap="wrap" justify="flex-end">
          {selectedPlots.length > 0 ? (
            <Group gap="xs" wrap="wrap" justify="flex-end" data-saved-plot-selection-actions>
              {onExportImages ? (
                <Button
                  size="xs"
                  variant="default"
                  leftSection={<IconPhoto size={14} />}
                  onClick={() => onExportImages(selectedPlots)}
                >
                  Export images
                </Button>
              ) : null}
              {onApplyStyle ? (
                <Button
                  size="xs"
                  variant="default"
                  leftSection={<IconPalette size={14} />}
                  onClick={() => onApplyStyle(selectedPlots)}
                >
                  Apply style
                </Button>
              ) : null}
              <Button
                size="xs"
                variant="light"
                color="red"
                leftSection={<IconTrash size={14} />}
                onClick={() => confirmDelete(selectedPlots)}
              >
                Delete
              </Button>
            </Group>
          ) : showSaveNew && (
            // Saves the open plot, not the selection, so it is hidden while
            // plots are selected (Spec 125 Revision 1).
            <Button
              size="xs"
              leftSection={<IconDeviceFloppy size={14} />}
              disabled={!hasSamples || !canSaveNew}
              onClick={onSaveNew}
            >
              Save as new plot
            </Button>
          )}
        </Group>
      </Group>
      {filterAvailable ? (
        <TextInput
          size="xs"
          mb="xs"
          aria-label="Filter saved plots"
          placeholder="Filter by name, subtitle or description"
          leftSection={<IconSearch size={14} />}
          value={filter}
          onChange={(event) => setFilter(event.currentTarget.value)}
          rightSection={
            filter ? (
              <CloseButton size="sm" aria-label="Clear filter" onClick={() => setFilter("")} />
            ) : null
          }
        />
      ) : null}
      {tabPlots.length === 0 ? (
        <Alert color="gray">No saved plots for this tab.</Alert>
      ) : visiblePlots.length === 0 ? (
        <Alert color="gray">No saved plots match the filter.</Alert>
      ) : (
        <Stack
          ref={listRef}
          gap={SAVED_PLOT_LIST_GAP}
          className={listMaxHeight ? "cx-vertical-scroll" : undefined}
          data-saved-plot-list
          style={{
            position: "relative",
            maxHeight: listMaxHeight ?? undefined,
            paddingRight: listMaxHeight ? 4 : undefined,
          }}
        >
          {visiblePlots.map((plot) => {
            const active = plot.id === activeSavedPlotId;
            const checked = selected.has(plot.id);
            return (
              <Box
                key={plot.id}
                data-saved-plot-id={plot.id}
                p="xs"
                role="button"
                tabIndex={0}
                onMouseDownCapture={(event) => {
                  const target = event.target as HTMLElement;
                  if (target.closest("button") || target.closest("[data-saved-plot-checkbox]")) return;
                  onOpen(plot);
                }}
                onKeyDown={(event) => {
                  const originatedInNestedButton =
                    event.target instanceof HTMLElement &&
                    (event.target.closest("button") !== null || event.target.closest("input") !== null);
                  if (!shouldOpenSavedPlotCardFromKey(event.key, originatedInNestedButton)) return;
                  event.preventDefault();
                  onOpen(plot);
                }}
                style={{
                  flexShrink: 0,
                  border: active
                    ? "1px solid var(--mantine-primary-color-3)"
                    : checked
                      ? "1px solid var(--mantine-color-teal-4)"
                      : "1px solid var(--mantine-color-gray-2)",
                  background: active
                    ? "light-dark(var(--mantine-primary-color-0), var(--mantine-primary-color-9))"
                    : checked
                      ? "var(--mantine-color-teal-light)"
                      : "light-dark(var(--mantine-color-gray-0), var(--mantine-color-dark-6))",
                  borderRadius: 8,
                  cursor: "pointer",
                }}
              >
                <Group align="stretch" wrap="nowrap">
                  <Box
                    data-saved-plot-checkbox
                    style={CHECKBOX_COLUMN_STYLE}
                    onClick={(event) => event.stopPropagation()}
                  >
                    <Checkbox
                      size="sm"
                      radius="xs"
                      aria-label={`Select ${plot.name}`}
                      checked={checked}
                      onChange={(event) => {
                        const shiftKey = (event.nativeEvent as MouseEvent).shiftKey === true;
                        const update = toggleSavedPlotSelection(plot.id, shownIds, selected, selectionAnchor, shiftKey);
                        setSelected(update.selected);
                        setSelectionAnchor(update.anchor);
                      }}
                    />
                  </Box>
                  <Box
                    className="cx-plot-thumbnail-frame"
                    w={260}
                    style={{ flexShrink: 0 }}
                  >
                    {plot.tab === "time_capacity" ? (
                      <SavedTimeCapacityPreview
                        analysisId={analysisId}
                        baseSpec={baseSpec}
                        plot={plot}
                        allowGeneration={generationPlotIds.has(plot.id)}
                      />
                    ) : plot.tab === "cycles" ||
                      plot.tab === "recap" ||
                      plot.tab === "dcir" ||
                      plot.tab === "steps" ||
                      plot.tab === "crate" ||
                      plot.tab === "chargeability" ? (
                      <SavedPlotPreview
                        analysisId={analysisId}
                        baseSpec={baseSpec}
                        plot={plot}
                        allowGeneration={generationPlotIds.has(plot.id)}
                      />
                    ) : (
                      <Center h={130}>
                        <Text size="xs" c="dimmed">
                          {tabLabel(plot.tab)}
                        </Text>
                      </Center>
                    )}
                  </Box>
                  <Stack gap={4} style={{ flex: 1, minWidth: 0 }}>
                    <Group gap={6}>
                      <Badge size="xs" variant="light" color={active ? "var(--mantine-primary-color-6)" : "gray"}>
                        {tabLabel(plot.tab)}
                      </Badge>
                      <Text fw={700} truncate title={plot.name}>
                        {plot.name}
                      </Text>
                      {active && activePlotDirty ? (
                        <Badge size="xs" variant="light" color="yellow">
                          Edited
                        </Badge>
                      ) : null}
                    </Group>
                    <Text size="xs" c="dimmed" truncate>
                      {plot.subtitle}
                    </Text>
                    {plot.description && (
                      <Text size="sm" c="dimmed" lineClamp={2}>
                        {plot.description}
                      </Text>
                    )}
                    <Text size="10px" c="dimmed">
                      Saved {new Date(plot.modified_at).toLocaleString()}
                    </Text>
                  </Stack>
                  <Stack gap={6} justify="center" w={86}>
                    <Button
                      size="compact-xs"
                      variant="subtle"
                      leftSection={<IconPencil size={14} />}
                      aria-label={`Rename ${plot.name}`}
                      onClick={(event) => {
                        event.stopPropagation();
                        setRenamePlot(plot);
                        setRenameName(plot.name);
                      }}
                    >
                      Rename
                    </Button>
                    <Button
                      size="compact-xs"
                      variant="subtle"
                      color="red"
                      onClick={(event) => {
                        event.stopPropagation();
                        confirmDelete([plot]);
                      }}
                    >
                      Delete
                    </Button>
                  </Stack>
                </Group>
              </Box>
            );
          })}
        </Stack>
      )}
      </Paper>
      <Modal
        opened={renamePlot !== null}
        onClose={closeRename}
        onEnterTransitionEnd={focusRenameInput}
        title="Rename saved plot"
      >
        <form
          onSubmit={(event) => {
            event.preventDefault();
            submitRename();
          }}
        >
          <Stack gap="md">
            <TextInput
              ref={renameInputRef}
              label="Plot name"
              value={renameName}
              autoFocus
              maxLength={SAVED_PLOT_NAME_MAX_LENGTH}
              error={renameName.length > 0 ? renameValidation.error : null}
              onChange={(event) => setRenameName(event.currentTarget.value)}
            />
            <Group justify="flex-end">
              <Button type="button" variant="default" onClick={closeRename}>
                Cancel
              </Button>
              <Button type="submit" disabled={Boolean(renameValidation.error)}>
                Rename
              </Button>
            </Group>
          </Stack>
        </form>
      </Modal>
    </>
  );
}
