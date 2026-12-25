import { getAssetKindMeta } from "@/modules/workspace/assetKindMeta";
import { assetOpenPath } from "@/modules/workspace/useOpenAsset";
import { personaChecksPath } from "@/modules/viewAs/unapprovedChanges";

/** Minimal shape used by :func:`clickthroughFor`. Both
 * :type:`NotificationItem` (inbox row) and :type:`ActivityEntry`
 * (project / asset activity feed row) satisfy it, so a single
 * function powers clickthrough across both surfaces. Adding a new
 * caller just needs to expose these five fields. */
export interface RoutableEvent {
  verb: string;
  payload: Record<string, unknown>;
  asset_kind: string | null;
  asset_id: string | null;
  project_id: string | null;
}

/** Resolve the row-click target for a notification or activity-feed
 * entry.
 *
 * Returns ``null`` when the row has no meaningful destination —
 * inbox rows still mark-read on click; activity rows are passive in
 * that case (no navigation, no other side effect).
 *
 * Resolution order:
 *
 * 1. ``saved_search.alert`` — back to ``/search`` with the saved
 *    search applied. Owner-only verb, so the recipient
 *    is the saved-search owner and the id is in the payload.
 * 2. Any verb with ``asset_kind`` + ``asset_id`` + ``project_id`` —
 *    navigate to the asset's detail page via the registry's
 *    ``detailPath`` template. Covers the bulk of asset-scoped
 *    events (``asset.tag.added``, ``asset.archive``,
 *    ``asset.share.granted``, ``note.upsert``, etc.) without a
 *    per-verb branch.
 * 3. Otherwise — null. Project-only events (e.g. ``project.member.*``)
 *    don't have a single destination.
 *
 * Centralizing routing in one pure function keeps a future verb
 * addition a one-place edit instead of scattering ``if (verb === ...)``
 * branches across the inbox + activity feed components.
 */
export function clickthroughFor(e: RoutableEvent): string | null {
  if (e.verb === "ontology.operation.approval_requested") {
    // Route to the project approvals surface rather than the target
    // entity's detail page (the asset fallback below would do the
    // latter) — the recipient's job is to decide on the run.
    if (e.project_id) {
      return `/projects/${e.project_id}/approvals`;
    }
    return null;
  }
  if (e.verb === "agent.input_requested" || e.verb === "agent.input_answered") {
    // The decision card lives on the setup page; ``request`` scrolls to it.
    if (!e.project_id) return null;
    const setup = `/projects/${e.project_id}/setup`;
    const id = e.payload.request_id;
    return typeof id === "string" && id.length > 0
      ? `${setup}?request=${encodeURIComponent(id)}`
      : setup;
  }
  if (e.verb === "managed_pipeline.writeback.review_requested") {
    // Writeback approvals live inside the run's automation workspace
    // (``/projects/{p}/automations/{definitionId}``), but the event
    // payload carries only effect/run ids — no definition id — so the
    // closest stable destination is the project's asset gallery, where
    // the owning automation is discoverable. The asset-detail fallback
    // below would not help: ``managed_pipeline_writeback_effect`` has
    // no detail page.
    if (e.project_id) {
      return `/projects/${e.project_id}/workspace`;
    }
    return null;
  }
  if (
    e.verb === "connector.login.requested" ||
    e.verb === "connector.login.request_resolved"
  ) {
    // The request (and its answer) shows at the top of Connections.
    return e.project_id ? `/projects/${e.project_id}/connections` : null;
  }
  if (e.verb === "access.check_failed") {
    // The findings live on the persona checks tab of access control.
    if (!e.project_id) return null;
    return personaChecksPath(e.project_id);
  }
  if (e.verb === "saved_search.alert") {
    const id = e.payload.saved_search_id;
    if (typeof id === "string" && id.length > 0) {
      return `/search?saved_search=${encodeURIComponent(id)}`;
    }
    // saved_search.alert without an id falls through to null rather
    // than to the asset-detail fallback below: the alert's
    // ``asset_kind/asset_id`` reference the FIRST new hit, and
    // routing the user there silently when the id is
    // missing would lie about the click target. Better to mark-read
    // without navigating.
    //
    // Note: ``saved_search.alert`` events never reach the project /
    // asset activity feed — they're owner-only and filtered at the
    // ``list_activity`` layer. The branch
    // here covers the inbox path only.
    return null;
  }
  if (e.asset_kind && e.asset_id && e.project_id) {
    const meta = getAssetKindMeta(e.asset_kind);
    // Defensive: a future asset_kind on the backend that the
    // frontend hasn't been updated to render yet would land here.
    // Fall through to null rather than crash with an undefined
    // ``meta.detailPath``.
    if (meta) {
      return assetOpenPath(e.asset_kind, e.project_id, e.asset_id);
    }
  }
  return null;
}
