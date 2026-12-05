// Spec 126.5: the connected sessions in Activity Center → AI activity, with their grants, Revoke and
// the sent record. CellXplorer asks nothing here: every approval is a question in the AI client (Spec 126.20).
import { Box, Button, Group, Stack, Text } from "@mantine/core";
import { notifications } from "@mantine/notifications";
import { useMutation, useQueryClient } from "@tanstack/react-query";

import { exportMcpSessionSentRecord, revokeMcpSession, type McpSessions } from "../../api";
import { grantsLabel } from "./mcpPolicy";
import { sessionSentLabel } from "./mcpVisibilityPolicy";

export const MCP_SESSIONS_QUERY_KEY = ["mcp-sessions"];

function ageLabel(iso: string, now = Date.now()): string {
  const seconds = Math.max(0, Math.round((now - Date.parse(iso)) / 1000));
  return seconds < 60 ? "just now" : `${Math.floor(seconds / 60)} min ago`;
}

export function AiSessions({ data }: { data: McpSessions | undefined }) {
  const queryClient = useQueryClient();
  const refresh = () => {
    void queryClient.invalidateQueries({ queryKey: MCP_SESSIONS_QUERY_KEY });
  };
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
  const sessions = data?.sessions ?? [];
  if (sessions.length === 0) return null;
  return (
    <Stack gap="sm" mb="md">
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
