// @vitest-environment jsdom
import { act } from "react";
import { createRoot, type Root } from "react-dom/client";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

const apiFetch = vi.hoisted(() => vi.fn());
vi.mock("@/api/client", () => ({ apiFetch, apiFetchStream: vi.fn() }));

import { useWaitingChat, WAITING_CHAT_POLL_MS } from "./useWaitingChat";
import { WaitingChatLine } from "./WaitingChatLine";

Object.assign(globalThis, { IS_REACT_ACT_ENVIRONMENT: true });

const reattachToRun = vi.fn(async () => true);
const setMessages = vi.fn();
let container: HTMLDivElement;
let root: Root;

function Chat({ id, isStreaming = false }: { id: string | null; isStreaming?: boolean }) {
  const waitingFor = useWaitingChat({
    conversationId: id,
    isStreaming,
    reattachToRun,
    setMessages,
  });
  return <WaitingChatLine waitingFor={waitingFor ?? null} />;
}

const show = (id: string | null, isStreaming = false) =>
  act(async () => root.render(<Chat id={id} isStreaming={isStreaming} />));
const nextCheck = () =>
  act(async () => {
    await vi.advanceTimersByTimeAsync(WAITING_CHAT_POLL_MS);
  });
const waiting = { active: false, waiting_for: "connector_import" };
const idle = { active: false, waiting_for: null };

beforeEach(() => {
  vi.useFakeTimers();
  container = document.createElement("div");
  root = createRoot(container);
});

afterEach(async () => {
  await act(async () => root.unmount());
  vi.useRealTimers();
  vi.resetAllMocks();
});

describe("a chat waiting for background work", () => {
  it("says what it waits for and joins the turn that follows", async () => {
    apiFetch.mockResolvedValueOnce(waiting).mockResolvedValueOnce(waiting);
    await show("c1");
    expect(container.textContent).toContain("An import is running");

    await nextCheck();
    expect(reattachToRun).not.toHaveBeenCalled();

    apiFetch.mockResolvedValueOnce({ active: true, waiting_for: null });
    await nextCheck();
    expect(reattachToRun).toHaveBeenCalledExactlyOnceWith("c1");
  });

  it("joins the next turn when the last one is still closing as it asks", async () => {
    apiFetch.mockResolvedValue({ active: true, waiting_for: "lodge_update" });
    await show("c1");
    expect(container.textContent).toContain("Lodge was just updated");
    expect(reattachToRun).not.toHaveBeenCalled();
    await nextCheck();
    expect(reattachToRun).toHaveBeenCalledExactlyOnceWith("c1");
  });

  it("shows the answer of a turn that came and went between two checks", async () => {
    apiFetch.mockResolvedValueOnce(waiting);
    await show("c1");
    apiFetch
      .mockResolvedValueOnce(idle)
      .mockResolvedValueOnce([
        { id: "m1", role: "assistant", content: "Your app is ready.", metadata_json: null },
      ]);
    await nextCheck();

    expect(setMessages).toHaveBeenCalledOnce();
    expect(JSON.stringify(setMessages.mock.calls[0])).toContain("Your app is ready.");
    expect(container.textContent).toBe("");
  });

  it("keeps asking through a dropped connection", async () => {
    apiFetch.mockResolvedValueOnce(waiting);
    await show("c1");
    apiFetch.mockRejectedValueOnce(new Error("offline"));
    await nextCheck();
    expect(container.textContent).toContain("An import is running");

    apiFetch.mockResolvedValueOnce({ active: true });
    await nextCheck();
    expect(reattachToRun).toHaveBeenCalledOnce();
  });

  it("asks once and then leaves an idle chat alone", async () => {
    apiFetch.mockResolvedValue(idle);
    await show("c1");
    await nextCheck();
    await nextCheck();
    expect(apiFetch).toHaveBeenCalledOnce();
    expect(container.textContent).toBe("");
  });

  it("does not ask while a turn streams or without a chat", async () => {
    await show("c1", true);
    await show(null);
    expect(apiFetch).not.toHaveBeenCalled();
  });
});
