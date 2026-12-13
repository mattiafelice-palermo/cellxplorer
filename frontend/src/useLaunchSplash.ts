import { focusManager } from "@tanstack/react-query";
import { invoke } from "@tauri-apps/api/core";
import { useCallback, useLayoutEffect, useState } from "react";
import { updateBootSplash } from "./bootSplash";
import { isTauriApp } from "./downloads";

export function useLaunchSplash(pending: boolean, compatible: boolean) {
  const [desktop, setDesktop] = useState(isTauriApp);
  // undefined until the coordinator reports its first compatible result.
  const [phase, setPhase] = useState<string | null>();
  const finish = useCallback(() => {
    setDesktop(false);
    void invoke("finish_startup").catch(console.error);
  }, []);

  useLayoutEffect(() => {
    if (!desktop) return;
    // The main WebView is hidden behind the small launch window. TanStack
    // otherwise pauses retries on the first connection refusal, even offline
    // with networkMode "always", and waits for the very window we must reveal.
    focusManager.setFocused(true);
    const timer = window.setTimeout(() => {
      updateBootSplash(false, finish);
    }, 32000);
    return () => {
      window.clearTimeout(timer);
      focusManager.setFocused(undefined);
    };
  }, [desktop, finish]);

  useLayoutEffect(() => {
    if (!desktop || !phase) return;
    const channel = new BroadcastChannel("cx-startup");
    const send = () => channel.postMessage(phase);
    channel.onmessage = send; // late splash announces itself on first paint
    send();
    return () => channel.close();
  }, [desktop, phase]);

  const waiting = pending || (desktop && compatible && phase !== null);
  useLayoutEffect(() => updateBootSplash(waiting, desktop ? finish : undefined),
    [waiting, desktop, finish]);
  return desktop ? setPhase : undefined;
}
