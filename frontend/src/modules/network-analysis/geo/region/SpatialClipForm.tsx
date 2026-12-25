/**
 * Clip a DataTable to the drawn region, from inside the region panel.
 *
 * The other two region actions work on entities the pane already holds. This
 * one asks the server a question about a DataTable's own GEOMETRY column, so
 * it needs a target and a name, and it produces an asset rather than a
 * selection. That is why it is a small form rather than a third button.
 *
 * Three server answers are surfaced verbatim rather than collapsed into "clip
 * failed", because they need different things from the analyst:
 *
 *  - **413**: the region matched more rows than one clip may materialize. The
 *    server creates nothing in that case, so the recovery is a smaller region,
 *    not a retry.
 *  - **duckdb-spatial unavailable**: the rows are still exact -- the geometry
 *    test ran in Python instead of in DuckDB -- but a large clip on that host
 *    is slow, and an operator watching a clip crawl deserves to know why.
 *  - **no clippable table**: a project with no GEOMETRY column anywhere has
 *    nothing to clip, which is a fact about the project rather than a failure.
 *
 * The created table is linked with a plain anchor: this panel is portalled
 * into the geographic pane's rail and is deliberately router-free, and a clip
 * result is a destination the analyst leaves the map for.
 */

import { IconAlertTriangle } from "@tabler/icons-react";
import { useEffect, useMemo, useState } from "react";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { formatNumber } from "@/lib/format";
import type { LngLat } from "../drawing/types";
import {
  MAX_CLIP_TABLE_NAME,
  clipErrorMessage,
  fetchClipTargets,
  runSpatialClip,
  type ClipTarget,
  type SpatialClipResult,
} from "./spatialClipApi";
import { defineSourceText, useI18n } from "@/lib/i18n";

export interface SpatialClipFormProps {
  projectId: string;
  /** The drawn ring, as the region select sent it. */
  polygon: { type: "Polygon"; coordinates: LngLat[][] };
  /** Names the clip output after the region that produced it. */
  zoneName: string;
}

/** The target list, tagged with the project it was loaded for. */
interface LoadedTargets {
  projectId: string;
  targets: ClipTarget[];
  error: string | null;
}

export function SpatialClipForm({
  projectId,
  polygon,
  zoneName,
}: SpatialClipFormProps) {
  const { t: i18nT, rich: i18nRich } = useI18n();
  const [loaded, setLoaded] = useState<LoadedTargets | null>(null);
  const [pickedId, setPickedId] = useState<string | null>(null);
  // Null until the analyst types: the default name is derived from the picked
  // table, and storing it would mean re-deriving over what they wrote.
  const [typedName, setTypedName] = useState<string | null>(null);
  const [pending, setPending] = useState(false);
  // The result carries the name it was created under. Reading the live field
  // instead would relabel a finished clip the moment the analyst edits the
  // name for the next one, and the link would point at a table by the wrong
  // name.
  const [result, setResult] = useState<{
    clipped: SpatialClipResult;
    name: string;
  } | null>(null);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    const controller = new AbortController();
    fetchClipTargets(projectId, controller.signal)
      .then((targets) => {
        if (controller.signal.aborted) return;
        setLoaded({ projectId, targets, error: null });
      })
      .catch((err: unknown) => {
        if (controller.signal.aborted) return;
        setLoaded({ projectId, targets: [], error: clipErrorMessage(err) });
      });
    return () => {
      controller.abort();
    };
  }, [projectId]);

  // A project switch under a mounted panel reads as "loading", never as the
  // previous project's tables.
  const targets = loaded?.projectId === projectId ? loaded.targets : null;
  const target = useMemo(() => {
    if (!targets) return null;
    return (
      targets.find((candidate) => candidate.id === pickedId) ??
      targets[0] ??
      null
    );
  }, [pickedId, targets]);
  const name =
    typedName ??
    (target
      ? `${target.displayName} in ${zoneName}`.slice(0, MAX_CLIP_TABLE_NAME)
      : "");

  const submit = () => {
    if (!target || pending) return;
    const trimmed = name.trim().slice(0, MAX_CLIP_TABLE_NAME);
    if (!trimmed) {
      setError(defineSourceText("Name the table the clip will create."));
      return;
    }
    setPending(true);
    setError(null);
    setResult(null);
    runSpatialClip({
      projectId,
      datatableId: target.id,
      polygon,
      targetTableName: trimmed,
    })
      .then((clipped) => {
        setResult({ clipped, name: trimmed });
        setPending(false);
      })
      .catch((err: unknown) => {
        setError(clipErrorMessage(err));
        setPending(false);
      });
  };

  if (targets === null) {
    return (
      <div
        className="border-t px-3 py-2 text-caption text-muted-foreground"
        data-testid="geo-clip-loading"
      >
        {i18nT("Looking for tables with a geometry column…")}
      </div>
    );
  }

  if (targets.length === 0) {
    return (
      <div
        className="border-t px-3 py-2 text-caption text-muted-foreground"
        data-testid="geo-clip-no-targets"
      >
        {loaded?.error ??
          i18nT(
            "No table in this project declares a geometry column, so there is nothing to clip.",
          )}
      </div>
    );
  }

  return (
    <div
      className="flex flex-col gap-2 border-t p-2"
      data-testid="geo-clip-form"
    >
      <label className="flex flex-col gap-1 text-caption text-muted-foreground">
        {i18nT("Table to clip")}
        <select
          className="h-7 rounded border bg-background px-1 text-xs text-foreground"
          value={target?.id ?? ""}
          onChange={(event) => setPickedId(event.target.value)}
          data-testid="geo-clip-target"
        >
          {targets.map((candidate) => (
            <option key={candidate.id} value={candidate.id}>
              {candidate.displayName}
              {candidate.rowCount === null
                ? ""
                : i18nT("({value0} rows)", {
                    value0: formatNumber(candidate.rowCount),
                  })}
            </option>
          ))}
        </select>
      </label>
      {target ? (
        <div className="text-caption text-muted-foreground">
          {i18nRich("Testing<tag0>{value0}</tag0> against the drawn region.", {
            value0: target.geometryColumn,
            tag0: (chunks) => <span className="font-medium">{chunks}</span>,
          })}
        </div>
      ) : null}
      <label className="flex flex-col gap-1 text-caption text-muted-foreground">
        {i18nT("New table name")}
        <Input
          className="h-7 text-xs"
          value={name}
          maxLength={MAX_CLIP_TABLE_NAME}
          onChange={(event) => setTypedName(event.target.value)}
          data-testid="geo-clip-name"
        />
      </label>
      <Button
        variant="secondary"
        size="sm"
        className="text-xs"
        disabled={pending || !target}
        onClick={submit}
        data-testid="geo-clip-run"
      >
        {pending ? i18nT("Clipping…") : i18nT("Clip to region")}
      </Button>

      {error ? (
        <div
          className="flex items-start gap-2 rounded bg-destructive/10 px-2 py-1.5 text-caption text-destructive"
          role="alert"
          data-testid="geo-clip-error"
        >
          <IconAlertTriangle size={13} className="mt-0.5 shrink-0" />
          <span>{error}</span>
        </div>
      ) : null}

      {result ? (
        <div
          className="flex flex-col gap-1 rounded bg-muted/50 px-2 py-1.5 text-caption"
          role="status"
          data-testid="geo-clip-result"
        >
          {i18nRich(
            "<tag1> Clipped {value0} {value1} into <tag0> {value2} </tag0>. </tag1>",
            {
              value0: formatNumber(result.clipped.row_count),
              value1: result.clipped.row_count === 1 ? i18nT("row") : i18nT("rows"),
              value2: result.name,
              tag0: (chunks) => (
                <a
                  className="font-medium underline"
                  href={`/projects/${projectId}/tables/${result.clipped.table_id}`}
                  data-testid="geo-clip-result-link"
                >
                  {chunks}
                </a>
              ),
              tag1: (chunks) => <span>{chunks}</span>,
            },
          )}
          {result.clipped.spatial_extension_available ? null : (
            <span
              className="text-muted-foreground"
              data-testid="geo-clip-degraded"
            >
              {i18nT(
                "This server cannot load duckdb-spatial, so every row was tested in Python. The rows are exact; a large clip will be slow.",
              )}
            </span>
          )}
          {result.clipped.polygon_repaired ? (
            <span className="text-muted-foreground">
              {i18nT(
                "The drawn outline crossed itself and was repaired before the clip ran.",
              )}
            </span>
          ) : null}
        </div>
      ) : null}
    </div>
  );
}
