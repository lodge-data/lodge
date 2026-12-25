import { useCallback, useMemo } from "react";
import { useLocation, useNavigate, useParams } from "react-router-dom";
import type { AssetKind } from "@/modules/workspace/api";
import { ASSET_KIND_META } from "@/modules/workspace/assetKindMeta";
import { showErrorToast, showSuccessToast } from "@/lib/toastBus";
import { patchCitation, postCitation } from "./api";
import { emitCitationChanged } from "./citationEvents";

/** Strict UUID format check — kept local so this module stays decoupled
 * from ``assetKindLocator``. Identical regex; centralizing would be a
 * tiny win but adds a cross-module import to a hook that already pulls
 * a fair amount. */
const UUID_RE =
  /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i;

/** URL grammar for pick mode.
 *
 * A citer page initiates pick mode by navigating the user to the
 * cited asset's detail URL with these three query params:
 *
 * - ``cite-pick=<citing-asset-id>`` — UUID of the asset the citation
 *   will live on (becomes ``citing_asset.id`` in the POST body).
 * - ``cite-pick-kind=<asset-kind>`` — the citing asset's kind.
 * - ``cite-pick-edge-type=<edge-type>`` — the citation edge type
 *   (``cites``, ``quotes_from``, etc.); validated server-side by
 *   ``record_citations``.
 *
 * The destination page calls ``usePickMode(citedKind, citedId)``;
 * the hook returns a context object describing the pending pick if
 * all three params are present and well-formed, or ``null`` if the
 * page is in normal browse mode. Per-kind detail pages adapt their
 * UI based on this — rendering "click a paragraph to cite" guidance
 * and routing element clicks through ``completePick``.
 */
const PARAM_CITING_ID = "cite-pick";
const PARAM_CITING_KIND = "cite-pick-kind";
const PARAM_EDGE_TYPE = "cite-pick-edge-type";
// Optional overrides: when present, the citation is recorded
// against ``cite-target`` (kind + id) instead of "the destination
// page's own asset". Used by the datatable pick redirector --
// datatables have no editable surface, so pick mode opens a
// spreadsheet workspace bound to the table, and these params tell
// the spreadsheet "you are picking rows on behalf of THIS
// datatable, not yourself".
const PARAM_TARGET_ID = "cite-target";
const PARAM_TARGET_KIND = "cite-target-kind";
const PARAM_EDIT_EDGE_ID = "cite-edit";

export interface PickModeContext {
  /** The asset that will receive the new citation. */
  citingAsset: { kind: AssetKind; id: string };
  /** The asset the user is currently picking inside. */
  citedAsset: { kind: AssetKind; id: string };
  /** Citation edge type (``cites`` / ``quotes_from`` / etc.). */
  edgeType: string;
  /** Resolve the pick by POSTing the citation with the given
   * locator, then navigating back to the citing asset's detail
   * page with a success toast. Pass ``null`` to record a citation
   * without a locator (rare — the whole point of pick mode is to
   * pick a location — but supported for edge cases). */
  completePick: (citedLocator: Record<string, unknown> | null) => Promise<void>;
  /** Cancel pick mode and route back to the citing asset's detail
   * page without recording anything. */
  cancel: () => void;
}

function isCitableKindString(value: string): value is AssetKind {
  return value in ASSET_KIND_META;
}

/** Reads pick-mode URL params and produces an action context for
 * the destination page. Returns ``null`` when the URL has no pick
 * params (browse mode) or when any param fails validation —
 * malformed values get logged-and-ignored rather than crashing the
 * destination render.
 *
 * The hook is destination-side: per-kind pages (DocumentInfoPage,
 * NotebookHubPage, etc.) call it once at render time. It does not
 * itself render any UI — the page decides how to surface pick
 * mode (banner, highlight, etc.).
 */
export function usePickMode(
  citedKind: AssetKind,
  citedId: string | undefined,
): PickModeContext | null {
  const location = useLocation();
  const navigate = useNavigate();
  const { projectId } = useParams<{ projectId: string }>();

  const parsed = useMemo(() => {
    const params = new URLSearchParams(location.search);
    const citingIdRaw = params.get(PARAM_CITING_ID);
    const citingKindRaw = params.get(PARAM_CITING_KIND);
    const edgeTypeRaw = params.get(PARAM_EDGE_TYPE);
    if (!citingIdRaw || !citingKindRaw || !edgeTypeRaw) return null;
    if (!UUID_RE.test(citingIdRaw)) return null;
    if (!isCitableKindString(citingKindRaw)) return null;
    // edge-type validated server-side; keep a lightweight client
    // check that rejects characters outside ``[a-z_]`` so a hostile
    // URL can't smuggle long opaque strings to the POST body.
    if (!/^[a-z_]{1,64}$/.test(edgeTypeRaw)) return null;
    // Optional ``cite-target`` override (datatable-through-spreadsheet
    // redirect, future cross-asset pick chains). Both id and kind
    // must be present and valid -- a half-set override is treated as
    // absent so a malformed URL falls back to the hook's args
    // instead of crashing.
    const targetIdRaw = params.get(PARAM_TARGET_ID);
    const targetKindRaw = params.get(PARAM_TARGET_KIND);
    const editEdgeIdRaw = params.get(PARAM_EDIT_EDGE_ID);
    const targetOverride =
      targetIdRaw &&
      targetKindRaw &&
      UUID_RE.test(targetIdRaw) &&
      isCitableKindString(targetKindRaw)
        ? { kind: targetKindRaw, id: targetIdRaw }
        : null;
    return {
      citingAsset: { kind: citingKindRaw, id: citingIdRaw },
      edgeType: edgeTypeRaw,
      targetOverride,
      editEdgeId:
        editEdgeIdRaw && UUID_RE.test(editEdgeIdRaw) ? editEdgeIdRaw : null,
    };
  }, [location.search]);

  // Effective cited asset: URL override wins, else the hook args.
  // Computed inside ``completePick`` so the override doesn't have to
  // flow through additional refs.
  const completePick = useCallback(
    async (citedLocator: Record<string, unknown> | null) => {
      if (!parsed) return;
      const effectiveCited = parsed.targetOverride
        ? parsed.targetOverride
        : citedId
          ? { kind: citedKind, id: citedId }
          : null;
      if (!effectiveCited) return;
      try {
        if (parsed.editEdgeId) {
          await patchCitation(parsed.editEdgeId, {
            cited_locator: citedLocator ?? null,
          });
          emitCitationChanged(parsed.editEdgeId);
          showSuccessToast("Citation updated");
        } else {
          await postCitation({
            citing_asset: parsed.citingAsset,
            cited_asset: effectiveCited,
            edge_type: parsed.edgeType,
            cited_locator: citedLocator ?? undefined,
          });
          showSuccessToast("Citation recorded");
        }
      } catch (err) {
        showErrorToast(
          err instanceof Error ? err.message : "Failed to record citation",
        );
        return;
      }
      if (projectId) {
        const meta = ASSET_KIND_META[parsed.citingAsset.kind];
        navigate(meta.detailPath(projectId, parsed.citingAsset.id));
      }
    },
    [parsed, citedKind, citedId, projectId, navigate],
  );

  const cancel = useCallback(() => {
    if (!parsed) return;
    if (projectId) {
      const meta = ASSET_KIND_META[parsed.citingAsset.kind];
      navigate(meta.detailPath(projectId, parsed.citingAsset.id));
    }
  }, [parsed, projectId, navigate]);

  if (!parsed) return null;
  const effectiveCited = parsed.targetOverride
    ? parsed.targetOverride
    : citedId
      ? { kind: citedKind, id: citedId }
      : null;
  if (!effectiveCited) return null;
  return {
    citingAsset: parsed.citingAsset,
    citedAsset: effectiveCited,
    edgeType: parsed.edgeType,
    completePick,
    cancel,
  };
}

/** Build the pick-mode URL extension for a destination page. Used
 * by the citer page's "Add location" affordance — append this to
 * the destination's ``detailPath`` to navigate the user into pick
 * mode.
 *
 * ``targetOverride`` overrides which asset the recorded citation
 * points at. Without it, the destination page cites "itself" (its
 * own kind + id). The datatable redirector sets this so a
 * spreadsheet bound to a datatable can pick on the datatable's
 * behalf without rewriting the citer's intent. */
export function buildPickModeSearch(opts: {
  citingAsset: { kind: AssetKind; id: string };
  edgeType: string;
  targetOverride?: { kind: AssetKind; id: string };
  editEdgeId?: string;
}): string {
  const params = new URLSearchParams();
  params.set(PARAM_CITING_ID, opts.citingAsset.id);
  params.set(PARAM_CITING_KIND, opts.citingAsset.kind);
  params.set(PARAM_EDGE_TYPE, opts.edgeType);
  if (opts.targetOverride) {
    params.set(PARAM_TARGET_ID, opts.targetOverride.id);
    params.set(PARAM_TARGET_KIND, opts.targetOverride.kind);
  }
  if (opts.editEdgeId) params.set(PARAM_EDIT_EDGE_ID, opts.editEdgeId);
  return `?${params.toString()}`;
}
