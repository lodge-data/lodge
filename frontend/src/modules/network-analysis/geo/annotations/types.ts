import type { LngLat } from "../drawing/types";

export type GeoAnnotationKind = "point" | "line" | "polygon" | "text";
export type GeoAnnotationTone = "amber" | "blue" | "red" | "green";

export interface GeoAnnotationRevision {
  updated_at: string;
  author_id?: string;
  author_name?: string;
  label: string;
  description?: string;
  tone?: GeoAnnotationTone;
}

export interface GeoAnnotationComment {
  id: string;
  body: string;
  author_id?: string;
  author_name?: string;
  created_at: string;
}

export interface GeoAnnotation {
  id: string;
  kind: GeoAnnotationKind;
  label: string;
  description?: string;
  tone?: GeoAnnotationTone;
  geometry:
    | { type: "Point"; coordinates: LngLat }
    | { type: "LineString"; coordinates: LngLat[] }
    | { type: "Polygon"; coordinates: LngLat[][] };
  created_at: string;
  author_id?: string;
  author_name?: string;
  updated_at?: string;
  revisions?: GeoAnnotationRevision[];
  comments?: GeoAnnotationComment[];
}

export type GeoAnnotationMode = "pan" | "point" | "line" | "text";
