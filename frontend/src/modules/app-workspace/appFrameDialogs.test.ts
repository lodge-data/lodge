import { runInNewContext } from "node:vm";
import { expect, it, vi } from "vitest";
import { dialogNoticesBootstrap } from "./appFrameDialogs";

it("reports each blocked dialog and returns what the blocked dialog returns", () => {
  const reportError = vi.fn();
  const window: Record<string, unknown> = { reportError };
  runInNewContext(dialogNoticesBootstrap(), { window, Error, String, console });

  expect((window.alert as () => unknown)()).toBeUndefined();
  expect((window.confirm as () => unknown)()).toBe(false);
  expect((window.prompt as () => unknown)()).toBeNull();

  expect(
    reportError.mock.calls.map(([error]) => (error as Error).message),
  ).toEqual([
    "window.alert() does not open inside a Lodge app and returned undefined. Ask in an in-app dialog instead.",
    "window.confirm() does not open inside a Lodge app and returned false. Ask in an in-app dialog instead.",
    "window.prompt() does not open inside a Lodge app and returned null. Ask in an in-app dialog instead.",
  ]);
});

it("falls back to the console where reportError is missing", () => {
  const error = vi.fn();
  const window: Record<string, unknown> = {};
  runInNewContext(dialogNoticesBootstrap(), {
    window,
    Error,
    String,
    console: { error },
  });

  expect((window.confirm as () => unknown)()).toBe(false);
  expect(error).toHaveBeenCalledOnce();
});
