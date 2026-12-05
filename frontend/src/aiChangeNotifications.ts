// Spec 126.12: native Windows notification when an AI client creates or changes something.
import { isTauriApp } from "./downloads";
import { isAiChangeNotificationActivation, type AiChangeNotificationActivation } from "./notificationPreferences";

export const AI_CHANGE_NOTIFICATION_EVENT = "ai-change-notification-activated";

export async function showAiChangeNotification(
  client: string, text: string, targetKind: string, targetId: string,
): Promise<boolean> {
  if (!isTauriApp()) return false;
  try {
    const { invoke } = await import("@tauri-apps/api/core");
    await invoke("show_ai_change_notification", { client, text, targetKind, targetId });
    return true;
  } catch { return false; }
}

export async function listenForAiChangeNotification(
  onActivate: (activation: AiChangeNotificationActivation) => void,
): Promise<() => void> {
  if (!isTauriApp()) return () => undefined;
  try {
    const { listen } = await import("@tauri-apps/api/event");
    return await listen<unknown>(AI_CHANGE_NOTIFICATION_EVENT, (event) => {
      if (isAiChangeNotificationActivation(event.payload)) onActivate(event.payload);
    });
  } catch { return () => undefined; }
}
