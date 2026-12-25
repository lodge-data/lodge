import { describe, expect, it } from "vitest";

import { createProjectSiteModelLayer } from "./geoSiteModelLayer";

describe("createProjectSiteModelLayer", () => {
  it("builds a credentialed immutable layer for a validated project model", () => {
    const layer = createProjectSiteModelLayer({
      id: "model-1",
      url: "/api/network/site-models/project/model/assets/tileset.json",
      theme: "dark",
    });

    expect(layer.id).toBe("network-geo-site-model-model-1");
    expect(layer.props.data).toBe(
      "/api/network/site-models/project/model/assets/tileset.json",
    );
    expect(layer.props.pickable).toBe(false);
    expect(layer.props.loadOptions.fetch.credentials).toBe("include");
    expect(layer.props.onTilesetLoad).not.toBeUndefined();
    expect(typeof layer.props.onTilesetLoad).toBe("function");
    expect(typeof layer.props.onTileLoad).toBe("function");
    expect(typeof layer.props.onTileUnload).toBe("function");
    expect(typeof layer.props.onTileError).toBe("function");
  });

  it("installs only callbacks supplied by the preview", () => {
    const onTilesetLoad = () => undefined;
    const onTileLoad = () => undefined;
    const layer = createProjectSiteModelLayer({
      id: "model-2",
      url: "/api/network/site-models/project/model-2/assets/tileset.json",
      theme: "light",
      onTilesetLoad,
      onTileLoad,
    });

    expect(layer.props.onTilesetLoad).toBe(onTilesetLoad);
    expect(layer.props.onTileLoad).toBe(onTileLoad);
  });
});
