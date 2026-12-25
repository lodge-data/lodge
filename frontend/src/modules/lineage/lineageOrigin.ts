import { type MultiSelectOption } from "@/components/ui/multi-select-popover";
import { sourceText, type I18nContextValue } from "@/lib/i18n";
import type { AssetKind } from "@/modules/workspace/api";
import { getAssetKindMeta } from "@/modules/workspace/assetKindMeta";
import type { LineageNode, LineageResponse } from "./api";
import { lineageNodeKey } from "./lineageFolding";

/** One option per asset kind in a lineage, with how many of its assets appear. */
export function lineageKindOptions(
  originKind: AssetKind,
  originId: string,
  upstream: LineageResponse,
  downstream: LineageResponse,
  translate: I18nContextValue["t"] = sourceText,
): MultiSelectOption[] {
  const seen = new Set<string>();
  const counts = new Map<AssetKind, number>();
  for (const node of [
    getOriginNode(originKind, originId, upstream, downstream),
    ...upstream.nodes,
    ...downstream.nodes,
  ]) {
    const key = lineageNodeKey(node.kind, node.id);
    if (seen.has(key)) continue;
    seen.add(key);
    counts.set(node.kind, (counts.get(node.kind) ?? 0) + 1);
  }
  return [...counts.entries()]
    .map(([kind, count]) => ({
      value: kind,
      label: translate(getAssetKindMeta(kind).displayName),
      count,
    }))
    .sort((a, b) => a.label.localeCompare(b.label));
}

/** The asset a lineage is drawn around, named when either read names it. */
export function getOriginNode(
  originKind: AssetKind,
  originId: string,
  upstream: LineageResponse,
  downstream: LineageResponse,
): LineageNode {
  const candidate = isOriginNode(upstream.origin, originKind, originId)
    ? upstream.origin
    : isOriginNode(downstream.origin, originKind, originId)
      ? downstream.origin
      : undefined;
  return (
    candidate ?? {
      kind: originKind,
      id: originId,
      depth: 0,
      project_id: null,
      accessible: true,
      name: null,
      avatar_url: null,
    }
  );
}

function isOriginNode(
  node: LineageNode | undefined,
  kind: AssetKind,
  id: string,
): node is LineageNode {
  return node?.kind === kind && node.id === id;
}
