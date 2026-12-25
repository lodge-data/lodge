import type { AssetKind } from "../workspace/api";
import { getAssetKindMeta } from "../workspace/assetKindMeta";
import type { AssetLocatorPayload } from "../workspace/assetLocators";
import type { TraceNode } from "./api";

export function traceEndpointHref({
  kind,
  id,
  node,
  locator,
}: {
  kind: AssetKind;
  id: string;
  node: TraceNode | undefined;
  locator: AssetLocatorPayload;
}): string | null {
  if (!node?.accessible || node.state !== "available" || !node.project_id) {
    return null;
  }
  const meta = getAssetKindMeta(kind);
  const pathBuilder = meta.locationPath ?? meta.detailPath;
  return pathBuilder(node.project_id, id, locator);
}
