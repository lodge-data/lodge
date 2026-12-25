import type { GeoTracksResult } from "./geoTracksApi";
import { defineSourceText } from "@/lib/i18n";


/** Add one independently completed track read to the visible answer. */
export function mergeGeoTrackResults(
  current: GeoTracksResult | null,
  incoming: GeoTracksResult,
): GeoTracksResult {
  if (!current) return incoming;
  const byId = new Map(current.tracks.map((track) => [track.entity_id, track]));
  for (const track of incoming.tracks) byId.set(track.entity_id, track);
  return {
    ...incoming,
    entity_ids: [...new Set([...current.entity_ids, ...incoming.entity_ids])],
    tracks: [...byId.values()],
    provenances: [
      ...new Set([...current.provenances, ...incoming.provenances]),
    ],
  };
}

/** Split each moving type independently, then interleave the chunks. A busy
 * type cannot monopolize the reader while another type remains invisible. */
export function interleaveGeoTrackEntityChunks(
  groups: readonly (readonly string[])[],
  chunkSize: number,
): string[][] {
  if (!Number.isInteger(chunkSize) || chunkSize < 1) {
    throw new Error(defineSourceText("Track entity chunk size must be a positive integer"));
  }
  const chunksByGroup = groups.map((group) => {
    const chunks: string[][] = [];
    for (let offset = 0; offset < group.length; offset += chunkSize) {
      chunks.push(group.slice(offset, offset + chunkSize));
    }
    return chunks;
  });
  const interleaved: string[][] = [];
  const chunkCount = Math.max(0, ...chunksByGroup.map((chunks) => chunks.length));
  for (let index = 0; index < chunkCount; index += 1) {
    for (const chunks of chunksByGroup) {
      const chunk = chunks[index];
      if (chunk) interleaved.push(chunk);
    }
  }
  return interleaved;
}
