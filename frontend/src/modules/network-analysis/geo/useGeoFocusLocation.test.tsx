// @vitest-environment jsdom
import { act } from "react";
import { createRoot, type Root } from "react-dom/client";
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import { useGeoFocusLocation } from "./useGeoFocusLocation";
import type { GeoFocusLocation } from "./useGeoSearchFocus";

function map() {
  return {
    jumpTo: vi.fn(),
    easeTo: vi.fn(),
    getZoom: vi.fn(() => 4),
    getPitch: vi.fn(() => 23),
    getBearing: vi.fn(() => -12),
  };
}

let root: Root, host: HTMLDivElement;
let current: ReturnType<typeof map>;
let mapRef: { current: ReturnType<typeof map> | null };
function Probe({ focus, ready = 0 }: { focus?: GeoFocusLocation | null; ready?: number }) {
  useGeoFocusLocation(mapRef, focus, ready);
  return null;
}
async function render(focus?: GeoFocusLocation | null, ready = 0) {
  await act(async () => root.render(<Probe focus={focus} ready={ready} />));
}
beforeEach(() => {
  Object.assign(globalThis, { IS_REACT_ACT_ENVIRONMENT: true });
  host = document.createElement("div");
  root = createRoot(host);
  current = map();
  mapRef = { current };
});
afterEach(async () => {
  await act(async () => root.unmount());
  host.remove();
  Object.assign(globalThis, { IS_REACT_ACT_ENVIRONMENT: false });
});

it("focuses directly once while preserving the current pitch and bearing", async () => {
  await render({ longitude: 10, latitude: 45, token: 1 });
  expect(current.jumpTo).toHaveBeenCalledExactlyOnceWith({
    center: [10, 45], zoom: 14, pitch: 23, bearing: -12,
  });
  expect(current.easeTo).not.toHaveBeenCalled();
  await render({ longitude: 10, latitude: 45, token: 1 }, 1);
  expect(current.jumpTo).toHaveBeenCalledTimes(1);
});

it("keeps a closer current zoom unless the focus supplies one", async () => {
  current.getZoom.mockReturnValue(17);
  await render({ longitude: 10, latitude: 45, token: 1 });
  expect(current.jumpTo.mock.calls[0][0].zoom).toBe(17);
  await render({ longitude: 20, latitude: 35, token: 2, zoom: 0, pitch: 0, bearing: 0 });
  expect(current.jumpTo).toHaveBeenLastCalledWith({
    center: [20, 35], zoom: 0, pitch: 0, bearing: 0,
  });
});

it("waits for a map before consuming the focus token", async () => {
  mapRef.current = null;
  const focus = { longitude: 10, latitude: 45, token: 1 };
  await render(focus);
  expect(current.jumpTo).not.toHaveBeenCalled();
  mapRef.current = current;
  await render(focus, 1);
  expect(current.jumpTo).toHaveBeenCalledTimes(1);
});

it("does not replay an older focus when the map is recreated", async () => {
  const focus = { longitude: 10, latitude: 45, token: 1 };
  await render(focus);
  const replacement = map();
  mapRef.current = replacement;
  await render(focus, 1);
  expect(replacement.jumpTo).not.toHaveBeenCalled();
  await render({ ...focus, token: 2 }, 1);
  expect(replacement.jumpTo).toHaveBeenCalledTimes(1);
});

it("leaves the operator's camera alone without a focus request", async () => {
  await render(null);
  await render(undefined, 1);
  expect(current.jumpTo).not.toHaveBeenCalled();
});
