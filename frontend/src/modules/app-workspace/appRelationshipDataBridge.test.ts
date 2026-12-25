import { afterEach, describe, expect, it, vi } from "vitest";

const { apiFetch } = vi.hoisted(() => ({ apiFetch: vi.fn() }));
vi.mock("@/api/client", () => ({ apiFetch }));

import { attachAppDataBridge } from "./appDataBridge";

function request(port: MessagePort, message: unknown): Promise<unknown> {
  return new Promise((resolve) => {
    port.onmessage = (event) => resolve(event.data);
    port.postMessage(message);
    port.start();
  });
}

describe("app relationship data bridge", () => {
  let dispose: (() => void) | null = null;

  afterEach(() => {
    dispose?.();
    dispose = null;
    apiFetch.mockReset();
  });

  it("returns a paginated branch-scoped relationship envelope", async () => {
    apiFetch.mockResolvedValue([
      { id: "relationship-one" },
      { id: "relationship-two" },
    ]);
    const channel = new MessageChannel();
    dispose = attachAppDataBridge({
      port: channel.port1,
      projectId: "project-1",
      onEvent: vi.fn(),
    });
    const response = await request(channel.port2, {
      type: "rpc",
      id: 22,
      method: "api",
      args: {
        method: "GET",
        path: "/ontology/relationships",
        query: { relationship_type: "packet_for_person", limit: 3, offset: 40 },
      },
    });

    expect(apiFetch.mock.calls[0]?.[0]).toContain("/ontology/relationships?");
    expect(apiFetch.mock.calls[0]?.[0]).toContain("project_id=project-1");
    expect(apiFetch.mock.calls[0]?.[0]).toContain(
      "relationship_type=packet_for_person",
    );
    expect(apiFetch.mock.calls[0]?.[0]).toContain("limit=3");
    expect(apiFetch.mock.calls[0]?.[0]).toContain("offset=40");
    expect(response).toMatchObject({
      result: [{ id: "relationship-one" }, { id: "relationship-two" }],
    });
  });
});
