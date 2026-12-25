import { beforeEach, describe, expect, it, vi } from "vitest";

import { apiFetch } from "@/api/client";

import {
  AppCapabilityRequestError,
  dispatchAppCapabilityRpc,
} from "./appCapabilityBridge";

vi.mock("@/api/client", () => ({
  apiFetch: vi.fn(),
  ApiRequestError: class ApiRequestError extends Error {
    status: number;
    detail?: string;

    constructor(error: { status: number; message: string; detail?: string }) {
      super(error.message);
      this.status = error.status;
      this.detail = error.detail;
    }
  },
}));

const fetchMock = vi.mocked(apiFetch);
const signal = new AbortController().signal;

describe("app capability bridge", () => {
  beforeEach(() => fetchMock.mockReset());

  it("uses the captured project for discovery and calls", async () => {
    fetchMock
      .mockResolvedValueOnce([{ name: "query_ontology", read_only: true }])
      .mockResolvedValueOnce({ total: 1, entities: [{ id: "athlete-1" }] });

    await dispatchAppCapabilityRpc("project-1", "capabilities", {}, signal);
    const result = await dispatchAppCapabilityRpc(
      "project-1",
      "call",
      {
        name: "query_ontology",
        arguments: { entity_type: "athlete" },
      },
      signal,
    );

    expect(fetchMock.mock.calls[0]?.[0]).toBe(
      "/app-workspaces/capabilities?project_id=project-1",
    );
    expect(fetchMock.mock.calls[1]?.[1]).toMatchObject({
      method: "POST",
      body: JSON.stringify({
        action: "call",
        name: "query_ontology",
        arguments: { entity_type: "athlete" },
      }),
    });
    expect(result).toMatchObject({ total: 1 });
  });

  it("rejects scope overrides and invalid capability names", async () => {
    await expect(
      dispatchAppCapabilityRpc(
        "project-1",
        "call",
        {
          name: "query_ontology",
          arguments: {},
          projectId: "project-2",
        },
        signal,
      ),
    ).rejects.toThrow(AppCapabilityRequestError);

    await expect(
      dispatchAppCapabilityRpc(
        "project-1",
        "describe",
        { name: "../control" },
        signal,
      ),
    ).rejects.toThrow("Capability name is not valid");
    expect(fetchMock).not.toHaveBeenCalled();
  });
});
