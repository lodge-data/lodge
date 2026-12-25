import { GeoBindingSummary } from "./GeoBindingSummary";
import type { LocalizedText } from "@/lib/i18n";
/**
 * Geographic binding editor for one entity type.
 *
 * Geography is DECLARED, never sniffed. This is the surface where the
 * declaration is made: which of the type's own properties carry latitude and
 * longitude, or which one carries a geometry.
 *
 * Two things make it usable rather than a form over a JSON blob.
 *
 * Only properties that actually exist on the type are offered, filtered to the
 * type the server requires for the chosen kind (``number`` for lat/lon,
 * ``geometry`` for WKT/GeoJSON), and the offer is driven by the DRAFT property
 * list rather than the saved one, so a property added in the same editing
 * session is bindable without a round trip.
 *
 * The live resolve rate is shown next to the binding. A wrong binding produces
 * no error anywhere -- every entity comes back ``missing`` and the map is
 * silently empty -- so "3 of 4,812 entities have a position" is the only thing
 * that makes the mistake visible, and the per-reason breakdown names which
 * mistake it is.
 */

import { IconAlertTriangle, IconMapPin, IconPlus } from "@tabler/icons-react";
import { useMemo } from "react";
import { Button } from "@/components/ui/button";
import { formatNumber } from "@/lib/format";
import { formatPercent } from "@/lib/i18n/format";
import { PLACEMENT_REASON_LABELS } from "@/modules/network-analysis/geo/geoPlacementSummary";
import {
  placementFraction,
  placementTotal,
  type GeoPlacementTypeReport,
} from "@/modules/network-analysis/geo/region/regionSelectApi";
import type { GeoBinding, OntologyProperty } from "./schemaApi";
import { GEO_BINDING_KINDS, validateGeoBinding } from "./schemaApi";
import { defineText, defineSourceText, useI18n } from "@/lib/i18n";

interface GeoBindingEditorProps {
  /** Draft properties of the type being edited. */
  properties: OntologyProperty[];
  value: GeoBinding;
  onChange: (value: GeoBinding) => void;
  /** Placement outcomes for this type, when the project has been reported. */
  report: GeoPlacementTypeReport | null;
  reportLoading: boolean;
  reportError: string | null;
  /** False while creating a type that has no entities yet. */
  showReport: boolean;
  /** Atomically add draft properties and bind them without leaving this step. */
  onCreateProperties?: (
    properties: OntologyProperty[],
    binding: GeoBinding,
  ) => void;
}

const KIND_LABEL: Record<(typeof GEO_BINDING_KINDS)[number] | "", LocalizedText> = {
  "": defineText("Not on the map"),
  lat_lon: defineText("Latitude / longitude details"),
  wkt: defineText("Shape detail (WKT)"),
  geojson: defineText("Shape detail (GeoJSON)"),
};

function propertyNamesOfType(
  properties: OntologyProperty[],
  type: string,
): string[] {
  return properties
    .map((property) => property.name.trim())
    .filter((name, index) => Boolean(name) && properties[index].type === type);
}

export function GeoBindingEditor({
  properties,
  value,
  onChange,
  report,
  reportLoading,
  reportError,
  showReport,
  onCreateProperties,
}: GeoBindingEditorProps) {
  const { t: i18nT } = useI18n();
  const numberProperties = useMemo(
    () => propertyNamesOfType(properties, "number"),
    [properties],
  );
  const geometryProperties = useMemo(
    () => propertyNamesOfType(properties, "geometry"),
    [properties],
  );

  const kind = value.kind ?? "";
  const problem = validateGeoBinding(value, properties);

  const changeKind = (next: string) => {
    if (next === "") {
      onChange({});
      return;
    }
    if (next === "lat_lon") {
      onChange({
        kind: "lat_lon",
        lat_property: numberProperties[0] ?? "",
        lon_property:
          numberProperties.find((name) => name !== numberProperties[0]) ?? "",
      });
      return;
    }
    onChange({
      kind: next as "wkt" | "geojson",
      geometry_property: geometryProperties[0] ?? "",
    });
  };

  return (
    <div className="space-y-2" data-testid="geo-binding-editor">
      <select
        value={kind}
        onChange={(event) => changeKind(event.target.value)}
        className="h-8 w-full rounded-md border border-border bg-background px-2 text-sm"
        aria-label={i18nT("Geographic binding kind")}
        data-testid="geo-binding-kind"
      >
        <option value="">{i18nT(KIND_LABEL[""])}</option>
        {GEO_BINDING_KINDS.map((candidate) => (
          <option key={candidate} value={candidate}>
            {i18nT(KIND_LABEL[candidate])}
          </option>
        ))}
      </select>

      <GeoBindingSummary value={value} />

      {kind === "lat_lon" ? (
        <div className="space-y-2">
          <div className="grid grid-cols-2 gap-2">
            <PropertySelect
              label={defineSourceText("Latitude")}
              testId="geo-binding-lat"
              value={value.lat_property ?? ""}
              options={numberProperties}
              emptyHint={defineSourceText("No number details yet")}
              onChange={(next) => onChange({ ...value, lat_property: next })}
            />
            <PropertySelect
              label={defineSourceText("Longitude")}
              testId="geo-binding-lon"
              value={value.lon_property ?? ""}
              options={numberProperties}
              emptyHint={defineSourceText("No number details yet")}
              onChange={(next) => onChange({ ...value, lon_property: next })}
            />
          </div>
          {/* Positions that change are dated observations, kept as a
              history; flat coordinates are then refused on write. */}
          <label className="flex items-start gap-2 text-xs">
            <input
              type="checkbox"
              className="mt-0.5 accent-primary"
              data-testid="geo-binding-temporal"
              checked={value.temporal === true}
              onChange={(event) =>
                onChange({ ...value, temporal: event.target.checked })
              }
            />
            <span>
              <span className="font-medium">{i18nT("Positions change over time")}</span>
              <span className="block text-muted-foreground">
                {i18nT(
                  "Each position is written with the date it began, and the map keeps the history. Undated coordinates are refused.",
                )}
              </span>
            </span>
          </label>
          {onCreateProperties && numberProperties.length < 2 ? (
            <Button
              type="button"
              variant="outline"
              size="sm"
              className="h-8"
              onClick={() => createCoordinateProperties(properties, onCreateProperties)}
            >
              <IconPlus size={14} />
              {i18nT("Create latitude and longitude details")}
            </Button>
          ) : null}
        </div>
      ) : null}

      {kind === "wkt" || kind === "geojson" ? (
        <div className="space-y-2">
          <PropertySelect
            label={defineSourceText("Geometry")}
            testId="geo-binding-geometry"
            value={value.geometry_property ?? ""}
            options={geometryProperties}
            emptyHint={defineSourceText("No shape details yet")}
            onChange={(next) => onChange({ ...value, geometry_property: next })}
          />
          {onCreateProperties && geometryProperties.length === 0 ? (
            <Button
              type="button"
              variant="outline"
              size="sm"
              className="h-8"
              onClick={() => createGeometryProperty(properties, kind, onCreateProperties)}
            >
              <IconPlus size={14} />
              {i18nT("Create shape detail")}
            </Button>
          ) : null}
          {/* The map paints a bound shape as a zone unless the type says
              otherwise. Absent means on, so the box reads the default. */}
          <label className="flex items-start gap-2 text-xs">
            <input
              type="checkbox"
              className="mt-0.5 accent-primary"
              data-testid="geo-binding-draw-shape"
              checked={value.draw_shape !== false}
              onChange={(event) => onChange({ ...value, draw_shape: event.target.checked })}
            />
            <span>
              <span className="font-medium">{i18nT("Draw the shape on the map")}</span>
              <span className="block text-muted-foreground">
                {i18nT(
                  "Draw each item's shape as a zone in its marker color. When off, show only its marker.",
                )}
              </span>
            </span>
          </label>
        </div>
      ) : null}

      {problem ? (
        <p
          className="flex items-start gap-1.5 text-[11px] text-destructive"
          role="alert"
          data-testid="geo-binding-problem"
        >
          <IconAlertTriangle size={12} className="mt-0.5 shrink-0" />
          <span>{problem}</span>
        </p>
      ) : null}

      {kind && kind !== "lat_lon" ? (
        <p className="text-[11px] text-muted-foreground">
          {i18nT(
            "Coordinates are read as WGS84 (SRID 4326). Nothing is reprojected, so a geometry in another reference lands hundreds of kilometres off.",
          )}
        </p>
      ) : null}

      {showReport ? (
        <PlacementSummary
          report={report}
          loading={reportLoading}
          error={reportError}
          bound={Boolean(kind)}
        />
      ) : null}
    </div>
  );
}

function createCoordinateProperties(
  properties: OntologyProperty[],
  commit: GeoBindingEditorProps["onCreateProperties"],
) {
  if (!commit) return;
  const next = [...properties];
  const latitude = declaredName(next, "latitude", "number") ?? uniqueName(next, "latitude");
  if (!declaredName(next, "latitude", "number")) next.push({ name: latitude, type: "number", required: false });
  const longitude = declaredName(next, "longitude", "number") ?? uniqueName(next, "longitude");
  if (!declaredName(next, "longitude", "number")) next.push({ name: longitude, type: "number", required: false });
  commit(next, { kind: "lat_lon", lat_property: latitude, lon_property: longitude });
}

function createGeometryProperty(
  properties: OntologyProperty[],
  kind: "wkt" | "geojson",
  commit: GeoBindingEditorProps["onCreateProperties"],
) {
  if (!commit) return;
  const name = uniqueName(properties, "geometry");
  commit(
    [...properties, { name, type: "geometry", required: false }],
    { kind, geometry_property: name },
  );
}

function declaredName(
  properties: OntologyProperty[],
  name: string,
  type: string,
): string | null {
  return properties.some((property) => property.name.trim() === name && property.type === type)
    ? name
    : null;
}

function uniqueName(properties: OntologyProperty[], preferred: string): string {
  const names = new Set(properties.map((property) => property.name.trim()));
  if (!names.has(preferred)) return preferred;
  let suffix = 2;
  while (names.has(`${preferred}_${suffix}`)) suffix += 1;
  return `${preferred}_${suffix}`;
}

function PropertySelect({
  label,
  testId,
  value,
  options,
  emptyHint,
  onChange,
}: {
  label: string;
  testId: string;
  value: string;
  options: string[];
  emptyHint: string;
  onChange: (value: string) => void;
}) {
  const { t: i18nT } = useI18n();
  // A binding may name a property that has since been removed from the draft.
  // Keeping it in the list is what makes the mismatch visible instead of
  // silently rewriting the analyst's binding to the first alphabetical option.
  const choices =
    value && !options.includes(value) ? [value, ...options] : options;
  return (
    <label className="block">
      <span className="mb-1 block text-label font-medium text-muted-foreground">
        {label}
      </span>
      <select
        value={value}
        onChange={(event) => onChange(event.target.value)}
        className="h-8 w-full rounded-md border border-border bg-background px-2 text-sm"
        data-testid={testId}
      >
        <option value="">
          {options.length === 0 ? emptyHint : i18nT("select a detail…")}
        </option>
        {choices.map((name) => (
          <option key={name} value={name}>
            {name}
          </option>
        ))}
      </select>
    </label>
  );
}

function PlacementSummary({
  report,
  loading,
  error,
  bound,
}: {
  report: GeoPlacementTypeReport | null;
  loading: boolean;
  error: string | null;
  bound: boolean;
}) {
  const { t: i18nT, rich: i18nRich } = useI18n();
  if (loading) {
    return (
      <p
        className="text-[11px] text-muted-foreground"
        data-testid="geo-binding-report-loading"
      >
        {i18nT("Checking how many items can be placed…")}
      </p>
    );
  }
  if (error) {
    return (
      <p
        className="text-[11px] text-muted-foreground"
        data-testid="geo-binding-report-error"
      >
        {i18nRich("Placement report unavailable: {value0}", { value0: error })}
      </p>
    );
  }
  if (!bound) return null;
  if (!report) {
    return (
      <p
        className="text-[11px] text-muted-foreground"
        data-testid="geo-binding-report-empty"
      >
        {i18nT(
          "No items of this kind have been placed yet. Save the location settings to place them.",
        )}
      </p>
    );
  }

  const total = placementTotal(report);
  const fraction = placementFraction(report);
  // The bar reads the ratio directly; only the caption is formatted, and it is
  // formatted by the shared percent formatter rather than by rounding to a
  // tenth and appending a literal "%".
  const barPercent =
    total === 0 ? 0 : Math.min(100, Math.max(0, fraction * 100));
  const reasons = Object.entries(report.reasons)
    .filter(([, count]) => count > 0)
    .sort((a, b) => b[1] - a[1]);

  return (
    <div
      className="rounded-md border bg-muted/40 px-2 py-1.5"
      data-testid="geo-binding-report"
    >
      <div className="flex items-center gap-1.5 text-[11px]">
        <IconMapPin size={12} className="shrink-0 text-muted-foreground" />
        <span
          className={
            total > 0 && fraction < 0.5
              ? "font-medium text-destructive"
              : "font-medium"
          }
          data-testid="geo-binding-report-rate"
        >
          {i18nRich("Items placed: {value0} of {value1}", {
            value0: formatNumber(report.placed),
            value1: formatNumber(total),
          })}
        </span>
        <span className="text-muted-foreground">
          (
          {formatPercent(total === 0 ? 0 : fraction, undefined, {
            maximumFractionDigits: 1,
          })}
          )
        </span>
      </div>
      <div className="mt-1 h-1 w-full overflow-hidden rounded bg-border">
        <div
          className={
            fraction < 0.5 ? "h-full bg-destructive" : "h-full bg-primary"
          }
          style={{ width: `${barPercent}%` }}
        />
      </div>
      {reasons.length > 0 ? (
        <ul
          className="mt-1.5 space-y-0.5"
          data-testid="geo-binding-report-reasons"
        >
          {reasons.map(([reason, count]) => (
            <li key={reason} className="flex items-center gap-2 text-[11px]">
              <span className="min-w-0 flex-1 truncate text-muted-foreground">
                {i18nT(PLACEMENT_REASON_LABELS[reason] ?? reason)}
              </span>
              <span className="tabular-nums text-muted-foreground">
                {formatNumber(count)}
              </span>
            </li>
          ))}
        </ul>
      ) : null}
    </div>
  );
}
