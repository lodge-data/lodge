import { handleResponse } from "@/api/response";
import type { ValueRef } from "../../../../sdks/typescript/src/value_refs";
import type { useI18n } from "@/lib/i18n";
import { getAssetKindMeta } from "@/modules/workspace/assetKindMeta";
import type { PublicAppTransport } from "./publicAppBridge";
import type { ReadBreakdown, ValueBreakdown } from "@/modules/lineage/valueSource/valueBreakdownApi";

/** One source of a value, as the publication's viewer may see it. */
export interface PublicValueSourceItem {
  kind: string;
  id: string | null;
  name: string | null;
  row: { number: number | null; cells: Record<string, unknown>; columns: string[] } | null;
  connector: string | null;
  file: string | null;
  page: number | null;
  quote: string | null;
}

export interface PublicLineageStep {
  kind: string;
  id: string;
  name: string | null;
  /** Steps from the value's record; 1 is a direct input. */
  depth: number;
}

/** What ``GET /public-apps/{token}/value-source`` answers. Anything the viewer
 *  may not see is left out by the server; ``withheld`` says something was. */
export interface PublicValueSource {
  name: string | null;
  sources: PublicValueSourceItem[];
  next_cursor: string | null;
  /** The upstream chain; a page read with a cursor carries none. */
  lineage: PublicLineageStep[];
  withheld: boolean;
}

/**
 * One page of a value's sources, read with the viewer's own app credential.
 * ``null`` when the record or property is not shared with this viewer (or is
 * gone); any other failure throws ``ApiRequestError``.
 */
export async function readPublicValueSource(
  transport: PublicAppTransport,
  ref: ValueRef,
  cursor: string | null,
  signal: AbortSignal,
): Promise<PublicValueSource | null> {
  const query = new URLSearchParams();
  if (ref.relationshipId) query.set("relationship_id", ref.relationshipId);
  else if (ref.entityId) query.set("entity_id", ref.entityId);
  if (ref.property) query.set("property_name", ref.property);
  if (cursor) query.set("cursor", cursor);
  const response = await transport.send(`/value-source?${query}`, { signal });
  if (response.status === 404) return null;
  return handleResponse<PublicValueSource>(response);
}

/**
 * A derived value's breakdown, read with the viewer's own app credential: the
 * same answer as the signed-in read, over only what the publication shares
 * with this viewer. Any failure throws ``ApiRequestError``.
 */
export function publicBreakdownReader(transport: PublicAppTransport): ReadBreakdown {
  return async (body, signal) => {
    const response = await transport.send(
      "/value-breakdown",
      { method: "POST", signal, headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) },
      true,
    );
    return handleResponse<ValueBreakdown>(response);
  };
}

type Translate = ReturnType<typeof useI18n>["t"];

/** A source's kind in the viewer's words: "Table", "Document". */
export function kindLabel(kind: string, i18nT: Translate): string {
  return i18nT(getAssetKindMeta(kind).displayName);
}
