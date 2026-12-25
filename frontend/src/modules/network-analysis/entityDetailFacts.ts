import type { LocalizedText } from "@/lib/i18n";
import { defineText, getActiveLocale, localizeText } from "@/lib/i18n";
import { isBookkeepingPropertyKey } from "@/modules/asset-info/propertyDisplay";
const UUID_RE =
  /^[0-9a-f]{8}-[0-9a-f]{4}-[1-5][0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$/i;
const LONG_HEX_RE = /^[0-9a-f]{24,}$/i;
const INTERNAL_KEY_RE =
  /(^id$|_id$|^row_?key$|transaction|datatable|mapping|materialization|locator|fingerprint|checksum|hash|uuid|source_asset|source_transaction)/i;
const INTERNAL_CONTAINER_KEYS = new Set([
  "_tabular",
  "metadata",
  "provenance",
  "source",
  "source_locator",
  "identity_values",
]);
const INTERNAL_DISPLAY_KEYS = new Set(["key", "osm_key", "summary"]);

const OPERATIONAL_FACT_ORDER = [
  "status",
  "risk",
  "days_supply",
  "inventory_cases",
  "cases_available",
  "dispatch_plan",
  "route_origin",
  "route_transfer",
  "route_destination",
  "assigned_vehicle",
  "recovery_load_cases",
  "execution_role",
  "planned_route_status",
  "route_capacity",
  "territory",
  "shift_start",
  "shift_end",
  "distance_meters",
  "driving_seconds",
  "road_geometry_status",
  "road_geometry_provider",
  "road_geometry_distance_meters",
  "road_geometry_duration_seconds",
] as const;

const OPERATIONAL_FACT_LABELS: Readonly<Record<string, LocalizedText>> = {
  distance_meters: defineText("Route distance"),
  road_geometry_distance_meters: defineText("Route distance"),
  driving_seconds: defineText("Drive time"),
  road_geometry_duration_seconds: defineText("Drive time"),
};

const REFERENCE_ONLY_KEYS = new Set([
  "avatar_attribution",
  "display_name",
  "name",
  "synthetic",
  "road_geometry_source",
  "road_geometry",
]);

/** The facts a record card shows. ``assertedNames`` are properties a source
 *  asserted (the profile's sourced claims): those are the record's own facts
 *  and show even when their name or value reads as an internal id, unless
 *  the name is Lodge's bookkeeping. */
export function buildDisplayFacts(
  properties: Record<string, unknown>,
  displayName: string,
  assertedNames: ReadonlySet<string> = NO_ASSERTED_NAMES,
): Array<[string, unknown]> {
  const facts: Array<[string, unknown]> = [];
  const title = displayName.trim().toLowerCase();

  for (const [key, value] of Object.entries(properties)) {
    if (!hasDisplayValue(value)) continue;
    if (isInternalFact(key, value) && !isAssertedFact(key, assertedNames)) continue;
    if (isObjectRecord(value)) {
      if (key === "identity" || key === "identity_values") {
        for (const [identityKey, identityValue] of Object.entries(value)) {
          if (
            hasDisplayValue(identityValue) &&
            !isInternalFact(identityKey, identityValue) &&
            String(identityValue).trim().toLowerCase() !== title
          ) {
            facts.push([identityKey, identityValue]);
          }
        }
        continue;
      }
      const publicEntries = Object.fromEntries(
        Object.entries(value).filter(
          ([childKey, childValue]) =>
            hasDisplayValue(childValue) &&
            !isInternalFact(childKey, childValue),
        ),
      );
      if (Object.keys(publicEntries).length > 0) {
        facts.push([key, publicEntries]);
      }
      continue;
    }
    if (String(value).trim().toLowerCase() === title) continue;
    facts.push([key, value]);
  }

  return facts;
}

const NO_ASSERTED_NAMES: ReadonlySet<string> = new Set();

function isAssertedFact(key: string, assertedNames: ReadonlySet<string>): boolean {
  return (
    assertedNames.has(key) &&
    !isBookkeepingPropertyKey(key) &&
    !INTERNAL_CONTAINER_KEYS.has(key.trim().toLowerCase())
  );
}

/** Facts an operator needs to make the next decision, ordered consistently
 * across warehouses, routes, accounts, and vehicles. The raw record remains
 * available below the fold; this list is deliberately not a generic dump. */
export function operationalFactEntries(
  facts: readonly [string, unknown][],
): Array<[string, unknown]> {
  return [...facts]
    .filter(([key]) => isOperationalFactKey(key))
    .sort((a, b) => operationalFactRank(a[0]) - operationalFactRank(b[0]));
}

/** Non-operational properties remain inspectable without competing with the
 * inventory/risk/action answer at the top of the inspector. */
export function referenceFactEntries(
  facts: readonly [string, unknown][],
): Array<[string, unknown]> {
  return facts.filter(([key]) => !isOperationalFactKey(key));
}

export function isOperationalFactKey(key: string): boolean {
  const normalized = key.trim().toLowerCase();
  if (REFERENCE_ONLY_KEYS.has(normalized)) return false;
  if ((OPERATIONAL_FACT_ORDER as readonly string[]).includes(normalized)) {
    return true;
  }
  return /(?:stock|supply|inventory|case|visit|display|price|sales|alert|action|priority|objective|capacity|demand|route|shift|duration|distance|provider|geometry|territory|risk)/i.test(
    normalized,
  );
}

function operationalFactRank(key: string): number {
  const normalized = key.trim().toLowerCase();
  const index = OPERATIONAL_FACT_ORDER.indexOf(
    normalized as (typeof OPERATIONAL_FACT_ORDER)[number],
  );
  if (index >= 0) return index;
  if (normalized.endsWith("_cases") || normalized.includes("inventory")) {
    return OPERATIONAL_FACT_ORDER.indexOf("cases_available") + 1;
  }
  return OPERATIONAL_FACT_ORDER.length;
}

/** Format the few measurements that otherwise read like database fields. */
export function formatOperationalFactValue(
  key: string,
  value: unknown,
): string {
  const normalized = key.trim().toLowerCase();
  if (normalized === "planned_route" && isObjectRecord(value)) {
    const stops = Array.isArray(value.stops) ? value.stops.length : 0;
    const load = typeof value.load === "number" ? `${value.load} cases` : null;
    const provider = typeof value.provider === "string" ? value.provider : null;
    const origin = typeof value.origin === "string" ? value.origin : null;
    const transfer =
      typeof value.transfer_stop === "string" ? value.transfer_stop : null;
    const destination =
      typeof value.destination === "string" ? value.destination : null;
    const path = [origin, transfer, destination]
      .filter((part): part is string => Boolean(part))
      .join(" → ");
    const parts = [
      path || null,
      load,
      stops > 0 ? `${stops} stops` : null,
      provider,
    ].filter((part): part is string => Boolean(part));
    return parts.length > 0 ? parts.join(" · ") : "Planned route";
  }
  if (normalized === "days_supply" && typeof value === "number") {
    return `${value.toFixed(1)} days`;
  }
  if (
    (normalized === "inventory_cases" ||
      normalized === "cases_available" ||
      normalized === "route_capacity" ||
      normalized.endsWith("_cases")) &&
    typeof value === "number"
  ) {
    return `${value.toLocaleString(getActiveLocale())} cases`;
  }
  if (
    (normalized === "distance_meters" ||
      normalized === "road_geometry_distance_meters") &&
    typeof value === "number"
  ) {
    return `${(value / 1000).toFixed(1)} km`;
  }
  if (
    (normalized === "driving_seconds" ||
      normalized === "road_geometry_duration_seconds") &&
    typeof value === "number"
  ) {
    const minutes = Math.round(value / 60);
    const hours = Math.floor(minutes / 60);
    const remainder = minutes % 60;
    return hours > 0 ? `${hours}h ${remainder}m` : `${remainder}m`;
  }
  if (normalized === "duration_minutes" && typeof value === "number") {
    const hours = Math.floor(value / 60);
    const minutes = value % 60;
    return hours > 0 ? `${hours}h ${minutes}m` : `${minutes}m`;
  }
  return formatFactValue(value);
}

export function operationalFactLabel(key: string): string {
  return localizeText(
    OPERATIONAL_FACT_LABELS[key.trim().toLowerCase()] ?? humanize(key),
  );
}

/** Keys whose number is a whole count or a code, never grouped or rounded. */
const UNGROUPED_NUMBER_KEY = /(^|_)(year|code|id|zip|postal|fips|iso)(_|$)/;

/**
 * A reference number the way a reader expects it: thousands grouped, at
 * most two decimals, a percent sign or a currency sign when the key says
 * so. ``population 328239523`` and ``gdp_per_capita_usd 90026.5163005744``
 * are what the card showed before; the value is the same, the reader no
 * longer has to count digits.
 */
export function formatReferenceNumber(key: string, value: number): string {
  const normalized = key.trim().toLowerCase();
  const locale = getActiveLocale();
  if (!Number.isFinite(value)) return String(value);
  if (UNGROUPED_NUMBER_KEY.test(normalized)) return String(value);
  const decimals = (limit: number) =>
    value.toLocaleString(locale, { maximumFractionDigits: limit });
  if (/(^|_)(pct|percent|percentage)(_|$)/.test(normalized)) {
    return `${decimals(2)}%`;
  }
  if (/(^|_)musd(_|$)/.test(normalized)) {
    // Millions of dollars: a national figure reads best compact.
    return `$${(value * 1_000_000).toLocaleString(locale, {
      notation: "compact",
      maximumFractionDigits: 1,
    })}`;
  }
  if (/(^|_)(usd|dollars?)(_|$)/.test(normalized)) {
    return `$${decimals(2)}`;
  }
  if (Number.isInteger(value)) return decimals(0);
  if (Math.abs(value) < 1) {
    return value.toLocaleString(locale, { maximumSignificantDigits: 3 });
  }
  return decimals(2);
}

export function formatReferenceFactValue(key: string, value: unknown): string {
  const normalized = key.trim().toLowerCase();
  if (
    (normalized === "latitude" || normalized === "longitude") &&
    typeof value === "number"
  ) {
    return value.toFixed(4);
  }
  if (typeof value === "number") return formatReferenceNumber(key, value);
  if (typeof value === "string" && HTML_TAG.test(value)) {
    // A feed's summary arrives as its HTML; the card is text, so it reads
    // the text of it, with the paragraph breaks kept as spaces.
    return plainTextOfHtml(value);
  }
  if (typeof value === "string" && SNAKE_CASE_LIST.test(value)) {
    // ``gdp_per_capita, inflation, gini`` is a list of property names a
    // scorer wrote; read them the way the labels above them are read.
    return value
      .split(",")
      .map((item) => humanize(item.trim()))
      .join(", ");
  }
  return formatFactValue(value);
}

const HTML_TAG = /<\/?[a-z][a-z0-9-]*(?:\s[^<>]*)?>/i;

const HTML_ENTITIES: Record<string, string> = {
  amp: "&",
  lt: "<",
  gt: ">",
  quot: '"',
  apos: "'",
  nbsp: " ",
};

/** The text of an HTML fragment: tags dropped, block ends read as spaces,
 *  the common entities decoded, whitespace collapsed. Not a parser: enough
 *  for a feed summary, and never the markup itself. */
export function plainTextOfHtml(html: string): string {
  return html
    .replace(/<\s*(br|\/p|\/li|\/div|\/h[1-6]|\/tr)\b[^>]*>/gi, " ")
    .replace(/<[^>]+>/g, "")
    .replace(/&(#x?[0-9a-f]+|[a-z]+);/gi, (match, code: string) => {
      const lower = code.toLowerCase();
      if (lower.startsWith("#x")) return String.fromCodePoint(parseInt(lower.slice(2), 16));
      if (lower.startsWith("#")) return String.fromCodePoint(parseInt(lower.slice(1), 10));
      return HTML_ENTITIES[lower] ?? match;
    })
    .replace(/\s+/g, " ")
    .trim();
}

/** Two or more lower-case identifiers separated by commas, at least one of
 *  them snake_case, and nothing else: ``gdp_per_capita, inflation, gini``. */
const SNAKE_CASE_LIST = /^(?=.*_)[a-z][a-z0-9_]*(?:\s*,\s*[a-z][a-z0-9_]*)+$/;

export function hasDisplayValue(value: unknown): boolean {
  if (value === null || value === undefined || value === "") return false;
  if (Array.isArray(value)) return value.length > 0;
  if (typeof value === "object") return Object.keys(value).length > 0;
  return true;
}

export function isInternalFact(key: string, value: unknown): boolean {
  const normalized = key.trim().toLowerCase();
  if (
    normalized.startsWith("__") ||
    INTERNAL_CONTAINER_KEYS.has(normalized) ||
    INTERNAL_DISPLAY_KEYS.has(normalized)
  ) {
    return true;
  }
  if (INTERNAL_KEY_RE.test(normalized)) return true;
  if (typeof value === "string") {
    const trimmed = value.trim();
    if (normalized === "route" && /^route-\d+$/i.test(trimmed)) return true;
    return UUID_RE.test(trimmed) || LONG_HEX_RE.test(trimmed);
  }
  if (Array.isArray(value)) {
    return value.every((item) => isInternalFact(key, item));
  }
  return false;
}

export function isObjectRecord(
  value: unknown,
): value is Record<string, unknown> {
  return typeof value === "object" && value !== null && !Array.isArray(value);
}

export function formatFactValue(value: unknown): string {
  const shape = geometrySummary(value);
  if (shape !== null) return shape;
  if (typeof value === "string") {
    const trimmed = value.trim();
    if (
      (trimmed.startsWith("{") && trimmed.endsWith("}")) ||
      (trimmed.startsWith("[") && trimmed.endsWith("]"))
    ) {
      try {
        const parsed: unknown = JSON.parse(trimmed);
        if (Array.isArray(parsed) || isObjectRecord(parsed)) {
          return formatStructuredFactValue(parsed);
        }
      } catch {
        // A user-authored string that merely resembles JSON remains readable as written.
      }
    }
  }
  if (Array.isArray(value)) {
    return value
      .filter((item) => !isInternalFact("", item))
      .map(formatFactValue)
      .join(", ");
  }
  if (isObjectRecord(value)) {
    const entries = Object.entries(value)
      .filter(
        ([key, item]) => hasDisplayValue(item) && !isInternalFact(key, item),
      )
      .map(([key, item]) => `${humanize(key)}: ${formatFactValue(item)}`);
    return entries.length > 0 ? entries.join("; ") : "Recorded";
  }
  if (typeof value === "boolean") return value ? "Yes" : "No";
  return String(value);
}

const WKT_GEOMETRY =
  /^\s*(?:SRID=\d+;\s*)?(MULTIPOLYGON|POLYGON|MULTILINESTRING|LINESTRING|MULTIPOINT|POINT|GEOMETRYCOLLECTION)\s*(?:Z|M|ZM)?\s*\(/i;
const WKT_POSITION = /-?\d+(?:\.\d+)?(?:e[-+]?\d+)?\s+-?\d+(?:\.\d+)?/gi;
const GEOJSON_GEOMETRY_TYPES = new Set([
  "Point",
  "MultiPoint",
  "LineString",
  "MultiLineString",
  "Polygon",
  "MultiPolygon",
  "GeometryCollection",
]);
const GEOMETRY_LABELS: Record<string, string> = {
  point: "Point",
  multipoint: "Points",
  linestring: "Line",
  multilinestring: "Lines",
  polygon: "Polygon",
  multipolygon: "Polygons",
  geometrycollection: "Shapes",
};

/** A geometry value (WKT, or a GeoJSON geometry object or string) read as
 *  what it is rather than its coordinates: "Polygon, 27 points". The map
 *  draws the shape itself; a card listing thousands of numbers says nothing
 *  a person can use. Null for anything that is not a geometry. */
export function geometrySummary(value: unknown): string | null {
  let kind: string | null = null;
  let points = 0;
  let parts = 1;
  if (typeof value === "string") {
    const match = WKT_GEOMETRY.exec(value);
    if (match) {
      kind = match[1]!.toLowerCase();
      points = (value.match(WKT_POSITION) ?? []).length;
    } else {
      // Only a JSON object naming a type can be GeoJSON; any other text is
      // not parsed at all.
      const trimmed = value.trim();
      if (!trimmed.startsWith("{") || !trimmed.includes('"type"')) return null;
      try {
        return geometrySummary(JSON.parse(trimmed));
      } catch {
        return null;
      }
    }
  } else if (
    isObjectRecord(value) &&
    typeof value.type === "string" &&
    GEOJSON_GEOMETRY_TYPES.has(value.type) &&
    ("coordinates" in value || "geometries" in value)
  ) {
    kind = value.type.toLowerCase();
    points = countPositions(value.coordinates ?? value.geometries);
    if (kind.startsWith("multi") && Array.isArray(value.coordinates)) {
      parts = value.coordinates.length;
    } else if (kind === "geometrycollection" && Array.isArray(value.geometries)) {
      parts = value.geometries.length;
    }
  }
  if (kind === null) return null;
  const label = GEOMETRY_LABELS[kind] ?? "Shape";
  if (kind === "point") return label;
  const partText = parts > 1 ? `${parts} parts, ` : "";
  return `${label}, ${partText}${points.toLocaleString()} ${points === 1 ? "point" : "points"}`;
}

function countPositions(value: unknown): number {
  if (!Array.isArray(value)) {
    if (isObjectRecord(value)) {
      return countPositions(value.coordinates ?? value.geometries);
    }
    return 0;
  }
  if (value.length >= 2 && value.every((item) => typeof item === "number")) {
    return 1;
  }
  return value.reduce<number>((total, item) => total + countPositions(item), 0);
}

function formatStructuredFactValue(value: unknown): string {
  if (Array.isArray(value))
    return value.map(formatStructuredFactValue).join(", ");
  if (isObjectRecord(value)) {
    return Object.entries(value)
      .map(
        ([key, item]) => `${humanize(key)}: ${formatStructuredFactValue(item)}`,
      )
      .join("; ");
  }
  if (typeof value === "boolean") return value ? "Yes" : "No";
  return String(value);
}

/** Tokens a label keeps as the reader writes them: ``gdp_per_capita_usd``
 *  reads "GDP per capita USD", ``inflation_pct`` reads "inflation %". */
const LABEL_TOKENS: Record<string, string> = {
  gdp: "GDP",
  usd: "USD",
  musd: "M USD",
  eur: "EUR",
  gbp: "GBP",
  pct: "%",
  iso2: "ISO2",
  iso3: "ISO3",
  cii: "CII",
  url: "URL",
  id: "ID",
  ids: "IDs",
  cve: "CVE",
  gps: "GPS",
  utc: "UTC",
  eu: "EU",
  un: "UN",
  us: "US",
  uk: "UK",
  lng: "LNG",
  etf: "ETF",
  api: "API",
  ip: "IP",
};

export function humanize(value: string): string {
  return value
    .split("_")
    .map((token) => LABEL_TOKENS[token.toLowerCase()] ?? token)
    .join(" ");
}
