import { useEffect, useLayoutEffect, useState, type KeyboardEvent, type MutableRefObject, type Ref, type RefObject } from "react";
import { Box, Group, Popover, Stack, Text, TextInput, Tooltip, UnstyledButton } from "@mantine/core";
import { useElementSize } from "@mantine/hooks";
import { IconAlertTriangle } from "@tabler/icons-react";
import { importPathEditAction, parseImportPathBreadcrumbs } from "../importPathBreadcrumbs";
import { importPathCharBudget, truncateImportPathBreadcrumbs } from "../importPathDisplay";

/**
 * Spec 131 C: the Load cells path editor holds its own draft. A key press
 * re-renders only this component; the picker (and its folder listing) hears
 * about the draft only on Enter, Escape or blur, as before.
 */
export function ImportPathEditor({
  initialPath,
  inputRef,
  error,
  onClearError,
  onSubmit,
  onCancel,
  onBlur,
}: {
  /** The committed path; a new value (a listing that opened) replaces the draft. */
  initialPath: string;
  inputRef: Ref<HTMLInputElement>;
  error: string | null;
  onClearError: () => void;
  onSubmit: (path: string) => void;
  onCancel: () => void;
  onBlur: () => void;
}) {
  const [draft, setDraft] = useState(initialPath);
  useEffect(() => { setDraft(initialPath); }, [initialPath]);

  const handleKeyDown = (event: KeyboardEvent<HTMLInputElement>) => {
    const action = importPathEditAction(event.key, draft);
    if (!action) return;
    event.preventDefault();
    if (action === "cancel") {
      // Escape belongs to the inline path editor first; don't let the modal
      // also receive it and close while the user is discarding a bad path.
      event.stopPropagation();
      onCancel();
    } else {
      onSubmit(draft.trim());
    }
  };

  return (
    <Popover
      opened={Boolean(error)}
      onClose={onClearError}
      position="bottom-start"
      withArrow
      shadow="md"
      withinPortal
    >
      <Popover.Target>
        <TextInput
          ref={inputRef}
          variant="unstyled"
          value={draft}
          onChange={(event) => {
            setDraft(event.currentTarget.value);
            if (error) onClearError();
          }}
          onKeyDown={handleKeyDown}
          // Mantine's modal listens for Escape on the window in the capture
          // phase; this attribute leaves Escape to the path editor.
          data-mantine-stop-propagation="true"
          onBlur={onBlur}
          aria-label="Current folder path"
          aria-invalid={Boolean(error)}
          style={{ flex: 1, minWidth: 0 }}
        />
      </Popover.Target>
      <Popover.Dropdown maw={360}>
        <Group align="flex-start" gap="xs" wrap="nowrap">
          <IconAlertTriangle size={16} color="var(--mantine-color-red-6)" />
          <Stack gap={2}>
            <Text size="sm" fw={600}>Couldn't open this folder</Text>
            <Text size="xs" c="dimmed" role="alert">{error}</Text>
          </Stack>
        </Group>
      </Popover.Dropdown>
    </Popover>
  );
}

/**
 * The read-only path as breadcrumbs. The end stays visible: leading folders
 * fold into "…" when the bar is too narrow, and the bar scrolls to its end.
 */
export function ImportPathBreadcrumbBar({
  path,
  navRef,
  onNavigate,
  onEdit,
}: {
  path: string;
  navRef: MutableRefObject<HTMLDivElement | null>;
  onNavigate: (path: string) => void;
  onEdit: () => void;
}) {
  const { ref: measureRef, width } = useElementSize<HTMLDivElement>();
  const breadcrumbs = parseImportPathBreadcrumbs(path);
  const { hidden, shown } = truncateImportPathBreadcrumbs(breadcrumbs, importPathCharBudget(width));
  const hiddenPath = hidden.length ? hidden[hidden.length - 1].targetPath : null;

  useLayoutEffect(() => {
    const nav = navRef.current;
    if (nav) nav.scrollLeft = nav.scrollWidth;
  }, [navRef, path, width, shown.length]);

  return (
    <Box ref={measureRef as RefObject<HTMLDivElement>} style={{ flex: 1, minWidth: 0 }}>
      <Box ref={navRef} component="nav" aria-label="Current folder path" style={{ minWidth: 0, overflow: "hidden", whiteSpace: "nowrap" }}>
        <Group gap={3} wrap="nowrap" style={{ minWidth: 0, minHeight: 36 }}>
          {/* Spec 131 review L3: the button opens the path editor, so it says so; the tooltip also
              shows the folded start of the path. */}
          {hiddenPath && <Tooltip label={`Edit path. Hidden start: ${hiddenPath}`} withArrow>
            <UnstyledButton type="button" aria-label={`Edit path (hidden start: ${hiddenPath})`} onClick={onEdit} style={{ borderRadius: 4, padding: "5px 6px", color: "var(--mantine-color-dimmed)" }}>…</UnstyledButton>
          </Tooltip>}
          {shown.map((breadcrumb, index) => {
            const current = index === shown.length - 1;
            // The current folder may shrink; it loses its *start* (leading "…"), so the end of the
            // path always stays visible. The rtl box only places the ellipsis; the isolated span
            // keeps the name in normal reading order.
            return <Group key={breadcrumb.targetPath} gap={3} wrap="nowrap" style={current ? { minWidth: 0, flex: "0 1 auto" } : { flexShrink: 0 }}>
              {(index > 0 || hiddenPath) && <Text size="sm" c="dimmed" aria-hidden="true">›</Text>}
              <Tooltip label={breadcrumb.targetPath} withArrow>
                <UnstyledButton type="button" onClick={() => onNavigate(breadcrumb.targetPath)} aria-current={current ? "location" : undefined} style={{ maxWidth: current ? "100%" : 240, minWidth: 0, overflow: "hidden", textOverflow: "ellipsis", whiteSpace: "nowrap", direction: current ? "rtl" : undefined, textAlign: "left", borderRadius: 4, padding: "5px 6px", color: current ? "var(--mantine-color-text)" : "var(--mantine-primary-color-7)" }}>{current ? <span dir="ltr" style={{ unicodeBidi: "isolate" }}>{breadcrumb.label}</span> : breadcrumb.label}</UnstyledButton>
              </Tooltip>
            </Group>;
          })}
        </Group>
      </Box>
    </Box>
  );
}
