import { describe, expect, it, vi } from "vitest";
import { publishAuthBoundary, subscribeAuthBoundary } from "./authBoundary";

describe("auth boundary", () => {
  it("replays authentication published before a subscriber mounts", () => {
    publishAuthBoundary(true);
    const listener = vi.fn();

    const unsubscribe = subscribeAuthBoundary(listener);

    expect(listener).toHaveBeenCalledOnce();
    expect(listener).toHaveBeenCalledWith(true);

    publishAuthBoundary(true);
    expect(listener).toHaveBeenCalledOnce();

    publishAuthBoundary(false);
    expect(listener).toHaveBeenCalledTimes(2);
    expect(listener).toHaveBeenLastCalledWith(false);
    unsubscribe();
  });
});
