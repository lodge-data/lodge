import { useEffect, useState } from "react";
import { type Citation, fetchAssetCitations } from "@/modules/lineage/api";
import { CITATION_CHANGED_EVENT } from "@/modules/lineage/citationEvents";
import type { AssetKind } from "@/modules/workspace/api";
import { defineSourceText } from "@/lib/i18n";


export interface UseAssetCitationsResult {
  citations: Citation[] | null;
  loading: boolean;
  error: string | null;
}

/**
 * Shared fetch state machine for ``GET /api/assets/{kind}/{id}/citations``
 * (lineage redesign).
 *
 * Extracted from ``CitationsList`` so multiple surfaces on the same
 * asset's info page can read citations without each one running its
 * own fetch — the per-property pills and the bottom
 * ``AssetCitationsSection`` both call this for the same asset.
 *
 * ``apiFetch`` coalesces in-flight GET requests across mount cycles
 * AND across simultaneous callers with the same URL, so two callers
 * of this hook for the same (kind, assetId) hit the network once.
 * No AbortSignal: aborting via a shared signal would tear down the
 * coalesced promise the other caller is awaiting; gating state
 * writes on a ``cancelled`` boolean (same posture as the original
 * inline state machine) is the safe shape.
 */
export function useAssetCitations(
  kind: AssetKind,
  assetId: string | null | undefined,
): UseAssetCitationsResult {
  const [citations, setCitations] = useState<Citation[] | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [loading, setLoading] = useState(false);
  const [reloadKey, setReloadKey] = useState(0);

  useEffect(() => {
    const onChanged = () => setReloadKey((n) => n + 1);
    window.addEventListener(CITATION_CHANGED_EVENT, onChanged);
    return () => window.removeEventListener(CITATION_CHANGED_EVENT, onChanged);
  }, []);

  useEffect(() => {
    // Skip the fetch when the page hasn't resolved its assetId yet
    // (route params arriving on a later render). Saves a spurious
    // ``/assets/<kind>//citations`` request on every mount during
    // route transitions.
    if (!assetId) return;
    let cancelled = false;
    // Defer the loading/error reset out of the effect body to
    // satisfy ``react-hooks/set-state-in-effect`` — same pattern
    // ``useAssetLineage`` uses.
    queueMicrotask(() => {
      if (cancelled) return;
      setLoading(true);
      setError(null);
    });
    fetchAssetCitations(kind, assetId)
      .then((res) => {
        if (cancelled) return;
        setCitations(res.citations);
      })
      .catch((e: unknown) => {
        if (cancelled) return;
        setError(e instanceof Error ? e.message : defineSourceText("Failed to load citations"));
      })
      .finally(() => {
        if (!cancelled) setLoading(false);
      });
    return () => {
      cancelled = true;
    };
  }, [kind, assetId, reloadKey]);

  return { citations, loading, error };
}

/** Group citations by their ``target_locator.paragraph_id`` field.
 *
 * Document citations pin to a paragraph via ``target_locator:
 * {"paragraph_id": <chunk_index>}`` — Lodge's document model chunks
 * paragraphs into ``ProjectDocumentChunk[]`` keyed by ``chunk_index``,
 * so the paragraph_id in the locator IS the chunk_index. Used by
 * the footnote-marker render on the document body card; citations
 * without a paragraph-pinned locator fall through to the bottom
 * catch-all citation list.
 *
 * Non-numeric ``paragraph_id`` values are skipped — the locator
 * convention is a non-negative integer matching ``chunk_index``.
 */
export function groupCitationsByParagraph(
  citations: Citation[],
): Map<number, Citation[]> {
  const result = new Map<number, Citation[]>();
  for (const c of citations) {
    const raw = locatorField(c.target_locator, "paragraph_id");
    if (typeof raw !== "number" || !Number.isFinite(raw)) continue;
    const existing = result.get(raw);
    if (existing) {
      existing.push(c);
    } else {
      result.set(raw, [c]);
    }
  }
  return result;
}

/** Assign 1-based footnote numbers keyed on the source asset's
 * identity, NOT on the citation's reading-order position
 * (lineage redesign).
 *
 * Returns a ``Map<edge_id, number>`` where two citations whose
 * upstream side resolves to the same ``(other_kind, other_id)``
 * tuple share the same number. Numbers are assigned in
 * first-encounter order through the input list — i.e. the caller
 * controls the encounter order (typically "reading order" through
 * a document or asset surface), and this helper just numbers
 * distinct sources in that order.
 *
 * Why source-identity instead of reading-order: academic-paper
 * ``[N]`` grammar identifies a bibliography entry, not a position.
 * Two in-text references to the same paper both read ``[1]``. The
 * marker thus carries useful information beyond what the hover
 * preview already shows — a reader can scan the rendered text and
 * see at a glance which paragraphs draw from the same upstream
 * source.
 *
 * Citations without resolvable identity (missing ``other_id``,
 * malformed payload) get the next number anyway so the marker
 * still renders something stable — the hover preview surfaces
 * "Inaccessible" in those cases (the backend redacts cross-project
 * refs). Number collisions would only matter if
 * two citations had the same ``edge_id`` AND mapped to different
 * sources, which the dedup constraint on ``asset_edges`` prevents.
 */
export function assignSourceNumbers(
  citations: Citation[],
): Map<string, number> {
  const numbers = new Map<string, number>();
  // ``Map<source-key, number>`` — the first-encountered footnote
  // number per distinct upstream source. Subsequent citations of
  // the same source re-use the existing number rather than minting
  // a new one.
  const seen = new Map<string, number>();
  let next = 1;
  for (const c of citations) {
    const key = `${c.other_kind}:${c.other_id}`;
    let n = seen.get(key);
    if (n === undefined) {
      n = next;
      next += 1;
      seen.set(key, n);
    }
    numbers.set(c.edge_id, n);
  }
  return numbers;
}

/** Group citations by their ``target_locator.property`` field.
 *
 * Each citation can pin to a specific entity attribute via
 * ``target_locator: {"property": "<key>"}`` — that's the contract
 * surfaced by the per-property source pills on entity info pages.
 * Citations without a property locator (whole-entity attestations,
 * or pinned to other locator dimensions) are returned under the
 * empty string key so callers can render them separately.
 *
 * Keys are normalized to lowercase so the grouping is robust to
 * "Salary" / "salary" inconsistencies between writers — the
 * property-bag rendering humanizes keys for display anyway, so
 * matching on lowercase preserves semantics without surfacing
 * casing as a load-bearing detail.
 */
export function groupCitationsByProperty(
  citations: Citation[],
): Map<string, Citation[]> {
  const result = new Map<string, Citation[]>();
  for (const c of citations) {
    const raw = locatorField(c.target_locator, "property");
    const property = typeof raw === "string" ? raw.toLowerCase() : "";
    const existing = result.get(property);
    if (existing) {
      existing.push(c);
    } else {
      result.set(property, [c]);
    }
  }
  return result;
}

function locatorField(
  locator: Citation["target_locator"],
  key: string,
): unknown {
  if (!locator || typeof locator !== "object") return undefined;
  return (locator as Record<string, unknown>)[key];
}
