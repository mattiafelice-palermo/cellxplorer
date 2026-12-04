// Spec 126.5: native Windows notification for an AI approval request.
import { isTauriApp } from "./downloads";
import { isAiApprovalNotificationActivation } from "./notificationPreferences";

export const AI_APPROVAL_NOTIFICATION_EVENT = "ai-approval-notification-activated";

export async function showAiApprovalNotification(client: string, summary: string): Promise<boolean> {
  if (!isTauriApp()) return false;
  try {
    const { invoke } = await import("@tauri-apps/api/core");
    await invoke("show_ai_approval_notification", { client, summary });
    return true;
  } catch { return false; }
}

export async function listenForAiApprovalNotification(onActivate: () => void): Promise<() => void> {
  if (!isTauriApp()) return () => undefined;
  try {
    const { listen } = await import("@tauri-apps/api/event");
    return await listen<unknown>(AI_APPROVAL_NOTIFICATION_EVENT, (event) => {
      if (isAiApprovalNotificationActivation(event.payload)) onActivate();
    });
  } catch { return () => undefined; }
}
