import { describe, expect, it, vi } from "vitest";

import { createSpatialRenderLoop } from "./spatialRenderLoop";

function harness(updates: boolean[]) {
  const callbacks = new Map<number, FrameRequestCallback>();
  let nextFrame = 1;
  const render = vi.fn();
  const requestShadowUpdate = vi.fn();
  const loop = createSpatialRenderLoop({
    requestFrame: (callback) => {
      const id = nextFrame++;
      callbacks.set(id, callback);
      return id;
    },
    cancelFrame: (id) => void callbacks.delete(id),
    update: () => updates.shift() ?? false,
    render,
    requestShadowUpdate,
  });
  const runNext = () => {
    const entry = callbacks.entries().next().value as
      | [number, FrameRequestCallback]
      | undefined;
    if (!entry) return false;
    callbacks.delete(entry[0]);
    entry[1](0);
    return true;
  };
  return { callbacks, loop, render, requestShadowUpdate, runNext };
}

describe("createSpatialRenderLoop", () => {
  it("coalesces invalidations and sleeps after a stable frame", () => {
    const state = harness([false]);
    state.loop.invalidate();
    state.loop.invalidate();
    expect(state.callbacks.size).toBe(1);
    expect(state.runNext()).toBe(true);
    expect(state.render).toHaveBeenCalledTimes(1);
    expect(state.callbacks.size).toBe(0);
  });

  it("continues only while damped controls report movement", () => {
    const state = harness([true, true, false]);
    state.loop.invalidate();
    expect(state.runNext()).toBe(true);
    expect(state.runNext()).toBe(true);
    expect(state.runNext()).toBe(true);
    expect(state.render).toHaveBeenCalledTimes(3);
    expect(state.callbacks.size).toBe(0);
  });

  it("requests one shadow refresh even when a frame is already queued", () => {
    const state = harness([false]);
    state.loop.invalidate();
    state.loop.invalidate(true);
    expect(state.callbacks.size).toBe(1);
    expect(state.requestShadowUpdate).toHaveBeenCalledTimes(1);
  });

  it("cancels queued work and ignores later invalidation after disposal", () => {
    const state = harness([false]);
    state.loop.invalidate();
    const cancelledCallback = [...state.callbacks.values()][0];
    if (!cancelledCallback) throw new Error("expected a queued frame");
    state.loop.dispose();
    cancelledCallback(0);
    state.loop.invalidate(true);
    expect(state.callbacks.size).toBe(0);
    expect(state.requestShadowUpdate).not.toHaveBeenCalled();
    expect(state.render).not.toHaveBeenCalled();
  });
});
