import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { attachAppDataBridge } from "./appDataBridge";

const RUN = { definition_id: "d", target_entity_id: "e" };
const READ = { method: "GET", path: "/ontology/relationships", query: {} };
const SAVE = {
  method: "POST",
  path: "/ontology/operation-runs",
  body: RUN,
  idempotencyKey: "move-1",
};

let dispose: (() => void) | null = null;
beforeEach(() => vi.useFakeTimers({ toFake: ["setTimeout", "clearTimeout"] }));
afterEach(() => {
  dispose?.();
  dispose = null;
  vi.useRealTimers();
});

async function send(args: unknown, dispatch: () => Promise<unknown>) {
  const onEvent = vi.fn();
  const channel = new MessageChannel();
  dispose = attachAppDataBridge({ port: channel.port1, dispatch, onEvent });
  const reply = new Promise<{ result?: unknown; error?: unknown }>((resolve) => {
    channel.port2.onmessage = (event) => resolve(event.data);
    channel.port2.start();
  });
  channel.port2.postMessage({ type: "rpc", id: 1, method: "api", args });
  let answered = false;
  void reply.then(() => (answered = true));
  while (!answered) {
    await vi.advanceTimersByTimeAsync(500);
    await new Promise((resolve) => setImmediate(resolve));
  }
  return { reply: await reply, onEvent };
}

const dropped = () => new TypeError("Failed to fetch");

describe("requests whose connection is cut", () => {
  it.each([
    ["a read", READ, dropped()],
    ["a keyed save", SAVE, dropped()],
    ["a read with no API behind the web server", READ, { status: 502, message: "Bad Gateway" }],
  ])("sends %s again without reporting an error", async (_name, args, error) => {
    const dispatch = vi
      .fn()
      .mockRejectedValueOnce(error)
      .mockRejectedValueOnce(error)
      .mockResolvedValue({ ok: true });
    const { reply, onEvent } = await send(args, dispatch);
    expect(reply.result).toEqual({ ok: true });
    expect(dispatch).toHaveBeenCalledTimes(3);
    expect(onEvent).not.toHaveBeenCalled();
  });

  it("never repeats a save the server could apply twice", async () => {
    const dispatch = vi.fn().mockRejectedValue(dropped());
    const { reply } = await send({ ...SAVE, idempotencyKey: undefined }, dispatch);
    expect(reply.error).toBeDefined();
    expect(dispatch).toHaveBeenCalledTimes(1);
  });

  it("does not repeat a refusal, and gives up when the connection stays down", async () => {
    const refused = vi.fn().mockRejectedValue({ status: 403, message: "No" });
    expect((await send(READ, refused)).reply.error).toBeDefined();
    expect(refused).toHaveBeenCalledTimes(1);
    dispose?.();
    const down = vi.fn().mockRejectedValue(dropped());
    const { reply, onEvent } = await send(READ, down);
    expect(reply.error).toBeDefined();
    expect(down).toHaveBeenCalledTimes(4);
    expect(onEvent).toHaveBeenCalledTimes(1);
  });
});
