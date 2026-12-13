import { useEffect, useRef } from "react";
import styles from "./ReleaseIntroduction.module.css";

/** Flatten the ribbons before applying the approved 40% opacity in CSS. */
export function ReleaseTide({ reducedMotion }: { reducedMotion: boolean }) {
  const ref = useRef<HTMLCanvasElement>(null);
  useEffect(() => {
    const canvas = ref.current!;
    const c = canvas.getContext("2d");
    if (!c) return;
    let frame = 0;
    let previous = -Infinity;
    const draw = (now: number) => {
      if (!reducedMotion) frame = requestAnimationFrame(draw);
      if (now - previous < 48) return;
      previous = now;
      const w = canvas.clientWidth, h = canvas.clientHeight;
      if (!w || !h) return;
      const scale = Math.min(window.devicePixelRatio, 2);
      const width = Math.round(w * scale), height = Math.round(h * scale);
      if (canvas.width !== width || canvas.height !== height) {
        canvas.width = width;
        canvas.height = height;
      }
      c.setTransform(scale, 0, 0, scale, 0, 0);
      c.clearRect(0, 0, w, h);
      const t = reducedMotion ? 0 : now / 2800;
      const color = getComputedStyle(canvas).color;
      c.strokeStyle = color;
      c.lineWidth = 1.1;
      c.fillStyle = color;
      for (let j = 0; j <= 20; j++) {
        const a = j / 20;
        c.beginPath();
        for (let k = 0; k <= 125; k++) {
          const x = k / 125;
          const y = .84 - .18 * x + .09 * a
            + (.038 + .04 * a) * Math.sin(7 * x + 1.6 * a + Math.sin(t) * .67)
            + .046 * Math.sin(10 * x - 3 * a + t * .76) + .02 * Math.sin(t * 1.3 + 3 * x);
          c.lineTo(x * w, y * h);
        }
        c.globalAlpha = .065 + .10 * a;
        c.stroke();
        c.lineTo(w, h);
        c.lineTo(0, h);
        c.closePath();
        c.globalAlpha = .012;
        c.fill();
      }
      // Fade the composite once so overlapping transparent fills don't form bands.
      const fade = c.createLinearGradient(0, .78 * h, 0, h);
      fade.addColorStop(0, "transparent");
      fade.addColorStop(1, "black");
      c.globalCompositeOperation = "destination-out";
      c.globalAlpha = 1;
      c.fillStyle = fade;
      c.fillRect(0, 0, w, h);
      c.globalCompositeOperation = "source-over";
    };
    const refresh = () => {
      cancelAnimationFrame(frame);
      previous = -Infinity;
      if (!document.hidden) draw(performance.now());
    };
    const observer = new ResizeObserver(refresh);
    observer.observe(canvas);
    document.addEventListener("visibilitychange", refresh);
    refresh();
    return () => {
      cancelAnimationFrame(frame);
      observer.disconnect();
      document.removeEventListener("visibilitychange", refresh);
    };
  }, [reducedMotion]);
  return <canvas aria-hidden className={styles.wave} ref={ref} />;
}
