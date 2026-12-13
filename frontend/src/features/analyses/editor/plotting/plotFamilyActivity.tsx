import type { Badge } from "../../../../api";
import { createContext, useContext, useEffect, useLayoutEffect } from "react";
import { estimatedPreloadedViewMemoryBytes } from "../policies/analysisFamilyRetention";

export type PlotFamilyActivity = {
  enabled: boolean;
  onBadges?: (badges?: Badge[]) => void;
  publishable?: boolean;
  sourceRevision?: string;
  cacheOnly: boolean;
  onSettled?: (estimatedBytes?: number) => void;
};

export const PlotFamilyActivityContext = createContext<PlotFamilyActivity>({
  enabled: true,
  cacheOnly: false,
});

export function usePlotFamilyActivity() {
  return useContext(PlotFamilyActivityContext);
}

/** A speculative view releases its single preparation slot on success or miss. */
export function usePlotFamilyQuerySettled(query: {
  isSuccess: boolean;
  isError: boolean;
  isFetching: boolean;
  data?: unknown;
}) {
  const activity = usePlotFamilyActivity();
  const report = activity.enabled && !activity.cacheOnly ? activity.onBadges : undefined;
  const badges = (query.data as { badges?: Badge[] } | undefined)?.badges;
  useLayoutEffect(() => {
    if (!report) return;
    report(badges);
    return () => report(undefined);
  }, [report, badges]);
  useEffect(() => {
    if (activity.cacheOnly && !query.isFetching && (query.isSuccess || query.isError)) {
      activity.onSettled?.(estimatedPreloadedViewMemoryBytes(query.isSuccess ? query.data : undefined));
    }
  }, [activity, query.data, query.isError, query.isFetching, query.isSuccess]);
}
