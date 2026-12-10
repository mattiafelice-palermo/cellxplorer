// Spec 133 D: the state a plot card keeps for double-click editing: the last request (for the
// style panel) and the element whose settings are open (for the selection outline).

import { useCallback, useMemo, useRef, useState } from "react";

import type { PlotEditing } from "../../../../components/Plot";
import type { PlotEditRequest, PlotEditTarget } from "./plotEditTargets";

export function usePlotEditing(options: { beforeEdit?: (target: PlotEditTarget) => void } = {}) {
  const [editRequest, setEditRequest] = useState<PlotEditRequest | null>(null);
  const [selected, setSelected] = useState<PlotEditTarget | null>(null);
  const nonceRef = useRef(0);
  const beforeEditRef = useRef(options.beforeEdit);
  beforeEditRef.current = options.beforeEdit;
  const onEdit = useCallback((target: PlotEditTarget) => {
    beforeEditRef.current?.(target);
    nonceRef.current += 1;
    setEditRequest({ target, nonce: nonceRef.current });
    setSelected(target);
  }, []);
  const clearEditSelection = useCallback(() => setSelected(null), []);
  const plotEditing = useMemo<PlotEditing>(
    () => ({ onEdit, onClear: clearEditSelection, selected }),
    [onEdit, clearEditSelection, selected],
  );
  return { plotEditing, editRequest, clearEditSelection };
}
