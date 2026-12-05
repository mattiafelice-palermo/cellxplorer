// Spec 126.17: pure policy for "Merge another cell into this one" in Cell details.
// Kept free of React so node tests can load it.

import type { CellMergePreview, CellMergeUse } from "./api.ts";

export const MERGE_EXPLANATION =
  "The source files of the other cell move to the end of this cell's source chain. Parsed data is kept and nothing is read again. " +
  "The other cell is then empty, so it is removed. The source files on disk are not touched.";

export interface MergeCellChoice {
  value: string;
  label: string;
}

/** The other, non-archived cells as searchable choices; never the cell itself. */
export function otherCellChoices(
  cells: ReadonlyArray<{ id: number; name: string; archived?: boolean }>,
  thisCellId: number,
): MergeCellChoice[] {
  return cells
    .filter((cell) => cell.id !== thisCellId && !cell.archived)
    .map((cell) => ({ value: String(cell.id), label: cell.name }))
    .sort((a, b) => a.label.localeCompare(b.label));
}

export function mergeUseText(use: CellMergeUse): string {
  const quoted = use.name ? `'${use.name}'` : "";
  switch (use.kind) {
    case "analysis":
      return `Analysis ${quoted}${use.via ? " (through a replicate group)" : ""}`;
    case "replicate_group":
      return `Replicate group ${quoted}`;
    case "folder":
      return `Folder ${quoted}`;
    default:
      return use.detail ? use.detail.charAt(0).toUpperCase() + use.detail.slice(1) : use.kind;
  }
}

/** The folders the other cell is removed from with the merge (information; a folder reference never blocks). */
export function mergeFoldersText(preview: Pick<CellMergePreview, "other" | "removed_from_folders">): string | null {
  const folders = preview.removed_from_folders ?? [];
  if (folders.length === 0) return null;
  return `${preview.other.name} is removed from folders: ${folders.map((folder) => folder.name).join(", ")}.`;
}

/** What happens to the other cell's notes: kept with its file as Remarks, or added to this cell's notes. */
export function mergeNotesText(
  preview: Pick<CellMergePreview, "cell" | "other" | "notes">,
): { title: string; body: string | null } | null {
  const notes = preview.notes;
  if (!notes || notes.kind === "none") return null;
  if (notes.kind === "remarks") {
    return {
      title: `The notes of ${preview.other.name} are its file's Remarks`,
      body: "They stay with the file, as after Add continuation, and are not copied into this cell's notes.",
    };
  }
  return { title: `The notes of ${preview.other.name} are added to the end of this cell's notes`, body: notes.preview };
}

export function formatGap(seconds: number): string {
  const abs = Math.abs(seconds);
  const text =
    abs < 90 ? `${Math.round(abs)} s` : abs < 5400 ? `${Math.round(abs / 60)} min` : abs < 129600 ? `${(abs / 3600).toFixed(1)} h` : `${(abs / 86400).toFixed(1)} days`;
  return seconds < 0 ? `overlap of ${text}` : text;
}

/** The time between the last point of this cell and the first point of the other cell, if both are known. */
export function mergeGapText(preview: Pick<CellMergePreview, "last_measurement_of_cell" | "first_measurement_of_other">): string | null {
  const last = Date.parse(preview.last_measurement_of_cell ?? "");
  const first = Date.parse(preview.first_measurement_of_other ?? "");
  if (Number.isNaN(last) || Number.isNaN(first)) return null;
  return formatGap((first - last) / 1000);
}

export interface MergeConfirmState {
  /** Reasons the merge cannot go ahead; shown as a list. */
  blockers: string[];
  /** Findings the scientist must tick "I checked these" for. */
  needsTick: boolean;
  preparing: boolean;
  canConfirm: boolean;
}

/** A finding as one line for the scientist; the raw source keys the server uses internally are left out. */
export function mergeFindingText(finding: Pick<CellMergePreview["findings"][number], "title" | "message">): string {
  return finding.title && !finding.message.startsWith(finding.title) ? `${finding.title}: ${finding.message}` : finding.message;
}

/** Identifies the set of confirmation findings shown; the tick is only valid for the set it was given for. */
export function confirmationKey(preview: Pick<CellMergePreview, "confirmation_findings"> | undefined): string {
  return preview ? preview.confirmation_findings.map((finding) => finding.id).sort().join("|") : "";
}

export function mergeConfirmState(preview: CellMergePreview | undefined, acknowledged: boolean): MergeConfirmState {
  if (!preview) return { blockers: [], needsTick: false, preparing: true, canConfirm: false };
  const preparing = !preview.inspection_complete;
  // Blocking findings are shown once, as findings; the other reasons are listed here.
  const blockingTexts = new Set(preview.blocking_findings.map((finding) => finding.message));
  const blockers = preview.reasons.filter((reason) => !blockingTexts.has(reason));
  const needsTick = preview.confirmation_findings.length > 0;
  const canConfirm =
    !preparing && preview.reasons.length === 0 && preview.can_merge !== false && (!needsTick || acknowledged);
  return { blockers, needsTick, preparing, canConfirm };
}

/** The IDs of the confirmation findings shown; the server refuses the merge when another one has appeared. */
export function confirmedFindingIds(preview: Pick<CellMergePreview, "confirmation_findings">): string[] {
  return preview.confirmation_findings.map((finding) => finding.id).sort();
}

type MergeFinding = CellMergePreview["findings"][number];

/**
 * The findings that involve a source being moved come first (blocking ones always do); the findings
 * between sources already in this cell, which the scientist has seen before, go in their own group.
 */
export function splitMergeFindings(
  preview: Pick<CellMergePreview, "findings" | "moves_sources">,
): { involvingMoved: MergeFinding[]; alreadyInCell: MergeFinding[] } {
  const moved = new Set(preview.moves_sources.map((source) => `existing-${source.source_file_id}`));
  const involvingMoved: MergeFinding[] = [];
  const alreadyInCell: MergeFinding[] = [];
  for (const finding of preview.findings) {
    const involves = finding.severity === "blocking" || finding.source_keys.length === 0 || finding.source_keys.some((key) => moved.has(key));
    (involves ? involvingMoved : alreadyInCell).push(finding);
  }
  return { involvingMoved, alreadyInCell };
}

/** The cell's own earlier findings stay collapsed unless one of them is a confirmation the tick covers. */
export function earlierGroupForced(alreadyInCell: ReadonlyArray<{ severity: string }>): boolean {
  return alreadyInCell.some((finding) => finding.severity === "confirmation");
}

export function earlierGroupOpen(alreadyInCell: ReadonlyArray<{ severity: string }>, userOpened: boolean): boolean {
  return userOpened || earlierGroupForced(alreadyInCell);
}

const ENTRY_LABELS: Record<string, string> = {
  start_step_id: "Start step",
  part_number: "Part number",
  builder: "Builder",
  nda_version: "NDA version",
  source_format: "Source format",
  technique: "Technique",
  software_version: "Software version",
  reference_electrode: "Reference electrode",
  record_interval_s: "Record interval",
  charge_cutoff_v: "Charge cut-off voltage",
  discharge_cutoff_v: "Discharge cut-off voltage",
  protection_voltage_upper_v: "Upper protection voltage",
  protection_voltage_lower_v: "Lower protection voltage",
  voltage_capabilities: "Voltage capabilities",
  protocol_capabilities: "Protocol capabilities",
  protocol_warnings: "Protocol warnings",
  cycling_support: "Cycling support",
};

/** A metadata key as words, never the internal key. */
export function entryLabel(key: string): string {
  const known = ENTRY_LABELS[key];
  if (known) return known;
  const words = key.replace(/(_v|_s|_mg|_mah)$/, "").replace(/[_.]+/g, " ").trim();
  return words ? words.charAt(0).toUpperCase() + words.slice(1) : key;
}

/** Blocking findings are red, those that need a decision are the caution orange, information is neutral. */
export function mergeFindingColor(severity: MergeFinding["severity"]): "red" | "orange" | "gray" {
  return severity === "blocking" ? "red" : severity === "info" ? "gray" : "orange";
}

export function mergeFindingTitle(severity: MergeFinding["severity"]): string {
  return severity === "blocking" ? "Cannot merge" : severity === "info" ? "Note" : "Please check";
}

/** What the server must be told was checked: the codes of the confirmation findings shown. */
export function acceptedFindingCodes(preview: CellMergePreview): string[] {
  return [...new Set(preview.confirmation_findings.map((finding) => finding.code))];
}

export function mergeSuccessMessage(result: { cell: { name: string }; removed_cell: { name: string }; moved_source_ids: number[] }): string {
  const count = result.moved_source_ids.length;
  return `Moved ${count} source${count === 1 ? "" : "s"} of ${result.removed_cell.name} to the end of ${result.cell.name}; the empty cell was removed.`;
}
