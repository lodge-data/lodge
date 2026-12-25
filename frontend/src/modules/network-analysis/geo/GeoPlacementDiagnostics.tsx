import { useEffect, useMemo, useState } from "react";

import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog";
import {
  listEntityTypes,
  updateEntityTypeGeoTrackBinding,
  type EntityTypeDetail,
} from "@/modules/ontology-studio/schemaApi";
import { localizeText, useI18n } from "@/lib/i18n";

import {
  fetchGeoPlacementReport,
  type GeoPlacementReport,
} from "./region/regionSelectApi";
import { GeoTemporalReadErrorNotice } from "./GeoCanvasNotices";
import { formatCount, PLACEMENT_REASON_LABELS } from "./geoPlacementSummary";
import { temporalBindingFromStatic } from "./geoTemporalBinding";

interface GeoPlacementDiagnosticsProps {
  open: boolean;
  projectId: string;
  temporalRequested: number;
  temporalResolved: number;
  unpairedPoints: number;
  /** The server's reason the location-history read failed, when it did. */
  temporalReadError: string | null;
  onClose: () => void;
  onBindingChanged: () => void;
}

function stringField(value: unknown): string | null {
  return typeof value === "string" && value.trim() ? value.trim() : null;
}

/** Diagnose and repair geographic field wiring without leaving the map. */
export function GeoPlacementDiagnostics({
  open,
  projectId,
  temporalRequested,
  temporalResolved,
  unpairedPoints,
  temporalReadError,
  onClose,
  onBindingChanged,
}: GeoPlacementDiagnosticsProps) {
  const { t: i18nT } = useI18n();
  const [types, setTypes] = useState<EntityTypeDetail[]>([]);
  const [report, setReport] = useState<GeoPlacementReport | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [savingId, setSavingId] = useState<string | null>(null);

  useEffect(() => {
    if (!open) return;
    const controller = new AbortController();
    setError(null);
    void Promise.all([
      listEntityTypes(projectId, controller.signal),
      fetchGeoPlacementReport(projectId, controller.signal),
    ])
      .then(([nextTypes, nextReport]) => {
        if (controller.signal.aborted) return;
        setTypes(nextTypes);
        setReport(nextReport);
      })
      .catch((reason: unknown) => {
        if (controller.signal.aborted) return;
        setError(
          reason instanceof Error
            ? reason.message
            : i18nT("Unable to load diagnosis"),
        );
      });
    return () => controller.abort();
  }, [i18nT, open, projectId]);

  const rows = useMemo(
    () =>
      types.filter((type) => {
        const placement = type.geo_binding ?? {};
        const track = type.geo_track_binding ?? {};
        return placement.kind === "lat_lon" || track.kind === "lat_lon_series";
      }),
    [types],
  );

  return (
    <Dialog open={open} onOpenChange={(nextOpen) => !nextOpen && onClose()}>
      <DialogContent
        className="flex max-h-[min(36rem,calc(100vh-2rem))] flex-col gap-0 overflow-hidden p-0 sm:max-w-xl"
        data-testid="geo-placement-diagnostics"
      >
        <DialogHeader className="border-b border-border px-3 py-2 pr-10">
          <DialogTitle className="truncate text-sm">
            {i18nT("Geographic data diagnosis")}
          </DialogTitle>
          <DialogDescription className="text-caption">
            {i18nT(
              "Each entity is placed at its latest known location; location-over-time supplies it.",
            )}
          </DialogDescription>
        </DialogHeader>

        <div className="min-h-0 overflow-y-auto p-3 text-xs">
          <div className="mb-3 grid grid-cols-3 border border-border">
            <Metric
              label={i18nT("Temporal entities")}
              value={temporalRequested}
            />
            <Metric label={i18nT("Resolved now")} value={temporalResolved} />
            <Metric label={i18nT("Unpaired fields")} value={unpairedPoints} />
          </div>

          {temporalReadError ? (
            <div className="mb-3">
              <GeoTemporalReadErrorNotice message={temporalReadError} />
            </div>
          ) : null}
          {error ? <p className="text-destructive">{error}</p> : null}
          {!error && rows.length === 0 ? (
            <p className="text-muted-foreground">
              {i18nT(
                "No latitude/longitude mapping is declared on an entity type.",
              )}
            </p>
          ) : null}

          <div className="divide-y divide-border border-y border-border">
            {rows.map((type) => {
              const placement = type.geo_binding ?? {};
              const track = type.geo_track_binding ?? {};
              const temporal = track.kind === "lat_lon_series";
              const lat = stringField(
                temporal ? track.lat_property : placement.lat_property,
              );
              const lon = stringField(
                temporal ? track.lon_property : placement.lon_property,
              );
              const repairBinding = temporalBindingFromStatic(type);
              const typeReport = report?.by_type[type.name];
              const reasons = Object.entries(typeReport?.reasons ?? {}).filter(
                ([, count]) => count > 0,
              );
              return (
                <article key={type.id} className="py-3 first:pt-0 last:pb-0">
                  <div className="flex items-start justify-between gap-3">
                    <div className="min-w-0">
                      <div className="font-medium text-foreground">
                        {type.display_name}
                      </div>
                      <div className="mt-0.5 text-caption text-muted-foreground">
                        {temporal
                          ? i18nT("Location-over-time is connected")
                          : lat && lon
                            ? i18nT(
                                "Coordinates are connected only as static fields",
                              )
                            : i18nT("Coordinate fields are incomplete")}
                      </div>
                    </div>
                    {repairBinding ? (
                      <button
                        type="button"
                        disabled={savingId !== null}
                        onClick={() => {
                          setSavingId(type.id);
                          setError(null);
                          void updateEntityTypeGeoTrackBinding(
                            projectId,
                            type.id,
                            repairBinding,
                          )
                            .then((updated) => {
                              setTypes((current) =>
                                current.map((row) =>
                                  row.id === updated.id ? updated : row,
                                ),
                              );
                              onBindingChanged();
                            })
                            .catch((reason: unknown) => {
                              setError(
                                reason instanceof Error
                                  ? reason.message
                                  : i18nT(
                                      "Unable to connect time-series fields",
                                    ),
                              );
                            })
                            .finally(() => setSavingId(null));
                        }}
                        className="shrink-0 rounded bg-primary px-2.5 py-1.5 text-caption font-medium text-primary-foreground disabled:opacity-50"
                      >
                        {savingId === type.id
                          ? i18nT("Connecting…")
                          : i18nT("Use fields over time")}
                      </button>
                    ) : null}
                  </div>
                  {lat && lon ? (
                    <div className="mt-2 font-mono text-caption text-muted-foreground">
                      {lat} + {lon}
                    </div>
                  ) : null}
                  {typeReport ? (
                    <div className="mt-2 text-caption text-muted-foreground">
                      {formatCount(typeReport.placed)} /{" "}
                      {formatCount(typeReport.entities)}{" "}
                      {i18nT("static coordinates placed")}
                    </div>
                  ) : null}
                  {reasons.length > 0 ? (
                    <ul className="mt-1 space-y-0.5 text-caption text-amber-500">
                      {reasons.map(([reason, count]) => (
                        <li key={reason}>
                          {formatCount(count)} ·{" "}
                          {localizeText(
                            PLACEMENT_REASON_LABELS[reason] ?? reason,
                          )}
                        </li>
                      ))}
                    </ul>
                  ) : null}
                </article>
              );
            })}
          </div>
        </div>
      </DialogContent>
    </Dialog>
  );
}

function Metric({ label, value }: { label: string; value: number }) {
  return (
    <div className="min-w-0 border-r border-border px-2 py-1.5 last:border-r-0">
      <div className="truncate text-caption text-muted-foreground">
        {label}
      </div>
      <div className="tabular-nums text-sm font-medium text-foreground">
        {formatCount(value)}
      </div>
    </div>
  );
}
