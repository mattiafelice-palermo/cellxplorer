// Spec 138 D4: dialogs that start closed stay out of the boot bundle. Their
// chunks are fetched at idle after the first screen (`preload`), so opening one
// later renders at once, exactly as a static import did: same component, same
// Mantine transition, no fallback frame.

import { lazy, Suspense, useState, type ComponentType } from "react";

export interface Preloadable<P extends object> {
  /** Renders the component; until its chunk arrives, nothing (a closed dialog). */
  Component: ComponentType<P>;
  /** Fetches the chunk; repeated calls share one request, a failed one is retried. */
  preload: () => Promise<unknown>;
}

export function preloadable<P extends object>(load: () => Promise<ComponentType<P>>): Preloadable<P> {
  let loaded: ComponentType<P> | null = null;
  let pending: Promise<ComponentType<P>> | null = null;
  const preload = () => {
    pending ??= load().then(
      (component) => (loaded = component),
      (error: unknown) => {
        pending = null;
        throw error;
      },
    );
    return pending;
  };
  // React.lazy's props type cannot follow a generic P; it renders the same component.
  const Deferred = lazy(() => preload().then((component) => ({ default: component }))) as unknown as ComponentType<P>;
  function PreloadableComponent(props: P) {
    // An instance keeps the type it started with, so a chunk that arrives
    // while it is open never remounts it (and never drops typed text).
    const [Direct] = useState<ComponentType<P> | null>(() => loaded);
    if (Direct) return <Direct {...props} />;
    return (
      <Suspense fallback={null}>
        <Deferred {...props} />
      </Suspense>
    );
  }
  return { Component: PreloadableComponent, preload };
}

/**
 * Mounts a dialog the first time it opens and keeps it mounted afterwards, so
 * its closing transition plays as before. A dialog that never opens loads nothing.
 */
export function useMountedOnceOpened(opened: boolean): boolean {
  const [mounted, setMounted] = useState(opened);
  if (opened && !mounted) setMounted(true);
  return mounted || opened;
}
