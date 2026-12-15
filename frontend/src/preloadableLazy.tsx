// Spec 138 D4: dialogs that start closed stay out of the boot bundle. Their
// chunks are fetched at idle after the first screen (`preload`), so opening one
// later renders at once, as a static import did: same component, no fallback
// frame. A dialog that main kept mounted while closed and now mounts on first
// open is wrapped in `openAfterMount`, so its Mantine transition still plays.

import { lazy, Suspense, useEffect, useState, type ComponentType } from "react";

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
 * Renders a dialog closed on its first commit and open from the next, when
 * asked to open. Mantine's Modal plays its enter transition and records the
 * element to return focus to only when `opened` changes, never at mount, so a
 * dialog first mounted already open would otherwise appear without either.
 */
export function openAfterMount<P extends { opened: boolean }>(Dialog: ComponentType<P>): ComponentType<P> {
  function OpenAfterMount(props: P) {
    const [mountedClosed, setMountedClosed] = useState(false);
    useEffect(() => setMountedClosed(true), []);
    return <Dialog {...props} opened={props.opened && mountedClosed} />;
  }
  return OpenAfterMount;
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
