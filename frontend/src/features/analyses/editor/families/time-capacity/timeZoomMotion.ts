type Axis = { type: string; range: number[]; _offset: number; _length: number };
type Graph = HTMLElement & { _fullLayout?: {
  xaxis: Axis; yaxis: Axis; dragmode: string; plot_bgcolor: string;
} };

export function zoomTransform(from: number[], to: number[], inverted = false) {
  const scale = (from[1] - from[0]) / (to[1] - to[0]);
  const offset = (from[0] - to[0]) / (to[1] - to[0]);
  if (!Number.isFinite(scale + offset) || scale < 1 || offset > 1e-6 || offset + scale < .999999) return null;
  return { scale, offset: inverted ? 1 - scale - offset : offset };
}

// The navigation runtime owns the zoom. Lift only the old WebGL data rectangle at
// release, leaving the axes, legend and interaction targets in place.
export function armTimeZoom(graph: Graph | null, down: PointerEvent) {
  const old = graph?._fullLayout;
  if (!graph || !old || down.button || down.altKey || down.ctrlKey || down.metaKey ||
      !(down.target instanceof Element && down.target.closest(".nsewdrag")) ||
      !(old.dragmode === "zoom" ? !down.shiftKey : old.dragmode === "pan" && down.shiftKey) ||
      old.xaxis.type !== "linear" || old.yaxis.type !== "linear" ||
      window.matchMedia("(prefers-reduced-motion: reduce)").matches) return null;
  const x = old.xaxis, y = old.yaxis;
  const fromX = x.range.slice(), fromY = y.range.slice();
  const clip = document.createElement("div");
  const frame = document.createElement("canvas");
  let timer = 0;
  let playing = false;
  function cancel() {
    window.removeEventListener("pointerup", capture, true);
    window.removeEventListener("pointercancel", cancel, true);
    window.removeEventListener("resize", cancel);
    window.clearTimeout(timer);
    clip.remove();
    frame.width = frame.height = 0;
  }
  function capture(up: PointerEvent) {
    if (!graph || up.pointerId !== down.pointerId || Math.abs(up.clientX - down.clientX) < 8) return cancel();
    const source = graph.querySelector<HTMLCanvasElement>(".gl-canvas-context");
    if (!source?.clientWidth || !source.clientHeight || !source.width || !source.height ||
        graph.querySelector(".scatterlayer .trace, .cellxplorer-gl-frame-hold")) return cancel();
    const sx = source.width / source.clientWidth, sy = source.height / source.clientHeight;
    const w = Math.round(x._length * sx), h = Math.round(y._length * sy);
    if (!w || !h || w * h > 4 * 1024 * 1024) return cancel();
    try {
      frame.width = w;
      frame.height = h;
      const ctx = frame.getContext("2d");
      if (!ctx) return cancel();
      ctx.drawImage(source, x._offset * sx, y._offset * sy, w, h, 0, 0, w, h);
      clip.className = "cx-time-zoom";
      clip.setAttribute("aria-hidden", "true");
      Object.assign(clip.style, {
        position: "absolute", overflow: "hidden", pointerEvents: "none", zIndex: "1",
        left: x._offset + "px", top: y._offset + "px", width: x._length + "px",
        height: y._length + "px", background: old?.plot_bgcolor,
      });
      frame.style.cssText = "width:100%;height:100%;transform-origin:0 0";
      clip.appendChild(frame);
      timer = window.setTimeout(cancel, 400);
    } catch { cancel(); }
  }
  window.addEventListener("pointerup", capture, { capture: true, once: true });
  window.addEventListener("pointercancel", cancel, { capture: true, once: true });
  window.addEventListener("resize", cancel);
  return {
    cancel,
    play() {
      const next = graph._fullLayout;
      if (!next || playing || !frame.width || !clip.firstChild) return;
      const horizontal = zoomTransform(fromX, next.xaxis.range);
      const vertical = zoomTransform(fromY, next.yaxis.range, true);
      if (!horizontal || !vertical || horizontal.scale < 1.05 ||
          next.xaxis._length !== x._length || next.yaxis._length !== y._length) return cancel();
      // Limit bitmap magnification on very deep jumps. The real plot is
      // already at the target, free to accept new data behind the fade.
      const k = Math.min(1, 3 / (Math.max(horizontal.scale, vertical.scale) - 1));
      const transform = "translate(" + 100*k*horizontal.offset + "%," + 100*k*vertical.offset +
        "%) scale(" + (1+k*(horizontal.scale-1)) + "," + (1+k*(vertical.scale-1)) + ")";
      playing = true;
      try {
        graph.appendChild(clip);
        frame.animate([{transform:"none"}, {transform}], {duration:210, easing:"ease-out", fill:"forwards"});
        const fade = clip.animate([{opacity:1, offset:0}, {opacity:1, offset:.45}, {opacity:0}], {duration:210});
        void fade.finished.then(cancel, cancel);
      } catch { cancel(); }
    },
  };
}
