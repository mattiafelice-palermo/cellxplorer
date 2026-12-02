// Spec 123 D3: decides whether a Plotly relayout came from the user's pointer.
//
// A press arms the latch. Plotly reports a drag or double-click shortly after
// the pointer is released, so the latch stays open for a short grace period
// after release and then closes. A press that produced no relayout (a legend
// entry, a toolbar button, a plain click) therefore cannot leave it set for the
// next programmatic range, which would otherwise be recorded as a user zoom.

/** How long after a pointer release Plotly's relayout still counts as the user's gesture. */
export const ZOOM_ARM_GRACE_MS = 1_500;

type LatchWindow = Pick<Window, "addEventListener" | "removeEventListener" | "setTimeout" | "clearTimeout">;

export interface ZoomArmLatch {
  arm: () => void;
  disarm: () => void;
  armed: () => boolean;
}

export function createZoomArmLatch(win: LatchWindow | undefined = globalThis.window): ZoomArmLatch {
  let armed = false;
  let timer: number | null = null;
  let release: (() => void) | null = null;
  const stopWatching = () => {
    if (release && win) {
      win.removeEventListener("pointerup", release, true);
      win.removeEventListener("pointercancel", release, true);
    }
    release = null;
    if (timer !== null && win) win.clearTimeout(timer);
    timer = null;
  };
  return {
    arm: () => {
      stopWatching();
      armed = true;
      if (!win) return;
      const onRelease = () => {
        stopWatching();
        timer = win.setTimeout(() => {
          timer = null;
          armed = false;
        }, ZOOM_ARM_GRACE_MS);
      };
      release = onRelease;
      win.addEventListener("pointerup", onRelease, true);
      win.addEventListener("pointercancel", onRelease, true);
    },
    disarm: () => {
      stopWatching();
      armed = false;
    },
    armed: () => armed,
  };
}
