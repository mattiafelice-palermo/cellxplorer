import { Badge, Center, Group, Loader, Modal, Text } from "@mantine/core";
import { useReducedMotion } from "@mantine/hooks";
import { useQuery } from "@tanstack/react-query";
import { lazy, Suspense, useEffect, useRef } from "react";

import { get } from "../api";
import { APP_CHANNEL, APP_BRANDING } from "../appChannel";
import { bootstrapStatusPath } from "../betaBootstrapPolicy";
import { isTauriApp } from "../downloads";
import { isAfterReleaseIntroBaseline, markReleaseIntroSeen, releaseIntroWasSeen } from "../whatsNew";
import styles from "./ReleaseIntroduction.module.css";
import { useOptionalAppUpdate } from "./AppUpdateCoordinator";

const ReleaseIntroduction = lazy(() =>
  import("./ReleaseIntroduction").then((module) => ({ default: module.ReleaseIntroduction })),
);

export function WhatsNewCoordinator({ opened, onOpen, onClose, onTrySearch, ready, version, bootstrapBlocking, gateRequiredOnLaunch }: {
  opened: boolean; onOpen: () => void; onClose: () => void; onTrySearch: () => void;
  ready: boolean; version: string | null;
  bootstrapBlocking: boolean;
  // The same request as the bootstrap coordinator's, which shares this query key.
  gateRequiredOnLaunch: boolean;
}) {
  const desktop = isTauriApp();
  const packaged = desktop && !import.meta.env.DEV;
  const reducedMotion = useReducedMotion();
  const updates = useOptionalAppUpdate();
  const shown = useRef(false);
  // Reuse the bootstrap coordinator's query: never announce a feature over first-launch setup.
  const bootstrap = useQuery({
    queryKey: [`${APP_CHANNEL}-bootstrap-status`],
    queryFn: () => get<{ setupState?: string; needsChoice: boolean; blockingReason: string | null }>(
      bootstrapStatusPath(APP_CHANNEL === "alpha" ? "alpha" : "beta", gateRequiredOnLaunch)),
    enabled: desktop && APP_CHANNEL !== "stable" && ready,
    staleTime: Infinity,
    retry: 1,
  });
  const setupComplete = APP_CHANNEL === "stable" || (bootstrap.data?.setupState === "complete" && !bootstrap.data.needsChoice && !bootstrap.data.blockingReason);
  useEffect(() => {
    if (!packaged || !ready || bootstrapBlocking || !setupComplete || !version || !isAfterReleaseIntroBaseline(version) ||
      opened || updates?.modalOpen || shown.current || releaseIntroWasSeen(window.localStorage)) return;
    // A long-running startup dialog defers the announcement. Only an
    // explicit dismissal records it as seen, including in another window.
    let disposed = false;
    const announce = () => {
      if (disposed || shown.current || document.querySelector('[role="dialog"], [role="alertdialog"]')) return;
      observer.disconnect();
      if (releaseIntroWasSeen(window.localStorage)) return;
      shown.current = true;
      onOpen();
    };
    const observer = new MutationObserver(announce);
    observer.observe(document.body, { childList: true, subtree: true });
    const timer = window.setTimeout(announce, 350);
    return () => { disposed = true; observer.disconnect(); window.clearTimeout(timer); };
  }, [packaged, ready, bootstrapBlocking, setupComplete, version, opened, updates?.modalOpen, onOpen]);
  const close = () => {
    shown.current = true;
    if (packaged && version && isAfterReleaseIntroBaseline(version)) markReleaseIntroSeen(window.localStorage);
    onClose();
  };
  return <Modal opened={opened} onClose={close} title={
    <Group gap="xs" wrap="nowrap">
      <span className={styles.logo} aria-hidden />
      <Text component="span" fw={700} className={styles.brand}>{APP_BRANDING.headerTitle}</Text>
      {APP_BRANDING.badgeLabel && <Badge variant="filled" size="sm" radius="sm" className="cx-channel-badge">{APP_BRANDING.badgeLabel}</Badge>}
      <Text component="span" ml="auto" size="sm" fw={700}>What’s new</Text>
    </Group>
  } closeButtonProps={{ "aria-label": "Close What’s New" }} size="53.25rem" centered padding={0} radius="lg"
    overlayProps={{ backgroundOpacity: 0.32, blur: 1.5 }}
    classNames={{ content: styles.modalContent, body: styles.modalBody, header: styles.modalHeader, title: styles.modalTitle }}>
    {opened && (
      <Suspense fallback={<Center h={320}><Loader /></Center>}>
        <ReleaseIntroduction onClose={close} onChooseFolders={() => { close(); onTrySearch(); }} reducedMotion={Boolean(reducedMotion)} />
      </Suspense>
    )}
  </Modal>;
}
