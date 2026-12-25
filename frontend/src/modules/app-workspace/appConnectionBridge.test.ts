import { afterEach, describe, expect, it, vi } from "vitest";
const { apiFetch } = vi.hoisted(() => ({ apiFetch: vi.fn() }));
vi.mock("@/api/client", () => ({ apiFetch }));
import { attachAppDataBridge } from "./appDataBridge";

const TYPE = "00000000-0000-4000-8000-000000000010";
const TARGET = "00000000-0000-4000-8000-000000000020";
const CONNECTOR = "00000000-0000-4000-8000-000000000040";
const RUN = "00000000-0000-4000-8000-000000000030";
const requirement = {
  connector_type: "quickbooks",
  actions: ["quickbooks.Purchase.create"],
  background: false,
};
const args = {
  method: "POST",
  path: "/ontology/operation-runs",
  body: {
    operation_type_id: TYPE,
    target_entity_id: TARGET,
    parameters: { record: { Amount: 12 } },
    execute: true,
  },
};
const refusal = {
  status: 409,
  message: "Connect",
  rawDetail: {
    code: "connection_required",
    message: "Connect your account",
    connection: requirement,
  },
};

describe("contextual app connection", () => {
  const cleanup: (() => void)[] = [];
  afterEach(() => {
    cleanup.splice(0).forEach((fn) => fn());
    apiFetch.mockReset();
  });
  async function run(
    connect: (
      r: typeof requirement,
      signal: AbortSignal,
    ) => Promise<string | null>,
    requestArgs = args,
  ) {
    const channel = new MessageChannel();
    const approval = vi.fn();
    const onEvent = vi.fn();
    const detach = attachAppDataBridge({
      port: channel.port1,
      projectId: "project-1",
      onEvent,
      onConnectionRequired: connect,
      onOperationApprovalRequired: approval,
    });
    cleanup.push(detach, () => channel.port2.close());
    const messages: unknown[] = [];
    const result = new Promise<{
      result: { status: string };
      error: { code: string };
    }>((resolve) => {
      channel.port2.onmessage = ({ data }) => {
        messages.push(data);
        if (data.type === "rpc-result") resolve(data);
      };
      channel.port2.start();
    });
    channel.port2.postMessage({
      type: "rpc",
      id: 1,
      method: "api",
      args: requestArgs,
    });
    return { result, messages, approval, onEvent, detach };
  }
  function mockBackend(succeed = true) {
    let writes = 0;
    apiFetch.mockImplementation((path: string) => {
      if (path.startsWith("/ontology/operation-types?"))
        return Promise.resolve([{ id: TYPE, status: "active" }]);
      if (++writes === 1 || !succeed) return Promise.reject(refusal);
      return Promise.resolve({ id: RUN, status: "pending_approval" });
    });
  }
  it("preserves inputs, waits for sign-in, then proposes once with normal approval", async () => {
    mockBackend();
    const connect = vi.fn(async () => CONNECTOR);
    const bridge = await run(connect);
    const response = await bridge.result;
    expect(response.result.status).toBe("pending_approval");
    expect(bridge.messages[0]).toEqual({ type: "rpc-waiting", id: 1 });
    expect(connect).toHaveBeenCalledWith(requirement, expect.any(AbortSignal));
    const writes = apiFetch.mock.calls.filter(
      ([, options]) => options?.method === "POST",
    );
    expect(writes).toHaveLength(2);
    expect(JSON.parse(writes[1][1].body)).toEqual({
      ...args.body,
      connector_id: CONNECTOR,
    });
    expect(bridge.approval).toHaveBeenCalledWith(RUN);
    expect(bridge.onEvent).not.toHaveBeenCalled();
  });
  it("cancellation does not create or execute a run", async () => {
    mockBackend();
    const bridge = await run(async () => null);
    expect((await bridge.result).error.code).toBe("connection_required");
    expect(
      apiFetch.mock.calls.filter(([, options]) => options?.method === "POST"),
    ).toHaveLength(1);
    expect(bridge.approval).not.toHaveBeenCalled();
  });
  it("does not loop when the selected connection is still insufficient", async () => {
    mockBackend(false);
    const connect = vi.fn(async () => CONNECTOR);
    const bridge = await run(connect);
    expect((await bridge.result).error.code).toBe("connection_required");
    expect(connect).toHaveBeenCalledTimes(1);
  });
  it("never retries an execution after a provider failure", async () => {
    apiFetch.mockRejectedValue({
      status: 502,
      message: "Provider unavailable",
    });
    const connect = vi.fn(async () => CONNECTOR);
    const bridge = await run(connect, {
      ...args,
      path: `/ontology/operation-runs/${RUN}/execute`,
    });
    await bridge.result;
    expect(connect).not.toHaveBeenCalled();
    expect(apiFetch).toHaveBeenCalledTimes(1);
  });
  it("repairs a refused execution but requires a new approval without replaying", async () => {
    apiFetch
      .mockRejectedValueOnce(refusal)
      .mockResolvedValueOnce({ id: RUN, status: "pending_approval" });
    const connect = vi.fn(async () => CONNECTOR);
    const bridge = await run(connect, {
      ...args,
      path: `/ontology/operation-runs/${RUN}/execute`,
    });
    expect((await bridge.result).error.code).toBe("connection_repaired");
    expect(connect).toHaveBeenCalledTimes(1);
    expect(bridge.approval).toHaveBeenCalledWith(RUN);
    expect(
      apiFetch.mock.calls.filter(([, options]) => options?.method === "POST"),
    ).toHaveLength(1);
    expect(apiFetch).toHaveBeenLastCalledWith(
      `/ontology/operation-runs/${RUN}/connection?project_id=project-1`,
      expect.objectContaining({
        method: "PATCH",
        body: JSON.stringify({ connector_id: CONNECTOR }),
      }),
    );
  });
});
