// Spec 126.5: approval cards and the active-session list in Activity Center → AI activity.
import { Alert, Badge, Box, Button, Group, Paper, Stack, Text } from "@mantine/core";
import { notifications } from "@mantine/notifications";
import { useMutation, useQueryClient } from "@tanstack/react-query";

import {
  decideMcpApproval, exportMcpSessionSentRecord, revokeMcpSession,
  type McpApprovalDecision, type McpApprovals, type McpPendingApproval,
} from "../../api";
import { approvalButtons, approvalNotificationText, grantsLabel } from "./mcpPolicy";
import { sessionSentLabel } from "./mcpVisibilityPolicy";

export const MCP_APPROVALS_QUERY_KEY = ["mcp-approvals"];

function ageLabel(iso: string, now = Date.now()): string {
  const seconds = Math.max(0, Math.round((now - Date.parse(iso)) / 1000));
  return seconds < 60 ? "just now" : `${Math.floor(seconds / 60)} min ago`;
}

function ApprovalCard({ approval, busy, onDecide }: {
  approval: McpPendingApproval; busy: boolean; onDecide: (decision: McpApprovalDecision) => void;
}) {
  const text = approvalNotificationText(approval.client_name, approval.summary);
  return (
    <Paper withBorder p="sm">
      <Stack gap="xs">
        <Group justify="space-between" wrap="nowrap" align="flex-start" gap="xs">
          <Box style={{ minWidth: 0 }}>
            <Text size="sm" fw={700}>
              {text.client} asks to {text.summary}
            </Text>
            <Text size="xs" c="dimmed">
              {approval.reason === "bulk" ? "Many changes in a short time · " : ""}
              {approval.asked_in_client ? "Also asked in the AI client · " : ""}
              {ageLabel(approval.created_at)}
            </Text>
            {approval.accepted_findings && approval.accepted_findings.length > 0 ? (
              <Alert color="orange" variant="light" mt={4} p="xs" role="group" aria-label="Findings the assistant accepts on your behalf">
                <Stack gap={0}>
                  {approval.accepted_findings.map((line, index) => (
                    <Text key={index} size="xs" fw={index === 0 ? 600 : undefined} style={{ wordBreak: "break-word", whiteSpace: "pre-wrap" }}>{line}</Text>
                  ))}
                </Stack>
              </Alert>
            ) : null}
            {approval.details && approval.details.length > 0 ? (
              <Stack gap={0} mt={4} style={{ maxHeight: 140, overflowY: "auto" }} role="group" tabIndex={0} aria-label="Details of this request">
                {approval.details.map((line, index) => (
                  <Text key={index} size="xs" c="dimmed" style={{ wordBreak: "break-all", whiteSpace: "pre-wrap" }}>{line}</Text>
                ))}
              </Stack>
            ) : null}
          </Box>
          <Badge variant="light" color="orange" size="sm" style={{ flexShrink: 0 }}>Approval needed</Badge>
        </Group>
        <Group gap="xs">
          {approvalButtons(approval.category, approval.once_only === true).map((button) => (
            <Button
              key={button.decision}
              size="xs"
              variant={button.primary ? "filled" : "default"}
              disabled={busy}
              onClick={() => onDecide(button.decision)}
            >
              {button.label}
            </Button>
          ))}
        </Group>
      </Stack>
    </Paper>
  );
}

export function AiApprovals({ approvals }: { approvals: McpApprovals | undefined }) {
  const queryClient = useQueryClient();
  const refresh = () => {
    void queryClient.invalidateQueries({ queryKey: MCP_APPROVALS_QUERY_KEY });
    void queryClient.invalidateQueries({ queryKey: ["mcp-tasks"] });
  };
  const decide = useMutation({
    mutationFn: (input: { id: string; decision: McpApprovalDecision }) => decideMcpApproval(input.id, input.decision),
    onSuccess: refresh,
    onError: (error: Error) => {
      notifications.show({ message: error.message || "Could not send the answer.", color: "red" });
      refresh();
    },
  });
  const revoke = useMutation({
    mutationFn: revokeMcpSession,
    onSuccess: refresh,
    onError: (error: Error) => {
      notifications.show({ message: error.message || "Could not revoke the grants.", color: "red" });
      refresh();
    },
  });
  const exportRecord = useMutation({
    mutationFn: exportMcpSessionSentRecord,
    onSuccess: (saved) => notifications.show({ message: `Saved ${saved.file_name} in your Downloads.`, color: "teal" }),
    onError: (error: Error) => notifications.show({ message: error.message || "Could not save the record.", color: "red" }),
  });
  const pending = approvals?.pending ?? [];
  const sessions = approvals?.sessions ?? [];
  return (
    <Stack gap="sm" mb="md">
      {pending.map((approval) => (
        <ApprovalCard
          key={approval.approval_id}
          approval={approval}
          busy={decide.isPending}
          onDecide={(decision) => decide.mutate({ id: approval.approval_id, decision })}
        />
      ))}
      {pending.length > 0 ? (
        <Alert color="gray" variant="light" p="xs">
          The assistant is told to repeat the call once you have answered. Allowing once covers one call.
        </Alert>
      ) : null}
      {sessions.length > 0 ? (
        <Stack gap={6}>
          <Text size="sm" fw={600}>Sessions</Text>
          {sessions.map((session) => (
            <Group key={session.session_id} justify="space-between" wrap="nowrap" gap="xs">
              <Box style={{ minWidth: 0 }}>
                <Text size="sm" truncate>{session.client_name ?? "AI client"}</Text>
                <Text size="xs" c="dimmed">{grantsLabel(session.grants)} · last call {ageLabel(session.last_call_at)}</Text>
                <Text size="xs" c="dimmed">{sessionSentLabel(session.sent)}</Text>
              </Box>
              <Group gap="xs" wrap="nowrap" style={{ flexShrink: 0 }}>
                <Button
                  size="xs"
                  variant="default"
                  disabled={exportRecord.isPending || !session.sent?.count}
                  onClick={() => exportRecord.mutate(session.session_id)}
                >
                  Export record
                </Button>
                <Button
                  size="xs"
                  variant="default"
                  disabled={revoke.isPending || (session.grants !== "all" && session.grants.length === 0)}
                  onClick={() => revoke.mutate(session.session_id)}
                >
                  Revoke
                </Button>
              </Group>
            </Group>
          ))}
        </Stack>
      ) : null}
    </Stack>
  );
}
