/**
 * Spec 132.6 D3: the last thumbnail each saved-plot card showed, so a card
 * being redrawn keeps it in the waiting look instead of going blank.
 *
 * Session memory only (never shown as current); bounded so a long session
 * with many analyses cannot hold every image it ever drew.
 */
export const THUMBNAIL_MEMORY_LIMIT = 200;

const shown = new Map<string, string>();

export function thumbnailMemoryKey(analysisId: number, plotId: string): string {
  return `${analysisId}:${plotId}`;
}

export function rememberThumbnail(key: string, image: string): void {
  if (shown.get(key) === image) return;
  shown.delete(key);
  shown.set(key, image);
  while (shown.size > THUMBNAIL_MEMORY_LIMIT) {
    const oldest = shown.keys().next().value;
    if (oldest === undefined) break;
    shown.delete(oldest);
  }
}

export function lastThumbnail(key: string): string | null {
  return shown.get(key) ?? null;
}

export function forgetThumbnails(): void {
  shown.clear();
}
