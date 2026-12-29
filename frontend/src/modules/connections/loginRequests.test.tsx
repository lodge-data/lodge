// @vitest-environment jsdom
import { act } from "react";
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import { apiFetch, ApiRequestError } from "@/api/client";
import { mount } from "@/components/ui/__tests__/mount";
import { useLoginRequests } from "./loginRequests";

vi.mock("@/api/client", async (original) => ({
  ...(await original<typeof import("@/api/client")>()),
  apiFetch: vi.fn(),
}));

function Requests({ project = "first" }: { project?: string }) {
  const { data, error, reload } = useLoginRequests(project);
  return <button onClick={reload}>{error ?? (data ? "ready" : "pending")}</button>;
}

const gateway = new ApiRequestError({ status: 502, message: "Gateway failed" });
const empty = { incoming: [], outgoing: [], can_ask: false };
const read = vi.mocked(apiFetch);

beforeEach(() => {
  vi.useFakeTimers();
  read.mockReset();
});
afterEach(() => {
  vi.useRealTimers();
});

it("recovers a dropped read without surfacing the first failure", async () => {
  read.mockRejectedValueOnce(gateway).mockResolvedValueOnce(empty);
  const { host } = await mount(<Requests />);
  expect(host.textContent).toBe("pending");
  await act(() => vi.advanceTimersByTimeAsync(1000));
  expect(host.textContent).toBe("ready");
  expect(read.mock.calls[1]).toEqual(read.mock.calls[0]);
});

it("stops after one retry and lets the user ask again", async () => {
  read.mockRejectedValue(gateway);
  const { host } = await mount(<Requests />);
  await act(() => vi.advanceTimersByTimeAsync(5000));
  expect(read).toHaveBeenCalledTimes(2);
  expect(host.textContent).toBe(gateway.message);
  read.mockResolvedValueOnce(empty);
  await act(async () => host.querySelector("button")!.click());
  expect(host.textContent).toBe("ready");
});

it("cancels a pending retry when the project changes", async () => {
  read.mockRejectedValueOnce(gateway).mockResolvedValue(empty);
  const { rerender } = await mount(<Requests />);
  await rerender(<Requests project="second" />);
  await act(() => vi.advanceTimersByTimeAsync(5000));
  expect(read.mock.calls.map(([path]) => path)).toEqual([
    "/connectors/login-requests?project_id=first",
    "/connectors/login-requests?project_id=second",
  ]);
});

it("never retries an access refusal", async () => {
  read.mockRejectedValue(new ApiRequestError({ status: 403, message: "Denied" }));
  const { host } = await mount(<Requests />);
  await act(() => vi.advanceTimersByTimeAsync(5000));
  expect(read).toHaveBeenCalledTimes(1);
  expect(host.textContent).toBe("Denied");
});
