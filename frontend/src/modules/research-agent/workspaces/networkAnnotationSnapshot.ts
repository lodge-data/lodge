import type { GeoAnnotation } from "@/modules/network-analysis/geo/annotations/types";

const MAX_ANNOTATIONS = 100;
const MAX_POINTS = 2_000;
const MAX_REVISIONS = 50;
const MAX_COMMENTS = 100;
const DECIMALS = 6;

type BoundRegion = (value: unknown) => Record<string, unknown> | null;

function boundPoint(value: unknown): number[] | null {
  if (!Array.isArray(value) || value.length < 2) return null;
  const [longitude, latitude] = value;
  if (typeof longitude !== "number" || typeof latitude !== "number") return null;
  if (!Number.isFinite(longitude) || !Number.isFinite(latitude)) return null;
  if (longitude < -180 || longitude > 180 || latitude < -90 || latitude > 90) return null;
  const factor = 10 ** DECIMALS;
  return [Math.round(longitude * factor) / factor, Math.round(latitude * factor) / factor];
}

function boundText(value: unknown, max: number): string | undefined {
  return typeof value === "string" ? value.slice(0, max) : undefined;
}

function boundTone(value: unknown): GeoAnnotation["tone"] {
  return value === "blue" || value === "red" || value === "green" ? value : "amber";
}

export function boundGeoAnnotationsForSnapshot(
  value: unknown,
  boundRegion: BoundRegion,
): GeoAnnotation[] {
  if (!Array.isArray(value)) return [];
  const out: GeoAnnotation[] = [];
  for (const raw of value.slice(0, MAX_ANNOTATIONS)) {
    if (!raw || typeof raw !== "object" || Array.isArray(raw)) continue;
    const annotation = raw as Record<string, unknown>;
    if (typeof annotation.id !== "string" || !annotation.id) continue;
    const kind = annotation.kind;
    if (kind !== "point" && kind !== "line" && kind !== "polygon" && kind !== "text") continue;
    const rawGeometry = annotation.geometry;
    if (!rawGeometry || typeof rawGeometry !== "object" || Array.isArray(rawGeometry)) continue;
    const geometry = rawGeometry as Record<string, unknown>;
    let boundedGeometry: GeoAnnotation["geometry"] | null = null;
    if (geometry.type === "Point") {
      const point = boundPoint(geometry.coordinates);
      if (point) boundedGeometry = { type: "Point", coordinates: point as [number, number] };
    } else if (geometry.type === "LineString" && Array.isArray(geometry.coordinates)) {
      if (geometry.coordinates.length >= 2 && geometry.coordinates.length <= MAX_POINTS) {
        const points = geometry.coordinates.map(boundPoint);
        if (points.every((point) => point !== null)) {
          boundedGeometry = {
            type: "LineString",
            coordinates: points as [number, number][],
          };
        }
      }
    } else if (geometry.type === "Polygon") {
      const region = boundRegion(geometry);
      if (region?.type === "Polygon" && Array.isArray(region.coordinates)) {
        boundedGeometry = {
          type: "Polygon",
          coordinates: region.coordinates as [number, number][][],
        };
      }
    }
    if (!boundedGeometry) continue;
    out.push({
      id: annotation.id.slice(0, 128),
      kind,
      label: typeof annotation.label === "string" ? annotation.label.slice(0, 512) : "",
      description:
        typeof annotation.description === "string"
          ? annotation.description.slice(0, 2_000)
          : undefined,
      tone: boundTone(annotation.tone),
      geometry: boundedGeometry,
      created_at:
        typeof annotation.created_at === "string" ? annotation.created_at.slice(0, 64) : "",
      author_id: boundText(annotation.author_id, 128),
      author_name: boundText(annotation.author_name, 512),
      updated_at: boundText(annotation.updated_at, 64),
      revisions: Array.isArray(annotation.revisions)
        ? annotation.revisions.slice(-MAX_REVISIONS).flatMap((raw) => {
            if (!raw || typeof raw !== "object" || Array.isArray(raw)) return [];
            const revision = raw as Record<string, unknown>;
            const updated_at = boundText(revision.updated_at, 64);
            const label = boundText(revision.label, 512);
            if (!updated_at || label === undefined) return [];
            return [{
              updated_at,
              label,
              description: boundText(revision.description, 2_000),
              tone: boundTone(revision.tone),
              author_id: boundText(revision.author_id, 128),
              author_name: boundText(revision.author_name, 512),
            }];
          })
        : [],
      comments: Array.isArray(annotation.comments)
        ? annotation.comments.slice(-MAX_COMMENTS).flatMap((raw) => {
            if (!raw || typeof raw !== "object" || Array.isArray(raw)) return [];
            const comment = raw as Record<string, unknown>;
            const id = boundText(comment.id, 128);
            const body = boundText(comment.body, 2_000);
            const created_at = boundText(comment.created_at, 64);
            if (!id || !body || !created_at) return [];
            return [{
              id,
              body,
              created_at,
              author_id: boundText(comment.author_id, 128),
              author_name: boundText(comment.author_name, 512),
            }];
          })
        : [],
    });
  }
  return out;
}
