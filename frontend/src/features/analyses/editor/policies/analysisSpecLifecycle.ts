/**
 * The three ways the analysis editor changes or stores its spec, as pure functions (spec 120).
 *
 * Each has to keep every sample's palette slot. They live outside the editor component so that a test
 * can prove it: a forgotten slot shows up only later, as plots that change colour after a reload.
 */
import type { AnalysisSpec } from "../../../../api";
import { carryColorSlots, effectiveColorSlots, withColorSlots } from "../plotting/colorSlots.ts";
import { pruneSampleFolders } from "./sampleFolders.ts";

function clone<T>(value: T): T {
  if (typeof structuredClone === "function") return structuredClone(value);
  return JSON.parse(JSON.stringify(value)) as T;
}

/** An editor edit. The current spec is never modified, and removed samples free only their own slot. */
export function editedSpec(current: AnalysisSpec, edit: (next: AnalysisSpec) => void): AnalysisSpec {
  const next = clone(current);
  edit(next);
  carryColorSlots(current, next);
  return next;
}

/** What is sent to the server. The first save of an older analysis fixes its samples' colours. */
export function persistableSpec(spec: AnalysisSpec): AnalysisSpec {
  return withColorSlots(spec);
}

/** Replicate groups the spec still selects although they no longer exist. */
function deadGroupIds(spec: AnalysisSpec, liveGroupIds: ReadonlySet<number>): Set<number> {
  return new Set(
    (spec.selection.entries ?? [])
      .filter((entry) => entry.kind === "replicate_group" && !liveGroupIds.has(entry.ref_id))
      .map((entry) => entry.ref_id),
  );
}

/**
 * Drop groups that were deleted elsewhere while this editor stayed mounted.
 *
 * When the server has already dropped them, its selection, saved plots and slots are adopted together
 * and nothing needs saving, so this editor shows exactly what a reload would. Otherwise the groups are
 * removed here, the remaining samples keep their slots, and the result has to be saved.
 */
function withoutDeadGroups(
  current: AnalysisSpec,
  dead: ReadonlySet<number>,
  serverSpec: AnalysisSpec | null,
): { spec: AnalysisSpec; serverAlreadyClean: boolean } {
  const serverAlreadyClean = serverSpec !== null && !(serverSpec.selection.entries ?? []).some(
    (entry) => entry.kind === "replicate_group" && dead.has(entry.ref_id),
  );
  const next = clone(current);
  if (serverAlreadyClean) {
    next.selection = clone(serverSpec.selection);
    next.saved_plots = clone(serverSpec.saved_plots ?? []);
    next.color_slots = effectiveColorSlots(serverSpec);
    // Spec 133 E: the server stripped the groups from the sample folders too.
    if (serverSpec.sample_folders) next.sample_folders = clone(serverSpec.sample_folders);
    else delete next.sample_folders;
    return { spec: next, serverAlreadyClean };
  }
  const keepsExclusion = (exclusion: AnalysisSpec["selection"]["exclusions"][number]) =>
    !(exclusion.entry_kind === "replicate_group" && exclusion.entry_ref_id != null && dead.has(exclusion.entry_ref_id));
  next.selection.entries = (next.selection.entries ?? []).filter(
    (entry) => !(entry.kind === "replicate_group" && dead.has(entry.ref_id)),
  );
  next.selection.exclusions = (next.selection.exclusions ?? []).filter(keepsExclusion);
  next.selection.hidden_replicate_group_ids = (next.selection.hidden_replicate_group_ids ?? []).filter(
    (groupId) => !dead.has(groupId),
  );
  next.saved_plots = (next.saved_plots ?? []).map((plot) => ({
    ...plot,
    selection: {
      ...plot.selection,
      exclusions: (plot.selection?.exclusions ?? []).filter(keepsExclusion),
      hidden_replicate_group_ids: (plot.selection?.hidden_replicate_group_ids ?? []).filter((groupId) => !dead.has(groupId)),
    },
  }));
  carryColorSlots(current, next);
  const pruned = pruneSampleFolders(next.sample_folders, [...dead].map((groupId) => `g${groupId}`));
  if (pruned) next.sample_folders = pruned;
  return { spec: next, serverAlreadyClean };
}

/**
 * What an editor does when replicate groups it selects no longer exist, or null when none are missing.
 *
 * `apply` works on the newest spec, because edits can be queued ahead of it. `dirty` says whether the
 * result still has to be saved.
 */
export function deadGroupCleanup(
  spec: AnalysisSpec,
  liveGroupIds: ReadonlySet<number>,
  serverSpec: AnalysisSpec | null,
): { apply: (current: AnalysisSpec) => AnalysisSpec; dirty: boolean } | null {
  const dead = deadGroupIds(spec, liveGroupIds);
  if (dead.size === 0) return null;
  return {
    apply: (current) => withoutDeadGroups(current, dead, serverSpec).spec,
    dirty: !withoutDeadGroups(spec, dead, serverSpec).serverAlreadyClean,
  };
}
