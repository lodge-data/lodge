/**
 * Map from the backend manifest's ``badge_color`` string to a Tailwind
 * class string. Workspace modules declare colors like ``"amber"`` /
 * ``"blue"``; non-workspace asset kinds fall through to the default
 * slate palette since the backend doesn't currently ship a per-asset
 * badge color (asset modules use only the workspace subclass field).
 *
 * Frontend overrides for non-workspace asset kinds live below — these
 * are visual concerns the manifest deliberately doesn't carry.
 */

const BADGE_BY_COLOR: Record<string, string> = {
  slate: "bg-slate-500/10 text-slate-400 border-slate-500/20",
  purple: "bg-purple-500/10 text-purple-400 border-purple-500/20",
  sky: "bg-sky-500/10 text-sky-400 border-sky-500/20",
  emerald: "bg-emerald-500/10 text-emerald-400 border-emerald-500/20",
  cyan: "bg-cyan-500/10 text-cyan-400 border-cyan-500/20",
  indigo: "bg-indigo-500/10 text-indigo-400 border-indigo-500/20",
  blue: "bg-blue-500/10 text-blue-400 border-blue-500/20",
  amber: "bg-amber-500/10 text-amber-400 border-amber-500/20",
  teal: "bg-teal-500/10 text-teal-400 border-teal-500/20",
  rose: "bg-rose-500/10 text-rose-400 border-rose-500/20",
  yellow: "bg-yellow-500/10 text-yellow-400 border-yellow-500/20",
};

const ASSET_KIND_OVERRIDES: Record<string, string> = {
  entity: "purple",
  datatable: "sky",
  document: "emerald",
  network_mapping: "indigo",
};

export function resolveBadgeClass(
  assetKind: string,
  badgeColor?: string,
): string {
  const color = badgeColor ?? ASSET_KIND_OVERRIDES[assetKind] ?? "slate";
  return BADGE_BY_COLOR[color] ?? BADGE_BY_COLOR.slate;
}
