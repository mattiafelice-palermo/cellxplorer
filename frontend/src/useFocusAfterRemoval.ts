import { useCallback, useEffect, useRef } from "react";

/**
 * Spec 131 F2: move keyboard focus after an item is removed from a list.
 *
 * The returned `request(removedKey, target)` records where focus should go.
 * Once `items` no longer holds `removedKey`, `focus(target)` runs on the next
 * animation frame, so the list has re-rendered (and scrolled) first.
 *
 * The request is kept until focus is actually applied. Another change to
 * `items` before the frame (for example the next card's preview starting to
 * load, which replaces the list) cancels only that frame and schedules a new
 * one; it never drops the request, so focus cannot fall to the page.
 */
export function useFocusAfterRemoval<T, Target>(
  items: readonly T[],
  keyOf: (item: T) => string,
  focus: (target: Target) => void,
): (removedKey: string, target: Target) => void {
  const pending = useRef<{ removed: string; target: Target } | null>(null);
  const keyOfRef = useRef(keyOf);
  const focusRef = useRef(focus);
  keyOfRef.current = keyOf;
  focusRef.current = focus;

  useEffect(() => {
    const request = pending.current;
    // Wait until the removed item has left the list.
    if (!request || items.some((item) => keyOfRef.current(item) === request.removed)) return;
    const frame = window.requestAnimationFrame(() => {
      // A newer removal replaced this request; its own frame moves focus.
      if (pending.current !== request) return;
      pending.current = null;
      focusRef.current(request.target);
    });
    return () => window.cancelAnimationFrame(frame);
  }, [items]);

  return useCallback((removedKey: string, target: Target) => {
    pending.current = { removed: removedKey, target };
  }, []);
}
