import { useMemo } from "react";
import { useLocation } from "react-router-dom";
import type { AssetKind } from "@/modules/workspace/api";
import { parseLocatorFromUrl } from "@/modules/workspace/assetKindLocator";

/**
 * Read a locator deep-link off the current URL (lineage redesign).
 *
 * Destination pages (DocumentInfoPage, NotebookHubPage, ...) call this
 * with their own asset kind to parse any locator extension that a
 * citation click-through baked into the URL. Returns a raw locator
 * dict (same shape ``Citation.locator`` and ``Citation.target_locator``
 * use on the wire) or ``null`` when the URL has no locator info.
 *
 * The hook itself is kind-agnostic — the actual URL grammar lives
 * per-kind in :mod:`assetKindLocator`. That way a new deep-link kind
 * Query-param locators drop in by extending
 * the locator handlers map, with no changes here.
 *
 * Why ``useLocation`` instead of ``useSearchParams`` / ``useHashParams``:
 * react-router doesn't expose a hash-params helper, and we need both
 * ``search`` + ``hash`` because some kinds use query params
 * Some assets use multi-key query locators and others use hash
 * (document — in-page anchor, doesn't roundtrip to the server).
 * Re-render frequency: ``useLocation`` updates on every route /
 * search / hash change, which is what we want — the destination page
 * re-runs its effect when the user clicks a new citation that
 * shifts only the hash.
 */
export function useLocatorTarget(
  kind: AssetKind,
): Record<string, unknown> | null {
  const { search, hash } = useLocation();
  return useMemo(
    () => parseLocatorFromUrl(kind, search, hash),
    [kind, search, hash],
  );
}
