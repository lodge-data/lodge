import type { AssetDescriptor, WorkspaceFacet } from "./api";
import { getAssetKindMeta } from "./assetKindMeta";
import type { GroupBy } from "./savedViews";
import type { AssetGroup } from "./VirtualAssetList";
import { defineSourceText, sourceText } from "@/lib/i18n";

/** Turn the page's flat asset list into ordered groups for the chosen
 * group-by dimension. ``"none"`` returns ``null`` so the gallery
 * renders the legacy flat list. The function is pure — the same
 * inputs always produce the same partition. */
/** Resolves an owner's user id to a name. Supplied by the caller because
 *  grouping has no access to project membership. */
export type OwnerNameLookup = (ownerId: string) => string | null;

export function groupAssets(
  assets: AssetDescriptor[],
  groupBy: GroupBy,
  facets: WorkspaceFacet[],
  ownerName?: OwnerNameLookup,
): AssetGroup[] | null {
  if (groupBy === "none" || assets.length === 0) return null;
  if (groupBy === "kind") return groupByKind(assets, facets);
  if (groupBy === "ingest_date") return groupByIngestDate(assets);
  if (groupBy === "owner") return groupByOwner(assets, ownerName);
  if (groupBy === "tag") return groupByTag(assets);
  if (groupBy === "source") return groupBySource(assets);
  return null;
}

function groupByKind(
  assets: AssetDescriptor[],
  facets: WorkspaceFacet[],
): AssetGroup[] {
  // Preserve the registry's display order via the server-sorted
  // facets array. Use ``display_plural`` from the facet for the
  // section label so labels stay in lockstep with the registry; fall
  // back to ``getAssetKindMeta(...).displayName`` for kinds that
  // somehow show up in the asset list without a facet entry.
  const order = new Map<string, number>();
  const labels = new Map<string, string>();
  facets.forEach((facet, index) => {
    order.set(facet.kind, index);
    labels.set(facet.kind, facet.display_plural);
  });
  const buckets = new Map<string, AssetDescriptor[]>();
  for (const asset of assets) {
    const list = buckets.get(asset.kind) ?? [];
    list.push(asset);
    buckets.set(asset.kind, list);
  }
  return Array.from(buckets.entries())
    .sort((a, b) => {
      const ai = order.get(a[0]) ?? Number.MAX_SAFE_INTEGER;
      const bi = order.get(b[0]) ?? Number.MAX_SAFE_INTEGER;
      if (ai !== bi) return ai - bi;
      return a[0].localeCompare(b[0]);
    })
    .map(([kind, items]) => ({
      id: `kind:${kind}`,
      label:
        labels.get(kind) ??
        getAssetKindMeta(kind as AssetDescriptor["kind"]).displayName,
      assets: items,
    }));
}

function groupBySource(assets: AssetDescriptor[]): AssetGroup[] {
  const buckets = new Map<string, AssetDescriptor[]>();
  for (const asset of assets) {
    const key = asset.source_ref ?? "__none__";
    const list = buckets.get(key) ?? [];
    list.push(asset);
    buckets.set(key, list);
  }
  return Array.from(buckets.entries())
    .sort((a, b) => {
      // "__none__" sinks to the bottom, otherwise lexicographic on
      // the source_ref UUID (the actual label is a short prefix —
      // not pretty, but stable).
      if (a[0] === "__none__") return 1;
      if (b[0] === "__none__") return -1;
      return a[0].localeCompare(b[0]);
    })
    .map(([key, items]) => ({
      id: `source:${key}`,
      label:
        key === "__none__"
          ? defineSourceText("No source")
          : defineSourceText("Source {value0}", { value0: key.slice(0, 8) }),
      assets: items,
    }));
}

const DAY_MS = 24 * 60 * 60 * 1000;

function groupByIngestDate(assets: AssetDescriptor[]): AssetGroup[] {
  const now = Date.now();
  const buckets = new Map<string, AssetDescriptor[]>();
  const order: string[] = [];
  const ensure = (key: string) => {
    if (!buckets.has(key)) {
      buckets.set(key, []);
      order.push(key);
    }
    return buckets.get(key)!;
  };
  // Pre-seed in render order so empty buckets stay invisible while
  // populated ones appear in the canonical Today → Earlier sequence.
  ensure("today");
  ensure("week");
  ensure("month");
  ensure("earlier");
  for (const asset of assets) {
    const created = Date.parse(asset.created_at);
    if (Number.isNaN(created)) {
      ensure("earlier").push(asset);
      continue;
    }
    const ageDays = (now - created) / DAY_MS;
    if (ageDays < 1) ensure("today").push(asset);
    else if (ageDays < 7) ensure("week").push(asset);
    else if (ageDays < 30) ensure("month").push(asset);
    else ensure("earlier").push(asset);
  }
  const labels: Record<string, string> = {
    today: defineSourceText("Today"),
    week: defineSourceText("This week"),
    month: defineSourceText("This month"),
    earlier: defineSourceText("Earlier"),
  };
  return order
    .filter((key) => (buckets.get(key)?.length ?? 0) > 0)
    .map((key) => ({
      id: `ingest:${key}`,
      label: labels[key] ?? key,
      assets: buckets.get(key)!,
    }));
}

function groupByOwner(
  assets: AssetDescriptor[],
  ownerName?: OwnerNameLookup,
): AssetGroup[] {
  const buckets = new Map<string, AssetDescriptor[]>();
  for (const asset of assets) {
    const key = asset.owner_id ?? "__unowned__";
    const list = buckets.get(key) ?? [];
    list.push(asset);
    buckets.set(key, list);
  }
  return Array.from(buckets.entries())
    .sort((a, b) => {
      if (a[0] === "__unowned__") return 1;
      if (b[0] === "__unowned__") return -1;
      return a[0].localeCompare(b[0]);
    })
    .map(([key, items]) => ({
      id: `owner:${key}`,
      // A section header names a person. Falling back to a sliced uuid is a
      // last resort for an owner who is no longer a project member.
      label:
        key === "__unowned__"
          ? defineSourceText("No owner")
          : (ownerName?.(key) ??
            defineSourceText("Owner {value0}", { value0: key.slice(0, 8) })),
      assets: items,
    }));
}

function groupByTag(assets: AssetDescriptor[]): AssetGroup[] {
  // An asset can carry multiple tags so it can legitimately appear
  // in more than one group when group-by tag is active — that's the
  // intended pivot (Foundry / Drive tag-pivot UX). Untagged assets
  // sink into the "Untagged" group.
  const buckets = new Map<string, AssetDescriptor[]>();
  let untagged: AssetDescriptor[] | undefined;
  for (const asset of assets) {
    if (asset.tags.length === 0) {
      if (!untagged) untagged = [];
      untagged.push(asset);
      continue;
    }
    for (const tag of asset.tags) {
      const list = buckets.get(tag.label) ?? [];
      list.push(asset);
      buckets.set(tag.label, list);
    }
  }
  const tagged = Array.from(buckets.entries())
    .sort((a, b) => a[0].localeCompare(b[0]))
    .map(([label, items]) => ({
      id: `tag:${label}`,
      label,
      assets: items,
    }));
  if (untagged && untagged.length > 0) {
    tagged.push({
      id: "tag:__none__",
      label: sourceText(defineSourceText("Untagged")),
      assets: untagged,
    });
  }
  return tagged;
}
