// @vitest-environment jsdom
import { act } from "react";
import { createRoot, type Root } from "react-dom/client";
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import { NodeCardPrefetch } from "../NodeCardPrefetch";
import { forgetEntityReads } from "../entityReadCache";
import type { GeoScene } from "./geoScene";
import { useGeoCardHover } from "./useGeoCardHover";
import type { GeoPointerInfo } from "./drawing/types";

const api = vi.hoisted(() => ({ apiFetch: vi.fn() }));
vi.mock("@/api/client", () => api);
let hover: (info: GeoPointerInfo) => void;
const drawingHover = vi.fn();
function Probe({ scene }: { scene: GeoScene | null }) {
  hover = useGeoCardHover(scene, drawingHover);
  return null;
}
let root: Root, host: HTMLDivElement;
beforeEach(() => {
  vi.useFakeTimers();
  forgetEntityReads();
  api.apiFetch.mockReset();
  drawingHover.mockReset();
  Object.assign(globalThis, { IS_REACT_ACT_ENVIRONMENT: true });
  host = document.createElement("div");
  root = createRoot(host);
});
afterEach(async () => {
  await act(async () => root.unmount());
  host.remove();
  vi.useRealTimers();
  Object.assign(globalThis, { IS_REACT_ACT_ENVIRONMENT: false });
});
async function mount(known: boolean) {
  const scene = {
    getNodeIndexById: (id: string) => known && id === "subject" ? 0 : undefined,
    getNodeEntityType: () => "timed_place",
  } as unknown as GeoScene;
  await act(async () => root.render(
    <NodeCardPrefetch projectId="p" options={{ by_type: { timed_place: { brief: { score_property: "risk" } } } }} typeCards={new Map()}>
      <Probe scene={scene} />
    </NodeCardPrefetch>,
  ));
}

it("starts a known map mark's configured brief before its slow properties finish", async () => {
  let release: (value: unknown) => void;
  api.apiFetch.mockImplementation((path: string) => path.includes("/brief?")
    ? Promise.resolve({}) : new Promise(resolve => { release = resolve; }));
  await mount(true);
  const info = { object: { entityId: "subject" } };
  hover(info);
  await vi.advanceTimersByTimeAsync(75);
  expect(drawingHover).toHaveBeenCalledWith(info);
  expect(api.apiFetch).toHaveBeenCalledTimes(2);
  expect(api.apiFetch.mock.calls.some(([path]) => path.includes("/brief?") && path.includes("score_property=risk"))).toBe(true);
  release!({ entity_type: "timed_place" });
  await vi.advanceTimersByTimeAsync(0);
});

it("resolves an unknown moving mark's type from properties before using its type card", async () => {
  let release: (value: unknown) => void;
  api.apiFetch.mockImplementation((path: string) => path.includes("/brief?")
    ? Promise.resolve({}) : new Promise(resolve => { release = resolve; }));
  await mount(false);
  hover({ object: { entityId: "subject" } });
  await vi.advanceTimersByTimeAsync(75);
  expect(api.apiFetch).toHaveBeenCalledTimes(1);
  release!({ entity_type: "timed_place" });
  await vi.advanceTimersByTimeAsync(0);
  expect(api.apiFetch).toHaveBeenCalledTimes(2);
});

it("cancels a transient mark when the pointer reaches open ground", async () => {
  await mount(true);
  hover({ object: { entityId: "subject" } });
  hover({});
  await vi.advanceTimersByTimeAsync(75);
  expect(api.apiFetch).not.toHaveBeenCalled();
  expect(drawingHover).toHaveBeenCalledTimes(2);
});
