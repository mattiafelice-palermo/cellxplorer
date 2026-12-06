import { Group, Modal, Text, Tooltip } from "@mantine/core";
import { IconInfoCircle } from "@tabler/icons-react";
import { ReactNode, useId } from "react";

import styles from "./ImportModalShell.module.css";

/** Width shared by every import step so advancing never resizes the dialog. */
export const IMPORT_MODAL_WIDTH = "96rem";

/**
 * The common shell for the three import steps.
 *
 * The steps were built incrementally and had drifted into three different
 * layouts: actions in a footer, actions inside the modal title, and actions in
 * a toolbar under the tabs. Worse, notices and progress were injected *above*
 * the panes, so the region the user was reading moved down by as much as 230 px
 * as state changed.
 *
 * Everything here exists to keep that region still: one fixed geometry, a
 * single scrolling work area, and footer slots that occupy layout whether or
 * not they currently render anything.
 */
export function ImportModalShell({
  opened,
  onClose,
  title,
  step,
  totalSteps = 3,
  titleInfo,
  titleAction,
  notice,
  progress,
  actions,
  closeDisabled = false,
  closeDisabledReason,
  escapeDisabled = false,
  fill = false,
  children,
}: {
  opened: boolean;
  onClose: () => void;
  title: string;
  step?: number;
  totalSteps?: number;
  /** Standing explanation, as an info affordance rather than a paragraph. */
  titleInfo?: string;
  titleAction?: ReactNode;
  /** Warnings and conflicts. Rendered in a reserved footer slot. */
  notice?: ReactNode;
  /** Progress reporting. Rendered in a reserved footer slot. */
  progress?: ReactNode;
  /** Footer buttons. Wrap trailing controls in `ImportModalPrimaryActions`. */
  actions?: ReactNode;
  closeDisabled?: boolean;
  /** Says why the close button does nothing while `closeDisabled` holds. */
  closeDisabledReason?: string;
  /** A nested popup owns Escape while leaving the loader's close button usable. */
  escapeDisabled?: boolean;
  /**
   * Let the step own its scrolling. The work area then fills the dialog without
   * scrolling itself, and `children` must manage height (a column that ends in
   * its own scrollable regions). Use this when a step has a tall side panel
   * that would otherwise scroll the whole dialog, taking the toolbar with it.
   */
  fill?: boolean;
  children: ReactNode;
}) {
  const closeReasonId = useId();
  return (
    <Modal
      opened={opened}
      onClose={closeDisabled ? () => undefined : onClose}
      closeOnEscape={!closeDisabled && !escapeDisabled}
      closeButtonProps={closeDisabled ? {
        "aria-disabled": true,
        // The name stays "Close"; the reason is its description. Mantine's own
        // close button cannot take a Mantine Tooltip, so the title attribute
        // shows the reason on hover.
        "aria-label": "Close",
        "aria-describedby": closeDisabledReason ? closeReasonId : undefined,
        title: closeDisabledReason,
        style: { opacity: 0.4, cursor: "not-allowed" },
      } : undefined}
      // A plain string keeps the accessible name to the step itself. Step 2
      // previously nested its buttons here, so screen readers announced
      // "Choose files to importBackContinue with 12 files".
      title={
        <Group gap="xs" wrap="nowrap">
          <Text size="lg" fw={500}>
            {title}
          </Text>
          {step !== undefined && (
            <Text size="sm" c="dimmed">
              Step {step} of {totalSteps}
            </Text>
          )}
          {titleInfo && (
            <Tooltip label={titleInfo} multiline w={320} withArrow>
              <IconInfoCircle
                size={16}
                aria-label={titleInfo}
                tabIndex={0}
                style={{ cursor: "help", opacity: 0.7 }}
              />
            </Tooltip>
          )}
          {titleAction}
        </Group>
      }
      size={IMPORT_MODAL_WIDTH}
      // All import steps swap in one React update. Disable independent exit/
      // enter fades so their backdrops cannot reveal the page between steps.
      transitionProps={{ duration: 0 }}
      classNames={{ content: styles.content, body: styles.body }}
    >
      {closeDisabled && closeDisabledReason && (
        <span id={closeReasonId} style={{ display: "none" }}>{closeDisabledReason}</span>
      )}
      <div className={fill ? styles.workFill : styles.work}>{children}</div>
      <div className={styles.footer}>
        {notice !== undefined && notice !== null && <div className={styles.slot}>{notice}</div>}
        {progress !== undefined && progress !== null && <div className={styles.slot}>{progress}</div>}
        {actions && <div className={styles.actions}>{actions}</div>}
      </div>
    </Modal>
  );
}

/** Right-aligned trailing group: secondary actions left, primary action last. */
export function ImportModalPrimaryActions({ children }: { children: ReactNode }) {
  return <div className={styles.actionsEnd}>{children}</div>;
}

/** Inline info affordance, replacing a standing explanatory sentence. */
export function ImportInfoHint({ label }: { label: string }) {
  return (
    <Tooltip label={label} multiline w={320} withArrow>
      <IconInfoCircle
        size={15}
        aria-label={label}
        tabIndex={0}
        style={{ cursor: "help", opacity: 0.7, flex: "none" }}
      />
    </Tooltip>
  );
}
