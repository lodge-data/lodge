/** Property declarations and geographic/time binding validation. */
import { defineSourceText } from "@/lib/i18n";
// ---------------------------------------------------------------------------
// Shared property shape (JSONB `properties` on both definition kinds)

export interface OntologyProperty {
  name: string;
  type: string;
  required?: boolean;
  description?: string | null;
  enum_values?: string[] | null;
  /** Entity types only: the value changes over time, so writes must be dated
   *  and land as time-series observations. Never set on a geometry property. */
  temporal?: boolean;
  /** Number properties only: values must be whole numbers. */
  integer?: boolean;
}

// Mirrors ``PROPERTY_TYPES`` in
// ``backend/models/knowledge/entity_type_definitions.py``. ``geometry`` is a
// WKT / GeoJSON-valued property: a geo binding of kind "wkt" or "geojson"
// requires the property it names to be declared with this type, because a WKT
// string declared ``string`` lands in ``value_text`` under an md5-hash index
// and is structurally unqueryable. ``json`` holds a structured value (an
// object such as a route plan, an array, or a scalar) stored as given.
export const PROPERTY_TYPES = [
  "string",
  "number",
  "boolean",
  "date",
  "url",
  "enum",
  "geometry",
  "json",
] as const;

// Mirrors ``UNDATED_PROPERTY_TYPES`` on the backend: dated observations hold
// number, string, boolean or date values, so a property of these types is
// never temporal and never asked whether it changes over time.
const UNDATED_PROPERTY_TYPES: ReadonlySet<string> = new Set(["geometry", "json"]);

export function isUndatedType(type: string): boolean {
  return UNDATED_PROPERTY_TYPES.has(type);
}

// ---------------------------------------------------------------------------
// Geographic binding
//
// How entities of a type get a position on the map. DECLARED on the type,
// never sniffed from property names. ``{}`` means unbound: the type does not
// appear on the map at all. Mirrors ``GEO_BINDING_KINDS`` and
// ``validate_geo_binding`` on the backend, which is the authority; the client
// copy exists so a wrong binding is refused before it is submitted.

export const GEO_BINDING_KINDS = ["lat_lon", "wkt", "geojson"] as const;

export type GeoBindingKind = (typeof GEO_BINDING_KINDS)[number];

export interface GeoBinding {
  kind?: GeoBindingKind;
  lat_property?: string;
  lon_property?: string;
  geometry_property?: string;
  /** Geometry kinds only: whether the map paints the shape as a zone.
   *  Absent means yes. */
  draw_shape?: boolean;
  /** lat_lon only: positions are dated observations, kept as a history. */
  temporal?: boolean;
  /** Every stored key this editor does not edit (stacking, mark rendering,
   *  height, colour-by, and any key added later), carried through a save
   *  unchanged. The backend validates them; dropping them would silently
   *  restyle a map. Changing the kind replaces the binding, and these with it. */
  carried?: Record<string, GeoBindingValue>;
}

type GeoBindingValue = string | number | boolean;

/** The keys the editor owns; everything else stored on a binding is carried. */
const EDITED_GEO_KEYS = new Set([
  "kind",
  "lat_property",
  "lon_property",
  "geometry_property",
  "draw_shape",
  "temporal",
]);

function carriedGeoKeys(entry: Record<string, unknown>): Partial<GeoBinding> {
  const carried: Record<string, GeoBindingValue> = {};
  for (const [key, value] of Object.entries(entry)) {
    if (EDITED_GEO_KEYS.has(key)) continue;
    if (typeof value === "string" || typeof value === "number" || typeof value === "boolean") {
      carried[key] = value;
    }
  }
  return Object.keys(carried).length > 0 ? { carried } : {};
}

// WHEN an entity of this type is valid: the two date properties that open and
// close its window, either alone. ``{}`` means timeless. Mirrors
// ``validate_time_binding`` on the backend, which is the authority.

export interface TimeBinding {
  valid_from_property?: string;
  valid_to_property?: string;
}

export function normalizeTimeBinding(raw: unknown): TimeBinding {
  if (!raw || typeof raw !== "object") return {};
  const source = raw as Record<string, unknown>;
  const binding: TimeBinding = {};
  const from = source.valid_from_property;
  const to = source.valid_to_property;
  if (typeof from === "string" && from.trim()) {
    binding.valid_from_property = from.trim();
  }
  if (typeof to === "string" && to.trim())
    binding.valid_to_property = to.trim();
  return binding;
}

/** The refusals the backend would give, checked before submitting. */
export function validateTimeBinding(
  binding: TimeBinding,
  properties: OntologyProperty[],
): string | null {
  const from = binding.valid_from_property;
  const to = binding.valid_to_property;
  if (!from && !to) return null;
  const dates = new Set(
    properties
      .filter(
        (property) => property.type === "date" || property.type === "string",
      )
      .map((property) => property.name.trim()),
  );
  for (const name of [from, to]) {
    if (name && !dates.has(name)) {
      return defineSourceText("{name} must be a date or text detail of this kind", { name });
    }
  }
  if (from && to && from === to) {
    return defineSourceText("Start and end must be different details");
  }
  return null;
}

export function normalizeGeoBinding(raw: unknown): GeoBinding {
  if (!raw || typeof raw !== "object") return {};
  const entry = raw as Record<string, unknown>;
  const kind = entry.kind;
  if (typeof kind !== "string") return {};
  if (!(GEO_BINDING_KINDS as readonly string[]).includes(kind)) return {};
  if (kind === "lat_lon") {
    return {
      kind: "lat_lon",
      lat_property:
        typeof entry.lat_property === "string" ? entry.lat_property : "",
      lon_property:
        typeof entry.lon_property === "string" ? entry.lon_property : "",
      ...(entry.temporal === true ? { temporal: true } : {}),
      ...carriedGeoKeys(entry),
    };
  }
  return {
    kind: kind as "wkt" | "geojson",
    geometry_property:
      typeof entry.geometry_property === "string"
        ? entry.geometry_property
        : "",
    ...(typeof entry.draw_shape === "boolean"
      ? { draw_shape: entry.draw_shape }
      : {}),
    ...carriedGeoKeys(entry),
  };
}

/**
 * The reason this binding would be refused, or ``null``. Mirrors
 * ``validate_geo_binding`` (backend/modules/ontology/entity_types/validation.py)
 * against the DRAFT property list, so the editor can refuse before the PATCH.
 */
export function validateGeoBinding(
  binding: GeoBinding,
  properties: OntologyProperty[],
): string | null {
  if (!binding.kind) return null;
  const declared = new Map(
    properties
      .map((property) => [property.name.trim(), property.type] as const)
      .filter(([name]) => Boolean(name)),
  );
  const require = (
    label: string,
    name: string | undefined,
    expected: string,
  ) => {
    if (!name) return defineSourceText("Choose the {label} detail.", { label });
    const actual = declared.get(name);
    if (actual === undefined) {
      return defineSourceText("{name} is not a declared detail of this kind.", { name });
    }
    if (actual !== expected) {
      return defineSourceText("{name} is declared {actual}; a {kind} binding needs a {expected} detail.", { name, actual, kind: binding.kind, expected });
    }
    return null;
  };
  if (binding.kind === "lat_lon") {
    const latitude = require(defineSourceText("latitude"), binding.lat_property, "number");
    if (latitude) return latitude;
    const longitude = require(defineSourceText("longitude"), binding.lon_property, "number");
    if (longitude) return longitude;
    if (binding.lat_property === binding.lon_property) {
      return defineSourceText("Latitude and longitude must be different details.");
    }
    return null;
  }
  return require(defineSourceText("geometry"), binding.geometry_property, "geometry");
}

/** The wire value for a binding, or ``null`` when the type must be unbound. */
export function geoBindingPayload(
  binding: GeoBinding,
): Record<string, GeoBindingValue> | null {
  if (binding.kind === "lat_lon") {
    return {
      kind: "lat_lon",
      lat_property: binding.lat_property ?? "",
      lon_property: binding.lon_property ?? "",
      // Sent only when on, so a binding that never used it reads unchanged.
      ...(binding.temporal === true ? { temporal: true } : {}),
      ...binding.carried,
    };
  }
  if (binding.kind === "wkt" || binding.kind === "geojson") {
    return {
      kind: binding.kind,
      geometry_property: binding.geometry_property ?? "",
      // Sent only when the operator turned it off: absent means on, and a
      // payload that always spelled it out would make every older binding
      // look edited.
      ...(binding.draw_shape === false ? { draw_shape: false } : {}),
      ...binding.carried,
    };
  }
  return null;
}

export function normalizeProperties(raw: unknown): OntologyProperty[] {
  if (!Array.isArray(raw)) return [];
  return raw.map((property: Record<string, unknown>) => ({
    name: typeof property.name === "string" ? property.name : "",
    type: typeof property.type === "string" ? property.type : "string",
    required: property.required === true,
    description:
      typeof property.description === "string" ? property.description : "",
    enum_values: Array.isArray(property.enum_values)
      ? property.enum_values.filter((v): v is string => typeof v === "string")
      : null,
    // Either decision is kept as loaded: dropping an explicit false would
    // erase it on the next save.
    ...(typeof property.temporal === "boolean" ? { temporal: property.temporal } : {}),
    ...(property.integer === true ? { integer: true } : {}),
  }));
}

const NO_NAMES: ReadonlySet<string> = new Set();

/** Whether a property still has to say if it changes over time: every
 *  property added to an entity type must, so the type cannot be saved while
 *  one is undecided. A saved property stays as it was loaded, a geometry
 *  or json property never changes over time, and a coordinate dated by a temporal geo binding
 *  is decided there. */
export function isUndecided(
  property: OntologyProperty,
  savedNames: ReadonlySet<string> = NO_NAMES,
  datedByGeo: ReadonlySet<string> = NO_NAMES,
): boolean {
  const name = property.name.trim();
  return (
    !isUndatedType(property.type) &&
    typeof property.temporal !== "boolean" &&
    !savedNames.has(name) &&
    !datedByGeo.has(name)
  );
}

/** The names of the undecided properties, for the message that blocks saving. */
export function undecidedProperties(
  properties: OntologyProperty[],
  savedNames: ReadonlySet<string> = NO_NAMES,
  datedByGeo: ReadonlySet<string> = NO_NAMES,
): string[] {
  // An unnamed row is not saved at all, so it does not block the save.
  return properties
    .filter((property) => property.name.trim() && isUndecided(property, savedNames, datedByGeo))
    .map((property) => property.name.trim());
}

/** The properties as the type write sends them: each one's ``temporal``
 *  decision exactly as made, and absent where none was made. */

export function cleanProperties(properties: OntologyProperty[]): OntologyProperty[] {
  return properties
    .map((property) => {
      const cleaned: OntologyProperty = {
        name: property.name.trim(),
        type: property.type,
        required: property.required === true,
      };
      const description = property.description?.trim();
      if (description) cleaned.description = description;
      if (property.type === "enum") {
        const values = (property.enum_values ?? [])
          .map((value) => value.trim())
          .filter(Boolean);
        if (values.length) cleaned.enum_values = values;
      }
      if (!isUndatedType(property.type) && typeof property.temporal === "boolean") {
        cleaned.temporal = property.temporal;
      }
      if (property.integer === true && property.type === "number") {
        cleaned.integer = true;
      }
      return cleaned;
    })
    .filter((property) => Boolean(property.name));
}

