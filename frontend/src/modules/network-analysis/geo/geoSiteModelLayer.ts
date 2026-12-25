import { Tile3DLayer } from "@deck.gl/geo-layers";
import { Tiles3DLoader } from "@loaders.gl/3d-tiles";

import type { GeoTheme } from "./geoBasemap";
import { GEO_SOLID_PARAMETERS } from "./geoDepth";
import { tiles3dLoadOptions } from "./geoTiles3d";

const SITE_MODEL_COLOR: Record<GeoTheme, [number, number, number, number]> = {
  dark: [176, 191, 215, 255],
  light: [92, 108, 132, 255],
};
const NOOP = () => undefined;

/** Draw a validated, project-owned 3D Tiles archive through the audited API. */
export function createProjectSiteModelLayer({
  id,
  url,
  theme,
  onTilesetLoad,
  onTileLoad,
  onTileError,
}: {
  id: string;
  url: string;
  theme: GeoTheme;
  onTilesetLoad?: () => void;
  onTileLoad?: () => void;
  onTileError?: (message: string) => void;
}) {
  return new Tile3DLayer({
    id: `network-geo-site-model-${id}`,
    data: url,
    loader: Tiles3DLoader,
    loadOptions: tiles3dLoadOptions(),
    pickable: false,
    parameters: GEO_SOLID_PARAMETERS,
    _getMeshColor: () => SITE_MODEL_COLOR[theme],
    // Tile3DLayer's declarations mark these optional, but its implementation
    // invokes every one unconditionally. Supplying no-ops here prevents an
    // otherwise successful tileset load from throwing into MapLibre's shared
    // render cycle when the caller does not need lifecycle notifications.
    onTilesetLoad: onTilesetLoad ?? NOOP,
    onTileLoad: onTileLoad ?? NOOP,
    onTileUnload: NOOP,
    onTileError: (...args: unknown[]) => {
      if (!onTileError) return;
      const detail = args[2];
      onTileError(
        typeof detail === "string"
          ? detail
          : "The 3D model could not be loaded.",
      );
    },
  });
}
