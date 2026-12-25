import { Map as MapLibreMap } from "maplibre-gl";

/** MapLibre 6 removed map.transform, but deck.gl's non-interleaved overlay
 * still reads transform.elevation when terrain is active. Supply only that
 * camera value through MapLibre's public API so overlay rendering keeps pace
 * with the basemap. This is not an adapter for interleaved rendering. */
export class GeoDeckMap extends MapLibreMap {
  override setStyle(...args: Parameters<MapLibreMap["setStyle"]>): this {
    // A full style replacement otherwise leaves the old terrain depth pass
    // rendering while the new style has no projection/shader prelude yet.
    if (args[1]?.diff === false && this.getTerrain()) this.setTerrain(null);
    return super.setStyle(...args);
  }

  get transform(): { elevation: number } {
    return { elevation: this.getCameraTargetElevation() };
  }
}
