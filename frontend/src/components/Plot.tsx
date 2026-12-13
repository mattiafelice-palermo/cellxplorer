// Plotly wrapped for bundling with Vite (dist-min build + factory).
import { LiveLegend, useMeasuredLegend } from "../features/analyses/editor/plotting/LiveLegend";
import type { PlotStyle } from "../api";
import Plotly from "plotly.js-dist-min";
import type { Figure, PlotParams } from "react-plotly.js";
import factoryModule from "react-plotly.js/factory";
import { createContext, useContext, useEffect, useId, useLayoutEffect, useMemo, useRef, useState } from "react";
import { resolvePlotlyFactory } from "./plotFactory";
import { referenceDragConfig, referenceLabelMoves, type ReferenceLabelMove } from "../features/analyses/editor/plotting/plotReferenceLines";
import { liveCycleShadeCss } from "../features/analyses/editor/families/time-capacity/liveCycleShades";
import {
  hidePlotSurface,
  holdPlotOpening,
  prefersReducedMotion,
  startPlotEntrance,
  type PlotEntrance,
} from "../features/analyses/editor/plotting/plotEntrance";
import {
  disposePlotlyCssZoomHoverCompensation,
  installPlotlyCssZoomHoverCompensation,
  plotlyGuiRelayout,
} from "../features/analyses/editor/plotting/plotRuntime";
import { settledRelayoutEvent, type NavigationRanges } from "../features/analyses/editor/plotting/plotNavigation";
import { attachPlotNavigation, type PlotNavigationOptions } from "../features/analyses/editor/plotting/plotNavigationRuntime";
import { attachPlotEditing } from "../features/analyses/editor/plotting/plotEditRuntime";
import type { PlotEditTarget } from "../features/analyses/editor/plotting/plotEditTargets";
import {
  blockPlotlyLegendVisibility,
  disablePlotlyLegendVisibility,
} from "../features/analyses/editor/policies/analysisVisibility";

const createPlotlyComponent = resolvePlotlyFactory(factoryModule);

const PlotlyComponent = createPlotlyComponent(Plotly as never);

/**
 * Plotly copies every config key it is given, so an explicit `undefined` replaces its own default. For
 * a list option such as `modeBarButtonsToRemove` it then throws part-way through drawing, and the figure
 * is left with a legend and nothing else. An absent key keeps the default. The object is returned as it
 * is when there is nothing to drop: react-plotly.js redraws whenever its reference changes.
 */
function definedPlotConfig(config: PlotParams["config"]): PlotParams["config"] {
  if (!config || Object.values(config).every((value) => value !== undefined)) return config;
  return Object.fromEntries(Object.entries(config).filter(([, value]) => value !== undefined));
}

type PlotTraceVisibility = readonly (boolean | "legendonly")[];

type PlotTraceVisibilityStyle = {
  opacity: number;
  showlegend: boolean;
};

type PlotlyGraphDiv = HTMLElement & {
  _fullLayout?: Plotly.Layout;
  calcdata?: Array<Array<{ trace?: { type?: string } }>>;
  once?: (eventName: string, listener: () => void) => void;
  removeListener?: (eventName: string, listener: () => void) => void;
};

function hasScatterGlVisibilityChange(
  graphDiv: HTMLElement,
  data: PlotParams["data"],
  changed: readonly { index: number }[],
): boolean {
  const typedGraphDiv = graphDiv as PlotlyGraphDiv;
  return changed.some(({ index }) => {
    const dataTrace = data[index] as (Plotly.Data & { type?: string }) | undefined;
    return (
      dataTrace?.type === "scattergl" ||
      typedGraphDiv.calcdata?.[index]?.[0]?.trace?.type === "scattergl"
    );
  });
}

type PlotFrameHold = {
  remove(): void;
};

function holdVisibleScatterGlFrame(graphDiv: HTMLElement): PlotFrameHold | null {
  const sourceCanvases = Array.from(
    graphDiv.querySelectorAll<HTMLCanvasElement>(
      ".gl-canvas-context, .gl-canvas-focus",
    ),
  );
  const overlays: HTMLCanvasElement[] = [];

  for (const source of sourceCanvases) {
    const parent = source.parentElement;
    if (!parent || source.width === 0 || source.height === 0) continue;

    const overlay = document.createElement("canvas");
    overlay.className = "cellxplorer-gl-frame-hold";
    overlay.width = source.width;
    overlay.height = source.height;
    overlay.style.cssText = source.style.cssText;
    overlay.style.pointerEvents = "none";

    const context = overlay.getContext("2d");
    if (!context) continue;
    try {
      context.drawImage(source, 0, 0);
    } catch {
      continue;
    }

    parent.appendChild(overlay);
    overlays.push(overlay);
  }

  if (overlays.length === 0) return null;

  let removed = false;
  return {
    remove() {
      if (removed) return;
      removed = true;
      for (const overlay of overlays) overlay.remove();
    },
  };
}

type PlotProps = PlotParams & {
  legendStyle?: PlotStyle;
  onLegendMove?: (x: number, y: number) => void;
  /** Persist moves of owned reference labels; every other relayout remains family-owned. */
  onReferenceLabelMove?: (moves: ReferenceLabelMove[]) => void;
  /**
   * Optional display-only visibility applied without replacing the figure.
   * Plotly.react treats a changed trace count as a full replot, so callers
   * with a stable trace array can use this for fast local visibility edits.
   */
  traceVisibility?: PlotTraceVisibility;
  /** Apply axis changes alongside a trace-visibility restyle, without Plotly.react. */
  traceVisibilityLayoutUpdate?: Partial<Plotly.Layout>;
  /** Changes only when a visibility or axis-mode edit requests a new fit. */
  traceVisibilityLayoutKey?: string;
  /**
   * Spec 122: fade this surface in on its first draw, with its series in turn. Read once, when the
   * surface mounts; only the live plot of an analysis family card passes it.
   */
  entrance?: boolean;
  /** Exclude transient navigation, placeholders and unconfirmed windows. */
  allowPrevious?: boolean;
  /**
   * Spec 133 C: the app's own pan (Shift + drag, the Pan tool, Alt + drag along one axis) and
   * wheel zoom. Plotly's relayouts during a gesture are withheld; `onRelayout` hears one event,
   * in the shape of Plotly's own zoom, when it ends.
   */
  navigation?: PlotNavigation;
  /**
   * Spec 133 D: double-click a title, axis, legend, series or reference line to open its
   * settings. Its outlines are drawn over the plot, never into the figure.
   */
  editing?: PlotEditing;
};

export type PlotEditing = {
  onEdit: (target: PlotEditTarget) => void;
  onClear: () => void;
  /** The target whose settings are open. */
  selected: PlotEditTarget | null;
};

export type PlotNavigation = PlotNavigationOptions & {
  /** Arm the card's zoom memory just before the finished gesture is reported (wheel has no press). */
  armUserZoom?: () => void;
  onBoxCancel?: () => void;
  /** The ranges of each frame drawn during a gesture. */
  onFrame?: (ranges: NavigationRanges) => void;
};

/**
 * Whether a relayout event is the echo of the axis fit this wrapper is applying:
 * every key it reports must carry the value that fit set. A user gesture that
 * lands while the fit is in flight reports other keys or values and passes on.
 */
export function isOwnRelayout(event: Record<string, unknown>, applying: Record<string, unknown> | null): boolean {
  if (!applying) return false;
  const keys = Object.keys(event);
  return keys.length > 0 && keys.every((key) =>
    key in applying && JSON.stringify(event[key]) === JSON.stringify(applying[key]));
}

// Hold only the figure. Callbacks, editing tools and export actions belong
// exclusively to the current editor. Keep the arrays by reference.
export type PreviousFigure = Pick<PlotProps, "data" | "layout" | "legendStyle" |
  "traceVisibility" | "traceVisibilityLayoutUpdate" | "traceVisibilityLayoutKey">;
export const PreviousFigureContext = createContext<{ current: PreviousFigure | null } | null>(null);

function Plot({ legendStyle, onLegendMove, traceVisibility, traceVisibilityLayoutUpdate, traceVisibilityLayoutKey, onReferenceLabelMove, entrance, allowPrevious = true, navigation, editing, ...props }: PlotProps) {
  const previous = useContext(PreviousFigureContext);
  useLayoutEffect(() => {
    if (previous && entrance && allowPrevious && props.data.length) {
      previous.current = { data: props.data, layout: props.layout, legendStyle,
        traceVisibility, traceVisibilityLayoutUpdate, traceVisibilityLayoutKey };
    }
  }, [previous, entrance, allowPrevious, props.data, props.layout, legendStyle,
    traceVisibility, traceVisibilityLayoutUpdate, traceVisibilityLayoutKey]);
  const graphDivRef = useRef<HTMLElement | null>(null);
  const shadeScope = "cxplot" + useId().replace(/[^a-zA-Z0-9_-]/g, "");
  // Spec 122: decided once per mounted surface. The surface is hidden before the browser can paint
  // Plotly's first frame and revealed by the entrance, or at once on any failure.
  const [entranceOnMount] = useState(() => Boolean(entrance) && !prefersReducedMotion());
  const hiddenSurfaceRef = useRef<ReturnType<typeof hidePlotSurface> | null>(null);
  const entranceRef = useRef<PlotEntrance | null>(null);
  // While this surface is opening, thumbnails and similar background work wait (spec 122).
  const openingRef = useRef<(() => void) | null>(null);
  const endEntrance = () => {
    entranceRef.current?.cancel();
    entranceRef.current = null;
    hiddenSurfaceRef.current?.reveal();
    hiddenSurfaceRef.current = null;
    openingRef.current?.();
    openingRef.current = null;
  };
  // Hand the hidden surface to the entrance as soon as Plotly has drawn into it.
  const beginEntrance = (graph: HTMLElement) => {
    if (!hiddenSurfaceRef.current) return;
    // The entrance owns the opacity from here and always ends visible.
    const entrance = startPlotEntrance(graph);
    entranceRef.current = entrance;
    hiddenSurfaceRef.current.release();
    hiddenSurfaceRef.current = null;
    const release = openingRef.current;
    void entrance.done.then(() => release?.());
  };
  useLayoutEffect(() => {
    if (!entranceOnMount) return;
    // react-plotly.js has created its div (children mount first) but the browser has not painted.
    const surface = document.getElementsByClassName(shadeScope)[0] as HTMLElement | undefined;
    if (!surface) return;
    hiddenSurfaceRef.current = hidePlotSurface(surface);
    openingRef.current = holdPlotOpening();
    // Begin in the first frame the plot is drawn. Plotly's initialized event can come a second later
    // on a busy page, and waiting for it was measured to hold a drawn plot back that long.
    let frame = 0;
    const whenDrawn = () => {
      frame = 0;
      if (!hiddenSurfaceRef.current) return;
      if ((surface as PlotlyGraphDiv)._fullLayout) beginEntrance(surface);
      else frame = requestAnimationFrame(whenDrawn);
    };
    frame = requestAnimationFrame(whenDrawn);
    return () => {
      if (frame) cancelAnimationFrame(frame);
      endEntrance();
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);
  const shadeCss = useMemo(() => liveCycleShadeCss(shadeScope, props.data), [shadeScope, props.data]);
  const latestVisibilityRef = useRef<PlotTraceVisibility | undefined>(traceVisibility);
  latestVisibilityRef.current = traceVisibility;
  const appliedVisibilityRef = useRef<PlotTraceVisibility | null>(null);
  const appliedVisibilityLayoutRef = useRef<Partial<Plotly.Layout> | undefined>(undefined);
  const appliedVisibilityLayoutKeyRef = useRef<string | undefined>(undefined);
  const figureVersionRef = useRef(0);
  const baseVisibilityStylesRef = useRef<PlotTraceVisibilityStyle[]>([]);
  const visibilityUpdateRef = useRef(Promise.resolve());
  const internalVisibilityUpdateDepthRef = useRef(0);
  // Review 1, F3: the axis fit this wrapper is applying, so only its own
  // relayout event is withheld from the card's zoom handling.
  const internalRelayoutRef = useRef<Record<string, unknown> | null>(null);
  const frameHoldsRef = useRef(new Set<PlotFrameHold>());
  const latestVisibilityLayoutRef = useRef(traceVisibilityLayoutUpdate);
  latestVisibilityLayoutRef.current = traceVisibilityLayoutUpdate;
  const latestVisibilityLayoutKeyRef = useRef(traceVisibilityLayoutKey);
  latestVisibilityLayoutKeyRef.current = traceVisibilityLayoutKey;
  const previousFigureRef = useRef<{
    data: PlotParams["data"];
    layout: PlotParams["layout"];
    config: PlotParams["config"];
  } | null>(null);
  const figureUpdatePendingRef = useRef(false);
  const [plotGeneration, setPlotGeneration] = useState(0);
  // Spec 133 C: navigation attaches to the drawn graph div and stays through figure updates.
  const [navigationGraph, setNavigationGraph] = useState<HTMLElement | null>(null);
  const navigatingRef = useRef(false);
  const navigationRef = useRef(navigation);
  navigationRef.current = navigation;
  const onRelayoutRef = useRef(props.onRelayout);
  onRelayoutRef.current = props.onRelayout;
  const navigationWheel = navigation?.wheel;
  useEffect(() => {
    if (!navigationGraph || !navigationWheel) return;
    return attachPlotNavigation(navigationGraph, { wheel: navigationWheel }, {
      onBoxCancel: () => navigationRef.current?.onBoxCancel?.(),
      onGestureStart: () => {
        navigatingRef.current = true;
      },
      onFrame: (ranges) => navigationRef.current?.onFrame?.(ranges),
      onSettle: (ranges) => {
        navigatingRef.current = false;
        navigationRef.current?.armUserZoom?.();
        onRelayoutRef.current?.(settledRelayoutEvent(ranges) as Plotly.PlotRelayoutEvent);
        // The one update the frames' relayouts would have reported.
        const graph = navigationGraph as HTMLElement & { data?: Plotly.Data[]; layout?: Partial<Plotly.Layout> };
        if (graph.isConnected) {
          plotUpdatedRef.current?.({ data: graph.data ?? [], layout: graph.layout ?? {}, frames: [] } as Figure, graph);
        }
      },
      onAbandon: () => {
        navigatingRef.current = false;
      },
    }, { relayout: plotlyGuiRelayout });
  }, [navigationGraph, navigationWheel]);

  const editingRef = useRef(editing);
  editingRef.current = editing;
  const editingHandleRef = useRef<{ refresh: () => void } | null>(null);
  const editingEnabled = Boolean(editing);
  useEffect(() => {
    if (!navigationGraph || !editingEnabled) return;
    const handle = attachPlotEditing(navigationGraph, {
      onEdit: (target) => editingRef.current?.onEdit(target),
      onClear: () => editingRef.current?.onClear(),
      selected: () => editingRef.current?.selected ?? null,
    });
    editingHandleRef.current = handle;
    return () => {
      editingHandleRef.current = null;
      handle.detach();
    };
  }, [navigationGraph, editingEnabled]);
  const editingSelected = editing?.selected ?? null;
  useEffect(() => {
    editingHandleRef.current?.refresh();
  }, [editingSelected]);

  // Plot cards deliberately memoize layout objects because react-plotly.js
  // treats reference changes as update/relayout signals. Add the passive
  // legend flags without discarding that identity on unrelated React renders.
  const measured = useMeasuredLegend(navigationGraph, props.data, props.layout, legendStyle, traceVisibility);
  const passiveLayout = useMemo(
    () => disablePlotlyLegendVisibility(measured.layout),
    [measured.layout],
  );
  const hasReferenceLabelMove = Boolean(onReferenceLabelMove);
  const referenceConfig = useMemo(
    () => {
      const config = definedPlotConfig(props.config);
      return hasReferenceLabelMove ? referenceDragConfig(config, passiveLayout) : config;
    },
    [hasReferenceLabelMove, passiveLayout, props.config],
  );

  useLayoutEffect(() => {
    const previous = previousFigureRef.current;
    if (!previous || previous.data !== props.data) {
      // Plotly.restyle mutates its resident trace objects. Capture the authored
      // values before the first visibility edit so showing a trace restores
      // its real style rather than the opacity:0/showlegend:false hide state.
      baseVisibilityStylesRef.current = props.data.map((trace) => {
        const styledTrace = trace as Plotly.Data & {
          opacity?: number;
          showlegend?: boolean;
        };
        return {
          opacity: Number(styledTrace.opacity ?? 1),
          showlegend: styledTrace.showlegend !== false,
        };
      });
    }
    if (
      previous &&
      (previous.data !== props.data || previous.layout !== passiveLayout || previous.config !== referenceConfig)
    ) {
      // A new figure is never animated: end any entrance before Plotly replaces what it drew.
      endEntrance();
      // Wait until react-plotly.js has completed its Plotly.react call before
      // restyling visibility; otherwise a result replacement could race the
      // old graph and briefly apply indices to the wrong figure.
      figureUpdatePendingRef.current = true;
      figureVersionRef.current += 1;
    }
    previousFigureRef.current = {
      data: props.data,
      layout: passiveLayout,
      config: referenceConfig,
    };
  }, [passiveLayout, referenceConfig, props.data]);

  useEffect(() => {
    const graphDiv = graphDivRef.current;
    const requested = traceVisibility;
    if (!graphDiv || !requested || figureUpdatePendingRef.current) return;
    const queuedFigureVersion = figureVersionRef.current;

    visibilityUpdateRef.current = visibilityUpdateRef.current
      .catch(() => undefined)
      .then(async () => {
        const next = latestVisibilityRef.current;
        if (!next || graphDivRef.current !== graphDiv || figureVersionRef.current !== queuedFigureVersion) return;
        const previous = appliedVisibilityRef.current;
        if (figureUpdatePendingRef.current) return;
        const nextLayout = latestVisibilityLayoutRef.current;
        const nextLayoutKey = latestVisibilityLayoutKeyRef.current;
        const layoutChanged = nextLayoutKey === undefined
          ? nextLayout !== appliedVisibilityLayoutRef.current
          : nextLayoutKey !== appliedVisibilityLayoutKeyRef.current;
        const changed: Array<{ index: number; hidden: boolean }> = [];
        // Plotly.restyle mutates the resident trace objects, and a figure update
        // that keeps the same data reuses them. After such an update a shown
        // trace can still carry an earlier hide (Spec 123 D3), so compare with
        // what is resident, not only with the requested hidden set.
        const resident = (graphDiv as PlotlyGraphDiv & { data?: Array<{ opacity?: number }> }).data;
        const residentHidden = (index: number) =>
          resident?.[index]?.opacity === 0 && (baseVisibilityStylesRef.current[index]?.opacity ?? 1) !== 0;
        next.forEach((value, index) => {
          if (previous === null ? value !== true || residentHidden(index) : previous[index] !== value) {
            changed.push({ index, hidden: value === false });
          }
        });
        if (changed.length === 0 && !layoutChanged) return;

        const indices = changed.map(({ index }) => index);
        const opacityValues = changed.map(({ index, hidden }) => {
          const baseStyle = baseVisibilityStylesRef.current[index];
          return hidden ? 0 : baseStyle?.opacity ?? 1;
        });
        const legendValues = changed.map(({ hidden, index }) => {
          const baseStyle = baseVisibilityStylesRef.current[index];
          return hidden ? false : baseStyle?.showlegend ?? true;
        });
        const frameHold = hasScatterGlVisibilityChange(graphDiv, props.data, changed)
          ? holdVisibleScatterGlFrame(graphDiv)
          : null;
        let releaseFrameHold: (() => void) | null = null;
        if (frameHold) {
          frameHoldsRef.current.add(frameHold);
          const plotlyGraphDiv = graphDiv as PlotlyGraphDiv;
          let fallbackTimer: number | null = null;
          releaseFrameHold = () => {
            plotlyGraphDiv.removeListener?.("plotly_afterplot", releaseFrameHold!);
            if (fallbackTimer !== null) window.clearTimeout(fallbackTimer);
            frameHold.remove();
            frameHoldsRef.current.delete(frameHold);
          };
          if (plotlyGraphDiv.once) {
            // scattergl resolves restyle before the browser necessarily shows
            // the replacement canvas. Hold the previous frame until Plotly's
            // own completed-paint boundary instead of guessing one RAF.
            plotlyGraphDiv.once("plotly_afterplot", releaseFrameHold);
            fallbackTimer = window.setTimeout(releaseFrameHold, 1_000);
          }
        }
        let layoutApplied = !layoutChanged || !nextLayout;
        // react-plotly.js invokes onUpdate for both restyle and relayout.
        // Keep the whole operation internal until both promises complete;
        // treating our own axis fit as a new figure resets visibility and
        // queues the same restyle/relayout indefinitely for hidden samples.
        internalVisibilityUpdateDepthRef.current += 1;
        try {
          // Plotly's supported restyle keeps its canonical trace, legend, and
          // hover state in sync. A short-lived copy of the visible WebGL
          // frame masks the shared-canvas clear while scattergl recalculates.
          if (changed.length > 0) {
            await Plotly.restyle(
              graphDiv as never,
              { opacity: opacityValues, showlegend: legendValues } as unknown as Plotly.Data,
              indices,
            );
          }
          // A restyle can finish after a replacement figure has started. Never
          // relayout a graph that Plotly is updating or has already purged.
          const graphIsCurrent = () =>
            graphDivRef.current === graphDiv &&
            figureVersionRef.current === queuedFigureVersion &&
            !figureUpdatePendingRef.current &&
            Boolean((graphDiv as PlotlyGraphDiv)._fullLayout);
          // Plotly.react already receives the declarative axis ranges for the
          // initial/current figure. The supplemental relayout exists only to
          // refit axes after a trace visibility restyle; issuing it on the
          // mount path leaves Plotly's drag/zoom interaction in a broken state.
          if (layoutChanged && nextLayout && changed.length > 0 && graphIsCurrent()) {
            internalRelayoutRef.current = nextLayout as Record<string, unknown>;
            try {
              await Plotly.relayout(graphDiv as never, nextLayout as never);
            } finally {
              internalRelayoutRef.current = null;
            }
            layoutApplied = true;
          }
        } finally {
          internalVisibilityUpdateDepthRef.current -= 1;
          if (frameHold && !(graphDiv as PlotlyGraphDiv).once) {
            requestAnimationFrame(() => {
              releaseFrameHold?.();
            });
          }
        }
        if (graphDivRef.current !== graphDiv || figureVersionRef.current !== queuedFigureVersion) return;
        if (changed.length > 0) appliedVisibilityRef.current = [...next];
        if (layoutChanged && layoutApplied) {
          appliedVisibilityLayoutRef.current = nextLayout;
          appliedVisibilityLayoutKeyRef.current = nextLayoutKey;
        }
      })
      .catch(() => {
        // Plotly can reject an in-flight restyle/relayout when React replaces
        // or purges the graph. The next committed figure reapplies visibility.
      });
  }, [plotGeneration, traceVisibility, traceVisibilityLayoutUpdate, traceVisibilityLayoutKey]);

  const handlePlotInitialized = (figure: Readonly<Figure>, graphDiv: Readonly<HTMLElement>) => {
    graphDivRef.current = graphDiv as HTMLElement;
    figureUpdatePendingRef.current = false;
    figureVersionRef.current += 1;
    appliedVisibilityRef.current = null;
    appliedVisibilityLayoutRef.current = undefined;
    appliedVisibilityLayoutKeyRef.current = undefined;
    for (const frameHold of frameHoldsRef.current) frameHold.remove();
    frameHoldsRef.current.clear();
    setPlotGeneration((generation) => generation + 1);
    setNavigationGraph(graphDiv as HTMLElement);
    installPlotlyCssZoomHoverCompensation(graphDiv as HTMLElement);
    beginEntrance(graphDiv as HTMLElement);
    props.onInitialized?.(figure, graphDiv);
  };

  const handlePlotUpdated = (figure: Readonly<Figure>, graphDiv: Readonly<HTMLElement>) => {
    const expectedFigure = previousFigureRef.current;
    const completesReplacement = figureUpdatePendingRef.current &&
      figure.data === expectedFigure?.data && figure.layout === expectedFigure?.layout;
    if (internalVisibilityUpdateDepthRef.current > 0 && !completesReplacement) {
      return;
    }
    // Spec 133 C: each frame of a pan or wheel zoom is a relayout, which react-plotly.js
    // reports as an update. The card hears one update when the gesture ends, not one a frame.
    if (navigatingRef.current && !completesReplacement) return;
    graphDivRef.current = graphDiv as HTMLElement;
    figureUpdatePendingRef.current = false;
    figureVersionRef.current += 1;
    appliedVisibilityRef.current = null;
    if (completesReplacement) {
      // Spec 123 D3: Plotly autorange counts hidden (opacity 0) traces again
      // after a new figure, so the visible-sample fit is reapplied as on mount.
      // Review 1, F2: never after the user's own zoom or pan, which react-plotly
      // also reports as an update; refitting then would undo that zoom.
      appliedVisibilityLayoutRef.current = undefined;
      appliedVisibilityLayoutKeyRef.current = undefined;
    }
    for (const frameHold of frameHoldsRef.current) frameHold.remove();
    frameHoldsRef.current.clear();
    setPlotGeneration((generation) => generation + 1);
    setNavigationGraph(graphDiv as HTMLElement);
    installPlotlyCssZoomHoverCompensation(graphDiv as HTMLElement);
    props.onUpdate?.(figure, graphDiv);
  };

  const plotUpdatedRef = useRef(handlePlotUpdated);
  plotUpdatedRef.current = handlePlotUpdated;

  const handlePlotPurged = (figure: Readonly<Figure>, graphDiv: Readonly<HTMLElement>) => {
    endEntrance();
    figureVersionRef.current += 1;
    graphDivRef.current = null;
    setNavigationGraph(null);
    appliedVisibilityRef.current = null;
    appliedVisibilityLayoutRef.current = undefined;
    appliedVisibilityLayoutKeyRef.current = undefined;
    for (const frameHold of frameHoldsRef.current) frameHold.remove();
    frameHoldsRef.current.clear();
    disposePlotlyCssZoomHoverCompensation(graphDiv as HTMLElement);
    props.onPurge?.(figure, graphDiv);
  };

  return (
    <>
    {navigationGraph && measured.plan && legendStyle && <LiveLegend graph={navigationGraph}
      plan={measured.plan} style={legendStyle} move={onLegendMove} />}
    {shadeCss && <style>{shadeCss}</style>}
    <PlotlyComponent
      {...props}
      style={measured.plan && measured.layout.height !== props.layout.height
        ? { ...props.style, height: measured.layout.height } : props.style}
      className={shadeCss || entranceOnMount ? [props.className, shadeScope].filter(Boolean).join(" ") : props.className}
      layout={passiveLayout}
      config={referenceConfig}
      onRelayout={(event) => {
        // Spec 123 D3: the wrapper's own visibility refit is not a user zoom.
        if (isOwnRelayout(event as Record<string, unknown>, internalRelayoutRef.current)) return;
        // Spec 133 C: a pan or wheel zoom in progress reports once, when it ends.
        if (navigatingRef.current) return;
        props.onRelayout?.(event);
        const graphDiv = graphDivRef.current as PlotlyGraphDiv | null;
        if (!onReferenceLabelMove || !graphDiv || internalVisibilityUpdateDepthRef.current > 0 || figureUpdatePendingRef.current) return;
        const moves = referenceLabelMoves(event, passiveLayout, graphDiv._fullLayout);
        if (moves.length) onReferenceLabelMove(moves);
      }}
      onLegendClick={(event) => {
        props.onLegendClick?.(event);
        return blockPlotlyLegendVisibility();
      }}
      onLegendDoubleClick={(event) => {
        props.onLegendDoubleClick?.(event);
        return blockPlotlyLegendVisibility();
      }}
      onError={(error) => {
        // react-plotly.js swallows drawing errors, which turns a broken figure into a silent blank one.
        console.error("Plotly could not draw this figure.", error);
        endEntrance();
        props.onError?.(error);
      }}
      onInitialized={handlePlotInitialized}
      onUpdate={handlePlotUpdated}
      onPurge={handlePlotPurged}
    />
    </>
  );
}

export default Plot;
