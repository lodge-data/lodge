import { afterEach, beforeEach, expect, it, vi } from "vitest";
import { reportEmbeddedNetworks } from "./appEmbeddedNetworkReport";
import { parseEmbeddedNetworkState } from "./appEmbeddedNetworkState";
import { parsePanePicture } from "./appNetworkPanePicture";

const RECT = { x: 0, y: 0, width: 640, height: 480 };
const pane = (id: string) => ({
  id,
  rect: RECT,
  initialData: { workspace_id: "w", graphs: [{ view: "geographic" }, null] },
});
const state = (loading: boolean, nodeCount: number) =>
  parseEmbeddedNetworkState({ loading, nodeCount }) ?? undefined;

beforeEach(() => vi.useFakeTimers());
afterEach(() => vi.useRealTimers());

it("waits for a map to load its records before taking its picture", async () => {
  // A pane is "not loading" before it asks for anything.
  let shown = state(false, 0);
  const pictureOf = vi.fn().mockResolvedValue({ picture: "data:image/jpeg;base64,A", text: "291 places" });
  const report = reportEmbeddedNetworks([pane("map")], () => shown, pictureOf);

  await vi.advanceTimersByTimeAsync(2_000);
  shown = state(true, 0);
  await vi.advanceTimersByTimeAsync(4_000);
  expect(pictureOf).not.toHaveBeenCalled();
  shown = state(false, 291);
  await vi.advanceTimersByTimeAsync(2_000);

  expect(await report).toEqual([
    expect.objectContaining({
      id: "map",
      workspaceId: "w",
      graphCount: 2,
      views: ["geographic"],
      showing: expect.objectContaining({ nodeCount: 291 }),
      text: "291 places",
      picture: "data:image/jpeg;base64,A",
    }),
  ]);
});

it("reports a map that never loaded instead of waiting for ever", async () => {
  const report = reportEmbeddedNetworks(
    [pane("map")],
    () => undefined,
    () => Promise.reject(new Error("closed")),
  );
  await vi.advanceTimersByTimeAsync(15_000);
  expect((await report)[0]).toMatchObject({ showing: null, picture: null, text: "" });
});

it("takes only a bounded JPEG from the frame", () => {
  expect(parsePanePicture({ picture: "data:text/html,x", text: "t".repeat(5_000) })).toEqual({
    picture: null,
    text: "t".repeat(1_000),
  });
  expect(parsePanePicture(null)).toEqual({ picture: null, text: "" });
});
