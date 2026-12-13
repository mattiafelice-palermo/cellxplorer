// Only the pending or visible preview owns listeners. Installing wheel and
// scroll handlers per Cell is expensive in a long table or sample list.
let dismissCurrent: (() => void) | undefined;

export function startCellPreview(show: (visible: boolean) => void, delay: number) {
  dismissCurrent?.();
  const controller = new AbortController();
  const { signal } = controller;
  let timer: number | undefined;
  let visible = false;
  function dismiss() {
    if (signal.aborted) return;
    controller.abort();
    window.clearTimeout(timer);
    dismissCurrent = undefined;
    if (visible) show(false);
  }
  dismissCurrent = dismiss;
  const options = { capture: true, passive: true, signal };
  window.addEventListener("scroll", dismiss, options);
  window.addEventListener("wheel", dismiss, options);
  window.addEventListener("blur", dismiss, { signal });
  window.addEventListener("keydown", (event) => {
    if (event.key === "Escape") dismiss();
  }, options);
  function open() {
    visible = true;
    show(true);
  }
  function restart() {
    if (visible || signal.aborted) return;
    window.clearTimeout(timer);
    timer = window.setTimeout(open, delay);
  }
  if (delay) restart();
  else open();
  return { dismiss, restart, signal };
}
