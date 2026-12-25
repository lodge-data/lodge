// @vitest-environment jsdom
import { act } from "react";
import { createRoot } from "react-dom/client";
import { afterEach, expect, it, vi } from "vitest";
import { useProjectSetup } from "./useProjectSetup";

const api = vi.hoisted(() => ({ fetch: vi.fn() }));
vi.mock("./api", () => ({ fetchSetupState: api.fetch }));

afterEach(() => {
  vi.useRealTimers();
  vi.restoreAllMocks();
  api.fetch.mockReset();
});

it("refreshes setup while visible and stops polling after unmount", async () => {
  (globalThis as typeof globalThis & { IS_REACT_ACT_ENVIRONMENT: boolean })
    .IS_REACT_ACT_ENVIRONMENT = true;
  vi.useFakeTimers();
  const visibility = vi.spyOn(document, "hidden", "get").mockReturnValue(false);
  api.fetch.mockResolvedValue({ project_id: "p1", pending_input_requests: 1 });
  function Observer() {
    const { setup, error } = useProjectSetup("p1", true);
    return <span>{error ?? setup?.pending_input_requests ?? "loading"}</span>;
  }
  const container = document.createElement("div");
  const root = createRoot(container);
  await act(async () => root.render(<Observer />));
  expect(container.textContent).toBe("1");
  expect(api.fetch).toHaveBeenCalledTimes(1);
  await act(async () => vi.advanceTimersByTimeAsync(15_000));
  expect(api.fetch).toHaveBeenCalledTimes(2);
  visibility.mockReturnValue(true);
  await act(async () => vi.advanceTimersByTimeAsync(15_000));
  expect(api.fetch).toHaveBeenCalledTimes(2);
  visibility.mockReturnValue(false);
  api.fetch.mockRejectedValueOnce(new Error("Connection lost"));
  await act(async () => document.dispatchEvent(new Event("visibilitychange")));
  expect(api.fetch).toHaveBeenCalledTimes(3);
  expect(container.textContent).toBe("Connection lost");
  await act(async () => vi.advanceTimersByTimeAsync(15_000));
  expect(api.fetch).toHaveBeenCalledTimes(4);
  expect(container.textContent).toBe("1");
  await act(async () => root.unmount());
  await act(async () => vi.advanceTimersByTimeAsync(15_000));
  expect(api.fetch).toHaveBeenCalledTimes(4);
});

it("reports a failed live refresh to other setup readers and clears it on recovery", async () => {
  (globalThis as typeof globalThis & { IS_REACT_ACT_ENVIRONMENT: boolean })
    .IS_REACT_ACT_ENVIRONMENT = true;
  vi.useFakeTimers();
  vi.spyOn(document, "hidden", "get").mockReturnValue(false);
  api.fetch.mockResolvedValue({ project_id: "p1", pending_input_requests: 0 });
  function Observer({ live }: { live: boolean }) {
    const { error } = useProjectSetup("p1", live);
    return <span>{error ?? "current"}</span>;
  }
  const container = document.createElement("div");
  const root = createRoot(container);
  await act(async () => root.render(<><Observer live /><Observer live={false} /></>));
  expect(container.textContent).toBe("currentcurrent");
  api.fetch.mockRejectedValueOnce(new Error("Connection lost"));
  await act(async () => vi.advanceTimersByTimeAsync(15_000));
  expect(container.textContent).toBe("Connection lostConnection lost");
  await act(async () => vi.advanceTimersByTimeAsync(15_000));
  expect(container.textContent).toBe("currentcurrent");
  await act(async () => root.unmount());
});
