import { useEffect, useMemo, useSyncExternalStore } from "react";
import { displayPlan, initialSpeed, updateSpeed, type DisplayQuality, type Speed } from "./displayQuality";

const key = "cellxplorer-time-display-quality";
function read() {
  const value = localStorage.getItem(key);
  return value === "auto" || value === "performance" || value === "quality" || value === "custom" ? value : null;
}
function subscribe(changed: () => void) {
  window.addEventListener(key, changed);
  return () => window.removeEventListener(key, changed);
}
export function useDisplayQuality(authored: number) {
  const preference = useSyncExternalStore(subscribe, read);
  return preference ?? (authored === 4000 ? "auto" : "custom");
}
export function setDisplayQuality(value: DisplayQuality) {
  localStorage.setItem(key, value);
  window.dispatchEvent(new Event(key));
}

let learned: { speed: Speed; goodRuns: number } | undefined;
let lastWidth = 0;
export function useTimeDisplayPlan(
  host: HTMLElement | null, active: boolean, authored: number, cycles: number,
  session: string | number | undefined, range: string,
) {
  const mode = useDisplayQuality(authored);
  useEffect(() => {
    if (!active || !host) return;
    const measure = () => {
      const width = host.clientWidth;
      if (width > 0) lastWidth = width;
    };
    const observer = new ResizeObserver(measure);
    observer.observe(host);
    measure();
    let frame = 0;
    let lastInput = 0;
    let previous = 0;
    let gaps: number[] = [];
    const sample = (now: number) => {
      if (document.hidden || now - previous >= 500) { frame = 0; return; }
      gaps.push(now - previous);
      previous = now;
      if (now - lastInput < 240 && gaps.length < 120) {
        frame = requestAnimationFrame(sample);
      } else {
        frame = 0;
        if (learned) learned = updateSpeed(learned.speed, gaps, learned.goodRuns);
      }
    };
    const begin = () => {
      if (mode !== "auto" || document.hidden) return;
      lastInput = performance.now();
      if (frame) return;
      previous = lastInput;
      gaps = [];
      frame = requestAnimationFrame(sample);
    };
    const move = (event: PointerEvent) => { if (event.buttons) begin(); };
    host.addEventListener("wheel", begin, { passive: true });
    host.addEventListener("pointermove", move);
    return () => {
      observer.disconnect();
      host.removeEventListener("wheel", begin);
      host.removeEventListener("pointermove", move);
      cancelAnimationFrame(frame);
    };
  }, [host, active, mode, session]);
  // Apply learned performance at a new overview boundary, never on a frame
  // of the gesture that trained it. A resize or eye toggle cannot issue a query.
  return useMemo(() => {
    learned ??= { speed: initialSpeed(navigator.hardwareConcurrency,
      (navigator as Navigator & { deviceMemory?: number }).deviceMemory), goodRuns: 0 };
    return displayPlan(mode, learned.speed, lastWidth || Math.max(480, window.innerWidth - 670), cycles, authored);
  }, [mode, authored, session, range, cycles]);
}
