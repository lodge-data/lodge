import { UUID_RE } from "../graphsUrl";

export interface GeoSpaceTimeSearchRef {
  run_id: string;
  zone_id: string;
}

export function parseGeoSpaceTimeSearchRef(value: unknown): GeoSpaceTimeSearchRef | null {
  if (!value || typeof value !== "object" || Array.isArray(value)) return null;
  const raw = value as Record<string, unknown>;
  if (typeof raw.run_id !== "string" || !UUID_RE.test(raw.run_id)) return null;
  if (typeof raw.zone_id !== "string" || !raw.zone_id || raw.zone_id.length > 128) return null;
  return { run_id: raw.run_id, zone_id: raw.zone_id };
}
