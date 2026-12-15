import { useEffect, useRef } from "react";

/**
 * Window listeners for dragging a workspace tab (Spec 138.5 U1).
 *
 * The four listeners are added once per mounted tab strip and read the latest
 * handlers through a ref, so a re-render of the strip never removes and re-adds
 * them. `pointermove` stays non-passive: a drag that has moved calls
 * `preventDefault()` so the page does not select text or scroll under it.
 */
export interface TabPointerDragHandlers {
  move: (event: PointerEvent) => void;
  end: () => void;
}

export function useWindowPointerDrag(handlers: TabPointerDragHandlers): void {
  const latest = useRef(handlers);
  latest.current = handlers;
  useEffect(() => {
    const onPointerMove = (event: PointerEvent) => latest.current.move(event);
    const onPointerEnd = () => latest.current.end();
    window.addEventListener("pointermove", onPointerMove, { passive: false });
    window.addEventListener("pointerup", onPointerEnd);
    window.addEventListener("pointercancel", onPointerEnd);
    window.addEventListener("blur", onPointerEnd);
    return () => {
      window.removeEventListener("pointermove", onPointerMove);
      window.removeEventListener("pointerup", onPointerEnd);
      window.removeEventListener("pointercancel", onPointerEnd);
      window.removeEventListener("blur", onPointerEnd);
    };
  }, []);
}

export interface TabSlot {
  id: number;
  left: number;
  center: number;
}

/** Each tab's rectangle, read once, in screen order. */
export function measureTabSlots(
  elements: Iterable<HTMLElement>,
  excludeId: number,
): TabSlot[] {
  const slots: TabSlot[] = [];
  for (const element of elements) {
    const id = Number(element.dataset.analysisTabId);
    if (id === excludeId) continue;
    const rect = element.getBoundingClientRect();
    slots.push({ id, left: rect.left, center: rect.left + rect.width / 2 });
  }
  return slots.sort((left, right) => left.left - right.left);
}

/** Where the dragged tab goes: before the first tab whose middle is right of the pointer. */
export function tabInsertionIndex(slots: readonly TabSlot[], clientX: number): number {
  const index = slots.findIndex((slot) => clientX < slot.center);
  return index < 0 ? slots.length : index;
}
