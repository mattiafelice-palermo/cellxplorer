/** Local presentation policy. Never persisted in scientific results or saved specs. */
export type DisplayQuality = "auto" | "performance" | "quality" | "custom";
export type Speed = 0 | 1 | 2;
export function initialSpeed(threads: number, memory?: number): Speed {
  if ((threads > 0 && threads <= 4) || (memory && memory <= 4)) return 0;
  return threads >= 12 ? 2 : 1;
}

// Hysteresis across input sessions. Do not downshift for a single slow load
// or turn a hidden window's throttled timers into a machine rating.
export function updateSpeed(speed: Speed, gaps: number[], goodRuns: number) {
  const valid = gaps.filter(ms => ms > 0 && ms < 500).sort((a,b) => a-b);
  if (valid.length < 6) return { speed, goodRuns };
  const p75 = valid[Math.floor(valid.length * .75)];
  if (p75 > 40) return { speed: Math.max(0, speed - 1) as Speed, goodRuns: 0 };
  if (p75 > 20) return { speed, goodRuns: 0 };
  return goodRuns >= 2
    ? { speed: Math.min(2, speed + 1) as Speed, goodRuns: 0 }
    : { speed, goodRuns: goodRuns + 1 };
}

export function displayPlan(mode: DisplayQuality, speed: Speed, width: number, cycles: number, authored: number) {
  // A small number of reference widths keeps the existing server budget and
  // cache keys bounded. Server divides 12 * width across resident traces.
  if (mode === "custom") return { limit: authored, width: 10000 };
  if (mode === "performance") return { limit: 4000, width: 2400 };
  if (mode === "quality") return { limit: 32000, width: 10000 };
  const demand = Math.max(width * 6, Math.min(32000, cycles * 20));
  const target = demand > 8000 ? 16000 : demand > 4000 ? 8000 : 4000;
  const limit = Math.min(target, [4000, 8000, 16000][speed]);
  return { limit, width: [2400, 4800, 9600][speed] };
}
