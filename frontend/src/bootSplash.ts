// The first paint lives outside the React root so mounting the shell doesn't
// interrupt it. It is consumed once, even under StrictMode or a later retry.
export function updateBootSplash(pending: boolean, onDesktopReady?: () => void) {
  const splash = document.getElementById("cx-boot-splash");
  if (!splash || splash.inert) return;

  const reveal = (animate: boolean) => {
    const root = document.getElementById("root");
    if (root) root.inert = false;
    splash.inert = true;
    if (onDesktopReady) {
      splash.remove();
      onDesktopReady();
      return;
    }
    if (!animate || matchMedia("(prefers-reduced-motion: reduce)").matches) {
      splash.remove();
      return;
    }
    const fade = splash.animate([{ opacity: 1 }, { opacity: 0 }], {
      duration: 160, easing: "ease-out", fill: "forwards",
    });
    fade.onfinish = fade.oncancel = () => splash.remove();
  };

  // Setup and update dialogs can arrive via a portal before the sidecar.
  const dialog = '[role="dialog"], [role="alertdialog"]';
  const hasDialog = document.querySelector(dialog);
  if (!pending || hasDialog) {
    reveal(!hasDialog);
    return;
  }
  const observer = new MutationObserver(() => {
    if (document.querySelector(dialog)) {
      observer.disconnect();
      reveal(false);
    }
  });
  observer.observe(document.body, { childList: true, subtree: true });
  return () => observer.disconnect();
}
