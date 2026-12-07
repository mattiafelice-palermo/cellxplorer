/**
 * Spec 129.1 B: the Review selection panel only finds files. Files whose type
 * needs a look inside (Excel, CSV and text exports, Maccor channel files,
 * BioLogic .mpr) are listed and checked once, when the user continues.
 * Opening each of them over a network share took minutes in the panel, and
 * Continue then checked them all again.
 */

/** The part of a found file this policy reads. */
export type ReviewFoundFile = { filename: string; needs_check?: boolean };

const KIND_ORDER = ["excel", "csv", "text", "maccor", "mpr"] as const;
type CheckKind = (typeof KIND_ORDER)[number];

const KIND_NAMES: Record<CheckKind, [singular: string, plural: string]> = {
  excel: ["Excel file", "Excel files"],
  csv: ["CSV file", "CSV files"],
  text: ["text file", "text files"],
  maccor: ["Maccor channel file", "Maccor channel files"],
  mpr: ["BioLogic .mpr file", "BioLogic .mpr files"],
};

function checkKind(filename: string): CheckKind {
  const suffix = filename.slice(filename.lastIndexOf(".")).toLowerCase();
  if (suffix === ".xlsx") return "excel";
  if (suffix === ".csv") return "csv";
  if (suffix === ".txt") return "text";
  if (suffix === ".mpr") return "mpr";
  return "maccor";
}

function joinNames(parts: string[]): string {
  if (parts.length <= 1) return parts.join("");
  return parts.slice(0, -1).join(", ") + " and " + parts[parts.length - 1];
}

/** "385 Excel files and 1 CSV file", with the total, for files that need a look inside. */
export function describeCheckFiles(filenames: Iterable<string>): { phrase: string; total: number } {
  const counts = new Map<CheckKind, number>();
  for (const filename of filenames) {
    const kind = checkKind(filename);
    counts.set(kind, (counts.get(kind) ?? 0) + 1);
  }
  const total = [...counts.values()].reduce((sum, count) => sum + count, 0);
  const parts = KIND_ORDER.filter(kind => counts.has(kind)).map(kind => {
    const count = counts.get(kind)!;
    return `${count.toLocaleString("en-US")} ${KIND_NAMES[kind][count === 1 ? 0 : 1]}`;
  });
  return { phrase: joinNames(parts), total };
}

/** "385 Excel files are checked when you continue. …", or null when none need it. */
export function reviewCheckNote(files: Iterable<ReviewFoundFile>): string | null {
  const { phrase, total } = describeCheckFiles(
    [...files].filter(file => file.needs_check).map(file => file.filename),
  );
  if (!total) return null;
  return total === 1
    ? `${phrase} is checked when you continue. It is left out then if it isn't supported cycling data.`
    : `${phrase} are checked when you continue. Those that aren't supported cycling data are left out then.`;
}

/** "Finding files… 1,234 found" while the walk runs. */
export function reviewFindingText(found: number | null | undefined): string {
  return found ? `Finding files in the selected folders… ${found.toLocaleString("en-US")} found` : "Finding files in the selected folders…";
}
