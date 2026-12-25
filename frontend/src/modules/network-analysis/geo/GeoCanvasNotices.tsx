import type { LocalizedText } from "@/lib/i18n";
/**
 * What the geographic pane says when it is not drawing a map, and what it says
 * about the link under the pointer.
 *
 * "Nothing is here" is four different answers on this pane -- the artifact is
 * in the wrong space, no artifact arrived, no type is bound to a coordinate,
 * nothing resolved to one, nothing is in view -- and giving the wrong one sends
 * an operator to fix something that is not broken. They are gathered here so
 * the canvas module is about layers and the camera, and so the four stay
 * readable side by side where their differences are the point.
 */

import { useState } from "react";

import { Button } from "@/components/ui/button";
import { formatNumber } from "@/lib/format";
import { explainExecutionError } from "@/modules/admin/assetsRuntime/formatters";

import { CenteredSpinner } from "../CenteredSpinner";
import type { GraphArtifactRequestMeta } from "../graph-types";
import type { BasemapUnavailableReason } from "./geoBasemap";
import type { GeoPlacementSummary } from "./geoPlacementSummary";
import { defineText, useI18n } from "@/lib/i18n";

export interface GeoEmptyNoticesProps {
  /** The artifact is packed in the relational space. */
  wrongSpace: boolean;
  /** No artifact has arrived, and none is on its way. */
  missing: boolean;
  /** The server accepted the request and is building this viewport. With
   *  ``missing`` this is "not yet", not "nothing". */
  preparing?: boolean;
  /** The queued build behind ``preparing``, when the server named it. */
  artifactRequest?: GraphArtifactRequestMeta | null;
  /** Requeue a failed build. Without it the failed state offers no way out. */
  onRetryBuild?: (requestId: string) => Promise<void>;
  summary: GeoPlacementSummary | null;
  /** A type filter is narrowing the window. */
  hasTypeFilter?: boolean;
  /** The window is focused on one or more centre entities. */
  hasFocus?: boolean;
  /** Drop the centre entities, so an impossible selection has a way out. */
  onClearFocus?: () => void;
  hasTemporalPositions?: boolean;
  onDiagnose?: () => void;
}

/**
 * The location-history read failed, in the server's words.
 *
 * A pane-level condition rather than a footnote on one empty state: an empty
 * map over a rejected request is a different answer from an empty map over an
 * empty history, and a map that still draws its static placements must say so
 * too. Silent when the last read answered.
 */
export function GeoTemporalReadErrorNotice({
  message,
}: {
  message: string | null;
}) {
  const { t: i18nT } = useI18n();
  if (!message) return null;
  return (
    <div
      className="pointer-events-auto rounded-md border border-destructive/40 bg-background/85 px-2 py-1 text-caption text-destructive shadow-sm backdrop-blur"
      data-testid="geo-temporal-read-error"
    >
      {i18nT("Location history could not be read: {value0}", {
        value0: message,
      })}
    </div>
  );
}

function DiagnoseButton({ onClick }: { onClick?: () => void }) {
  const { t: i18nT } = useI18n();
  if (!onClick) return null;
  return (
    <Button type="button" size="sm" className="mt-2" onClick={onClick}>
      {i18nT("Diagnose and fix")}
    </Button>
  );
}

/**
 * Requeue a failed build. Terminal rows are never rebuilt by a re-read, so
 * this is the only way out of the failed state short of an admin retry.
 * Absent when the caller may not write or the server named no request.
 */
function RetryBuildButton({
  requestId,
  onRetry,
}: {
  requestId: string | undefined;
  onRetry?: (requestId: string) => Promise<void>;
}) {
  const { t: i18nT } = useI18n();
  const [retrying, setRetrying] = useState(false);
  if (!onRetry || !requestId) return null;
  return (
    <Button
      type="button"
      size="sm"
      className="mt-2"
      disabled={retrying}
      onClick={() => {
        setRetrying(true);
        void onRetry(requestId).finally(() => setRetrying(false));
      }}
    >
      {retrying ? i18nT("Retrying…") : i18nT("Retry build")}
    </Button>
  );
}

/**
 * What a viewport that is still being built says about itself.
 *
 * The server answers a 202 for a viewport it has not packed yet and queues the
 * build. Until it lands the pane has no artifact, which used to read as "no
 * geographic projection has been loaded" -- a claim about the project, when
 * the truth was a build in flight (or one that had failed, with the reason in
 * the response nobody displayed).
 */
function GeoPreparingNotice({
  artifactRequest,
  onDiagnose,
  onRetryBuild,
}: {
  artifactRequest: GraphArtifactRequestMeta | null;
  onDiagnose?: () => void;
  onRetryBuild?: (requestId: string) => Promise<void>;
}) {
  const { t: i18nT } = useI18n();
  const failed =
    artifactRequest?.status === "failed" ||
    artifactRequest?.status === "cancelled";
  const reason = explainExecutionError(artifactRequest?.last_error ?? null);
  let title = i18nT("Building this map view");
  let body = i18nT(
    "The map for this area is being prepared and will appear here as soon as it is ready.",
  );
  if (failed) {
    title = i18nT("This map view could not be built");
    body = reason
      ? i18nT("The last attempt failed: {value0}", { value0: reason })
      : i18nT("The last attempt failed.");
  }
  return (
    <div
      className="absolute inset-0 z-10 flex items-center justify-center px-6 text-center"
      data-testid="geo-preparing-notice"
    >
      <div className="max-w-md space-y-1.5">
        {failed ? null : (
          <div className="h-6">
            <CenteredSpinner />
          </div>
        )}
        <p className="text-sm font-medium text-foreground">{title}</p>
        <p className="text-xs text-muted-foreground">{body}</p>
        {failed ? (
          <div className="flex items-center justify-center gap-2">
            <RetryBuildButton
              requestId={artifactRequest?.id}
              onRetry={onRetryBuild}
            />
            <DiagnoseButton onClick={onDiagnose} />
          </div>
        ) : null}
      </div>
    </div>
  );
}

export function GeoEmptyNotices({
  wrongSpace,
  missing,
  preparing = false,
  artifactRequest = null,
  onRetryBuild,
  summary,
  hasTypeFilter = false,
  hasFocus = false,
  onClearFocus,
  hasTemporalPositions = false,
  onDiagnose,
}: GeoEmptyNoticesProps) {
  const { t: i18nT, rich: i18nRich } = useI18n();
  if (wrongSpace) {
    return (
      <div className="absolute inset-0 z-10 flex items-center justify-center bg-background/90 px-6 text-center">
        <p className="max-w-md text-xs text-muted-foreground">
          {i18nT(
            "This graph was projected in the relational space, so its coordinates are layout positions, not longitudes and latitudes. Nothing is drawn rather than placing entities somewhere they are not.",
          )}
        </p>
      </div>
    );
  }

  if (missing && preparing) {
    return (
      <GeoPreparingNotice
        artifactRequest={artifactRequest}
        onDiagnose={onDiagnose}
        onRetryBuild={onRetryBuild}
      />
    );
  }

  if (missing) {
    return (
      <div className="absolute inset-0 z-10 flex items-center justify-center px-6 text-center">
        <div className="max-w-md space-y-1.5">
          <p className="text-xs text-muted-foreground">
            {i18nT(
              "No geographic projection has been loaded for this project yet.",
            )}
          </p>
          <DiagnoseButton onClick={onDiagnose} />
        </div>
      </div>
    );
  }

  if (summary?.state === "no_binding" && !hasTemporalPositions) {
    return (
      <div className="absolute inset-0 z-10 flex items-center justify-center bg-background/85 px-6 text-center">
        <div className="max-w-md space-y-1.5">
          <p className="text-sm font-medium text-foreground">
            {i18nT("Nothing here is on the map yet")}
          </p>
          <p className="text-xs text-muted-foreground">
            {i18nT(
              "No kinds in this project have locations, so no items appear on the map. In Data Map, choose the details that hold a kind’s coordinates or shape.",
            )}
          </p>
          <DiagnoseButton onClick={onDiagnose} />
        </div>
      </div>
    );
  }

  if (summary?.state === "nothing_placed" && !hasTemporalPositions) {
    return (
      <div className="absolute inset-0 z-10 flex items-center justify-center bg-background/85 px-6 text-center">
        <div className="max-w-md space-y-1.5">
          <p className="text-sm font-medium text-foreground">
            {i18nT("No entity resolved to a coordinate")}
          </p>
          <p className="text-xs text-muted-foreground">
            {i18nRich(
              "{value0} entities belong to a geo-bound type, but none resolved through the current mapping.",
              { value0: formatNumber(summary.placeable) },
            )}
          </p>
          <DiagnoseButton onClick={onDiagnose} />
        </div>
      </div>
    );
  }

  // Not while a window is in flight: "zoom out or pan to where the data is"
  // tells the operator to do the thing they are already waiting on, and the
  // emptiness belongs to the viewport they have left.
  if (summary?.state === "empty_viewport" && !summary.pending) {
    // WHY THE CAMERA IS NOT ALWAYS THE ANSWER. An empty window means the
    // served viewport held no node, and the camera is only one of the three
    // things that can empty it. A focus restricts the window to one entity's
    // neighbourhood and a type filter restricts it to some types; ask for both
    // at once and they can select disjoint sets, which returns nothing at
    // every zoom level on earth. Telling that operator to pan is advice they
    // cannot act on -- the map is empty because of a control they set, not
    // because of where they are looking, and the panel already offers the
    // control that undoes it.
    if (hasFocus && hasTypeFilter) {
      return (
        <div className="absolute inset-0 z-10 flex items-center justify-center px-6 text-center">
          <div className="max-w-sm space-y-1.5 rounded-md bg-background/85 px-3 py-2 backdrop-blur">
            <p className="text-sm font-medium text-foreground">
              {i18nT("Nothing matches the focus and the type filter together")}
            </p>
            <p className="text-xs text-muted-foreground">
              {i18nT(
                "The focused entity has no neighbour of the selected types, so this window is empty at every zoom. Clear the focus or select the focused entity's own type.",
              )}
            </p>
            {onClearFocus ? (
              <Button
                type="button"
                size="sm"
                variant="outline"
                className="h-6 px-2 text-xs"
                onClick={onClearFocus}
              >
                {i18nT("Clear focus")}
              </Button>
            ) : null}
          </div>
        </div>
      );
    }
    if (hasFocus) {
      return (
        <div className="absolute inset-0 z-10 flex items-center justify-center px-6 text-center">
          <div className="max-w-sm space-y-1.5 rounded-md bg-background/85 px-3 py-2 backdrop-blur">
            <p className="text-xs text-muted-foreground">
              {i18nT(
                "Nothing in the focused entity's neighbourhood is placed on the map.",
              )}
            </p>
            {onClearFocus ? (
              <Button
                type="button"
                size="sm"
                variant="outline"
                className="h-6 px-2 text-xs"
                onClick={onClearFocus}
              >
                {i18nT("Clear focus")}
              </Button>
            ) : null}
          </div>
        </div>
      );
    }
    if (hasTypeFilter) {
      return (
        <div className="pointer-events-none absolute inset-0 z-10 flex items-center justify-center px-6 text-center">
          <p className="max-w-sm rounded-md bg-background/80 px-3 py-2 text-xs text-muted-foreground backdrop-blur">
            {i18nT(
              "No entity of the selected types is placed in this view. Zoom out, pan, or widen the type filter.",
            )}
          </p>
        </div>
      );
    }
    return (
      <div className="pointer-events-none absolute inset-0 z-10 flex items-center justify-center px-6 text-center">
        <p className="max-w-sm rounded-md bg-background/80 px-3 py-2 text-xs text-muted-foreground backdrop-blur">
          {i18nT(
            "No placed entities in this view. Zoom out or pan to where the data is.",
          )}
        </p>
      </div>
    );
  }

  return null;
}

/**
 * Why the ground is flat.
 *
 * A pane with no elevation source draws a plane, and a plane is indistinguishable
 * from genuinely flat country: an analyst looking at a pitched map of the Rockies
 * with no relief in it has no way to tell that the terrain is missing rather than
 * absent. That is the whole reason this exists. It is the same stance the pane
 * takes when no basemap is configured -- state it, draw the honest thing, and
 * name the deployment variable if the server named one -- and deliberately NOT a
 * fallback: there is no substitute elevation source and no synthesised surface,
 * because a made-up landscape under real facilities is a claim about the world
 * that no data supports.
 *
 * Silent when terrain IS drawing. This is a statement about an absence, and a
 * permanent badge over a working map is chrome nobody reads.
 */
export function GeoTerrainNotice({
  reason,
  detail,
}: {
  reason: BasemapUnavailableReason | null;
  detail: string | null;
}) {
  const { t: i18nT } = useI18n();
  if (!reason) return null;
  return (
    <div
      className="pointer-events-auto rounded-md border border-border/60 bg-background/85 px-2 py-1 text-caption text-muted-foreground shadow-sm backdrop-blur"
      data-testid="geo-terrain-notice"
    >
      {detail ?? i18nT(GEO_TERRAIN_MESSAGE[reason])}
    </div>
  );
}

/** The sentence per reason, for the reasons that carry none of their own. Only
 *  the configuration route sends a sentence, and a reason latched from a tile
 *  status has nothing to say beyond its own code. */
const GEO_TERRAIN_MESSAGE: Record<BasemapUnavailableReason, LocalizedText> = {
  not_configured: defineText(
    "No terrain elevation is configured. The ground is drawn flat, which is a missing source rather than flat country.",
  ),
  not_permitted: defineText(
    "The configured terrain host is not on this project's egress allowlist. The ground is drawn flat.",
  ),
  unreachable: defineText(
    "The terrain elevation service did not answer. The ground is drawn flat.",
  ),
};

export interface GeoEdgeReadout {
  relationship: string;
  evidence: string;
  source: string;
  target: string;
  x: number;
  y: number;
}

/**
 * The link under the pointer, named with its evidence class.
 *
 * On a supply map the difference between a sourced dependency and a model
 * guess is the whole point of the evidence split, so the readout carries both.
 * Drawn in DOM rather than as a layer: a hover changes no buffer, and putting
 * it on the GPU would rebuild the arcs on every mouse move.
 */
/** Two lines beside the pointer, for whatever the pointer is over. */
export function GeoHoverReadout({
  x,
  y,
  title,
  detail,
  testId,
}: {
  x: number;
  y: number;
  title: string;
  detail: string;
  testId: string;
}) {
  return (
    <div
      className="pointer-events-none absolute z-20 max-w-xs -translate-y-full rounded-md border border-border/60 bg-background/95 px-2 py-1.5 text-caption shadow-md backdrop-blur"
      style={{ left: x + 8, top: y - 8 }}
      data-testid={testId}
    >
      <p className="truncate text-foreground">{title}</p>
      <p className="truncate text-muted-foreground">{detail}</p>
    </div>
  );
}

export function GeoEdgeHoverReadout({ edge }: { edge: GeoEdgeReadout }) {
  return (
    <GeoHoverReadout
      x={edge.x}
      y={edge.y}
      title={`${edge.source} → ${edge.target}`}
      detail={`${edge.relationship} · ${edge.evidence}`}
      testId="geo-edge-readout"
    />
  );
}
