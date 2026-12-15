import { useEffect, useState, type ReactNode } from "react";
import { getCurrentWindow } from "@tauri-apps/api/window";
import { isTauriApp } from "../downloads";

export const CAPTION_HEIGHT = 46;
const MAXIMIZED_CHECK_MS = 150;

// Keep the native caption until the main UI can actually replace it. The splash,
// compatibility screens and browser do not own desktop window controls.
export function useDesktopCaption(ready: boolean) {
  const [custom, setCustom] = useState(false);
  useEffect(() => {
    if (!isTauriApp()) return;
    let disposed = false;
    const win = getCurrentWindow();
    void win.setDecorations(!ready).then(() => {
      if (!disposed) setCustom(ready);
    }).catch(() => { if (!disposed) setCustom(false); });
    return () => { disposed = true; };
  }, [ready]);
  return ready && custom;
}

export function DesktopTitleBar({ children }: { children: ReactNode }) {
  const [maximized, setMaximized] = useState(false);
  useEffect(() => {
    const win = getCurrentWindow();
    let disposed = false;
    const refresh = () => void win.isMaximized().then(value => {
      if (!disposed) setMaximized(value);
    }).catch(() => {});
    refresh();
    // Spec 138.5 U2: a drag-resize fires resize every frame. Ask the window at the
    // first event (maximise and restore fire one), then at most every 150 ms, and
    // once more after the last event.
    let last = 0;
    let trailing: number | null = null;
    const onResize = () => {
      const wait = last + MAXIMIZED_CHECK_MS - Date.now();
      if (wait <= 0) {
        last = Date.now();
        refresh();
        return;
      }
      if (trailing !== null) window.clearTimeout(trailing);
      trailing = window.setTimeout(() => {
        trailing = null;
        last = Date.now();
        refresh();
      }, wait);
    };
    window.addEventListener("resize", onResize);
    return () => {
      disposed = true;
      if (trailing !== null) window.clearTimeout(trailing);
      window.removeEventListener("resize", onResize);
    };
  }, []);
  const win = getCurrentWindow();
  return <div className="cx-caption" style={{ height: CAPTION_HEIGHT }}>
    {children}
    <div className="cx-caption-drag" data-tauri-drag-region />
    <button type="button" className="cx-caption-control" aria-label="Minimize" onClick={() => void win.minimize()}>&#xE921;</button>
    <button type="button" className="cx-caption-control" aria-label={maximized ? "Restore down" : "Maximize"}
      onClick={() => void win.toggleMaximize()}>{maximized ? "\uE923" : "\uE922"}</button>
    <button type="button" className="cx-caption-control cx-caption-close" aria-label="Close to tray"
      onClick={() => void win.close()}>&#xE8BB;</button>
  </div>;
}
