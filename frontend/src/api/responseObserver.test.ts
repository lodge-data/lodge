import { describe, expect, it, vi } from "vitest";
import {
  observeApiAttempts,
  parseServerTimingMs,
  reportApiAttempt,
} from "./responseObserver";

describe("Server-Timing", () => {
  it.each([
    ["total;dur=12.3", 12.3],
    ["db;dur=4, total;dur=9", 9],
    ["total; dur=7", 7],
    ["total;desc=\"x\";dur=3", 3],
    ["db;dur=4", null],
    ["total;dur=abc", null],
    ["total;dur=-1", null],
    ["total", null],
    ["", null],
  ])("reads %s", (header, expected) => {
    expect(parseServerTimingMs(header)).toBe(expected);
  });

  it("reads null when the header is absent", () => {
    expect(parseServerTimingMs(null)).toBeNull();
  });
});

describe("attempt observers", () => {
  it("reports the status and server time to the observer of that signal only", () => {
    const first = new AbortController();
    const second = new AbortController();
    const seen = vi.fn();
    const other = vi.fn();
    observeApiAttempts(first.signal, seen);
    observeApiAttempts(second.signal, other);

    reportApiAttempt(
      first.signal,
      new Response("body", { status: 429, headers: { "Server-Timing": "total;dur=5" } }),
    );

    expect(seen).toHaveBeenCalledWith({ status: 429, serverMs: 5 });
    expect(other).not.toHaveBeenCalled();
  });

  it("does nothing for a request with no signal or no observer", () => {
    expect(() => reportApiAttempt(undefined, new Response("x"))).not.toThrow();
    expect(() => reportApiAttempt(new AbortController().signal, new Response("x"))).not.toThrow();
  });
});

describe("reportApiAttempt", () => {
  it("never lets a failing observer fail the request it observes", () => {
    const controller = new AbortController();
    observeApiAttempts(controller.signal, () => {
      throw new Error("observer bug");
    });

    expect(() =>
      reportApiAttempt(controller.signal, new Response(null, { status: 200 })),
    ).not.toThrow();
  });
});
