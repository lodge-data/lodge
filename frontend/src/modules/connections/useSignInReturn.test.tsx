// @vitest-environment jsdom
import { afterEach, expect, it, vi } from "vitest";
import { MemoryRouter, useLocation } from "react-router-dom";

import { mount } from "@/components/ui/__tests__/mount";
import type { ProjectConnectionsData } from "./useProjectConnections";
import { useSignInReturn } from "./useSignInReturn";

const getManagedPipelineRun = vi.hoisted(() => vi.fn());
const toastMessage = vi.hoisted(() => vi.fn());
vi.mock("sonner", () => ({ toast: { message: toastMessage } }));
vi.mock("@/modules/pipelines/managedPipelineRunsApi", () => ({
  RUN_TERMINAL_STATUSES: new Set(["succeeded", "failed"]),
  getManagedPipelineRun,
}));

afterEach(() => {
  vi.useRealTimers();
  getManagedPipelineRun.mockReset();
  toastMessage.mockReset();
});

const data = {
  connections: [
    { id: "roster", account_id: "a1", display_name: "Roster" },
    { id: "schedule", account_id: "a1", display_name: "Schedule" },
    { id: "budget", account_id: "a1", display_name: "Budget" },
  ],
} as unknown as ProjectConnectionsData;

let shown: Record<string, unknown> = {};
let address = "";
let reloads = 0;
function Probe() {
  shown = useSignInReturn(data, () => {
    reloads += 1;
  });
  const location = useLocation();
  address = `${location.pathname}${location.search}`;
  return null;
}

async function returnTo(entry: string) {
  reloads = 0;
  shown = {};
  await mount(
    <MemoryRouter initialEntries={[entry]}>
      <Probe />
    </MemoryRouter>,
  );
  await vi.waitFor(() => {
    expect(address).not.toContain("signin=");
    expect(address).not.toContain("runs=");
  });
}

it("follows server-started runs and strips return params from the address", async () => {
  getManagedPipelineRun.mockReturnValue(new Promise(() => undefined));

  await returnTo(
    "/projects/p/connections?connection_account=a1&signin=done&runs=run-1:roster.schedule,run-2:budget",
  );

  await vi.waitFor(() =>
    expect(shown).toEqual({
      roster: { phase: "running", runId: "run-1" },
      schedule: { phase: "running", runId: "run-1" },
      budget: { phase: "running", runId: "run-2" },
    }),
  );
  expect(address).toBe("/projects/p/connections?connection_account=a1");
});

it("reloads once per poll tick when runs finish and clears succeeded entries", async () => {
  vi.useFakeTimers();
  getManagedPipelineRun.mockImplementation(async (runId: string) => ({
    id: runId,
    status: runId === "run-1" ? "succeeded" : "failed",
  }));

  await returnTo("/projects/p/connections?signin=done&runs=run-1:roster.schedule,run-2:budget");
  await vi.advanceTimersByTimeAsync(3100);
  await Promise.resolve();

  expect(reloads).toBe(1);
  await vi.waitFor(() =>
    expect(shown).toEqual({
      budget: { phase: "failed", message: "The sync did not finish." },
    }),
  );
});

it("starts nothing when the sign-in was cancelled", async () => {
  await returnTo("/projects/p/connections?connection_account=a1&signin=cancelled");

  expect(toastMessage).toHaveBeenCalledWith("Sign-in was cancelled. Nothing changed.");
  expect(shown).toEqual({});
  expect(getManagedPipelineRun).not.toHaveBeenCalled();
});
