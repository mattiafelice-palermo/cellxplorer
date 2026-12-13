import { Badge, Center, Group, Loader, Modal, Text } from "@mantine/core";
import { useReducedMotion } from "@mantine/hooks";
import { useQuery } from "@tanstack/react-query";
import { lazy, Suspense, useEffect, useRef } from "react";

import { get } from "../api";
import { APP_CHANNEL, APP_BRANDING } from "../appChannel";
import { isTauriApp } from "../downloads";
import { isAfterReleaseIntroBaseline, markReleaseIntroSeen, releaseIntroWasSeen } from "../whatsNew";
import styles from "./ReleaseIntroduction.module.css";
import { useOptionalAppUpdate } from "./AppUpdateCoordinator";

const ReleaseIntroduction = lazy(() =>
  import("./ReleaseIntroduction").then((module) => ({ default: module.ReleaseIntroduction })),
);

/** Spec 129.1 D: how long What's new waits at startup for an open dialog to close. */
const WHATS_NEW_DIALOG_WAIT_MS = 3000;

export function WhatsNewCoordinator({ opened, onOpen, onClose, onTrySearch, ready, version, bootstrapBlocking }: {
  opened: boolean; onOpen: () => void; onClose: () => void; onTrySearch: () => void;
  ready: boolean; version: string | null;
  bootstrapBlocking: boolean;
}) {
  const desktop = isTauriApp();
  const packaged = desktop && !import.meta.env.DEV;
  const reducedMotion = useReducedMotion();
  const updates = useOptionalAppUpdate();
  const shown = useRef(false);
  // Reuse the bootstrap coordinator's query: never announce a feature over first-launch setup.
  const bootstrap = useQuery({
    queryKey: [`${APP_CHANNEL}-bootstrap-status`],
    queryFn: () => get<{ setupState?: string; needsChoice: boolean; blockingReason: string | null }>(`/api/${APP_CHANNEL}-bootstrap/status`),
    enabled: desktop && APP_CHANNEL !== "stable" && ready,
    staleTime: Infinity,
    retry: 1,
  });
  const setupComplete = APP_CHANNEL === "stable" || (bootstrap.data?.setupState === "complete" && !bootstrap.data.needsChoice && !bootstrap.data.blockingReason);
  useEffect(() => {
    if (!packaged || !ready || bootstrapBlocking || !setupComplete || !version || !isAfterReleaseIntroBaseline(version) ||
      opened || updates?.modalOpen || shown.current || releaseIntroWasSeen(window.localStorage)) return;
    // Wait for any existing dialog to close; never interrupt an import or setup
    // decision. Spec 129.1 D: What's new belongs to startup. A dialog still open
    // after a short wait is the user's work, so this launch skips it without
    // marking it seen; it shows at the next launch instead of popping up later.
    const eligibleAt = Date.now();
    const announce = () => {
      if (shown.current) return;
      if (document.querySelector('[role="dialog"]')) {
        if (Date.now() - eligibleAt >= WHATS_NEW_DIALOG_WAIT_MS) {
          shown.current = true;
          observer.disconnect();
        }
        return;
      }
      shown.current = true;
      observer.disconnect();
      onOpen();
    };
    const observer = new MutationObserver(announce);
    observer.observe(document.body, { childList: true, subtree: true });
    const timer = window.setTimeout(announce, 350);
    const deadline = window.setTimeout(announce, WHATS_NEW_DIALOG_WAIT_MS);
    return () => { observer.disconnect(); window.clearTimeout(timer); window.clearTimeout(deadline); };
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
