// @vitest-environment jsdom
import { act } from "react";
import { createRoot } from "react-dom/client";
import { MemoryRouter } from "react-router-dom";
import { expect, it, vi } from "vitest";

import type { ChatMessage } from "@/hooks/useResearchStream";
import { BuildTranscript } from "./BuildTranscript";

it("shows what was said, and an OK it waits for is given right there", async () => {
  Object.assign(globalThis, {
    IS_REACT_ACT_ENVIRONMENT: true,
    ResizeObserver: class {
      observe() {}
      disconnect() {}
    },
  });
  const decide = vi.fn().mockResolvedValue(undefined);
  const messages = [
    { id: "1", role: "user", blocks: [{ type: "text", text: "Track my orders" }] },
    {
      id: "2",
      role: "assistant",
      blocks: [
        { type: "text", text: "I need to send one email." },
        {
          type: "approval",
          requestId: "r1",
          tool: "send_email",
          summary: "Send an email",
          details: [],
          reversible: false,
          decision: null,
        },
      ],
    },
  ] as unknown as ChatMessage[];
  const host = document.createElement("div");
  const root = createRoot(host);
  await act(async () =>
    root.render(
      <MemoryRouter>
        <BuildTranscript projectId="p" messages={messages} working onDecide={decide} />
      </MemoryRouter>,
    ),
  );
  await vi.waitFor(() => expect(host.textContent).toContain("I need to send one email."));
  expect(host.textContent).toContain("Track my orders");
  const approve = [...host.querySelectorAll("button")].find((button) =>
    /approve|allow/i.test(button.textContent ?? ""),
  );
  await act(async () => approve?.click());
  expect(decide).toHaveBeenCalledWith("r1", expect.stringMatching(/^approve/));
  await act(async () => root.unmount());
});
