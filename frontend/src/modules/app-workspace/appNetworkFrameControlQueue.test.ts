import { describe, expect, it, vi } from "vitest";
import { attachAppNetworkFrameControlQueue } from "./appNetworkFrameControlQueue";

function waitForMessages(port: MessagePort, count: number): Promise<void> {
  return new Promise((resolve) => {
    const onMessage = () => {
      count -= 1;
      if (count === 0) {
        port.removeEventListener("message", onMessage);
        resolve();
      }
    };
    port.addEventListener("message", onMessage);
  });
}

describe("embedded network frame startup controls", () => {
  it("replays commands sent before the React control handler subscribes", async () => {
    const channel = new MessageChannel();
    const controls = attachAppNetworkFrameControlQueue(channel.port1);
    const received = waitForMessages(channel.port1, 1);
    channel.port2.postMessage({
      type: "command",
      requestId: 7,
      command: { view_mode: "geographic" },
    });
    await received;

    const listener = vi.fn();
    controls.subscribe(listener);

    expect(listener).toHaveBeenCalledOnce();
    expect(listener).toHaveBeenCalledWith({
      type: "command",
      requestId: 7,
      command: { view_mode: "geographic" },
    });
    controls.dispose();
    channel.port2.close();
  });

  it("preserves startup configuration and command order", async () => {
    const channel = new MessageChannel();
    const controls = attachAppNetworkFrameControlQueue(channel.port1);
    const receivedMessages = waitForMessages(channel.port1, 2);
    channel.port2.postMessage({
      type: "configure",
      initialData: { graphs: [{ kind: "ontology", view: "geographic" }] },
    });
    channel.port2.postMessage({
      type: "command",
      requestId: 8,
      command: { geo_show_labels: false },
    });
    await receivedMessages;

    const received: unknown[] = [];
    controls.subscribe((request) => received.push(request));

    expect(received).toEqual([
      {
        type: "configure",
        initialData: {
          graphs: [{ kind: "ontology", view: "geographic" }],
        },
      },
      {
        type: "command",
        requestId: 8,
        command: { geo_show_labels: false },
      },
    ]);
    controls.dispose();
    channel.port2.close();
  });

  it("queues a theme change sent before the React control handler subscribes", async () => {
    const channel = new MessageChannel();
    const controls = attachAppNetworkFrameControlQueue(channel.port1);
    const received = waitForMessages(channel.port1, 1);
    const theme = { mode: "light", tone: "neutral", tokens: {} };
    channel.port2.postMessage({ type: "theme", theme });
    await received;

    const listener = vi.fn();
    controls.subscribe(listener);

    expect(listener).toHaveBeenCalledExactlyOnceWith({ type: "theme", theme });
    controls.dispose();
    channel.port2.close();
  });
});
