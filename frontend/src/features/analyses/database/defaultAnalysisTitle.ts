/** The API checks names case-insensitively within one destination, including No folder. */
export function defaultAnalysisTitle(
  analyses: readonly { title: string; folder: { id: number } | null }[],
  folderId: number | null,
): string {
  const taken = new Set<string>();
  for (const analysis of analyses) {
    if ((analysis.folder?.id ?? null) === folderId) taken.add(analysis.title.trim().toLowerCase());
  }
  const base = "Untitled analysis";
  let candidate = base;
  for (let i = 1; taken.has(candidate.toLowerCase()); i++) candidate = `${base} (${i})`;
  return candidate;
}
