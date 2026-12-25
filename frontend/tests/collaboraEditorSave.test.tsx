// @vitest-environment jsdom
import { act, createRef } from "react";
import { createRoot, type Root } from "react-dom/client";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { CollaboraEditor } from "../src/modules/document-workspaces/CollaboraEditor";

const session = vi.hoisted(() => ({
  cool_url: "https://office.example/collabora/browser/dist/cool.html",
  wopi_src: "https://lodge.example/api/wopi/files/workspace-1",
  access_token: "test-session",
  access_token_ttl: Date.now() + 3600000,
  view_only: false,
}));
vi.mock("@/modules/document-workspaces/api", () => ({
  createEditSession: vi.fn().mockResolvedValue(session),
  refreshEditSession: vi.fn().mockResolvedValue(session),
}));
vi.mock("@/lib/i18n", () => {
  const t = (text: string) => text;
  return { useI18n: () => ({ locale: "en", t }), defineText: t };
});
let root: Root;
let container: HTMLDivElement;
let saveRef: ReturnType<typeof createRef<(() => Promise<void>) | null>>;
beforeEach(() => {
  (globalThis as Record<string, unknown>).IS_REACT_ACT_ENVIRONMENT = true;
  container = document.createElement("div");
  document.body.append(container);
  root = createRoot(container);
  saveRef = createRef();
});
afterEach(async () => {
  await act(async () => root.unmount());
  container.remove();
  vi.useRealTimers();
});
async function render() {
  await act(async () =>
    root.render(
      <CollaboraEditor workspaceId="workspace-1" saveRef={saveRef} />,
    ),
  );
}
async function message(
  MessageId: string,
  Values: Record<string, unknown>,
  source = container.querySelector("iframe")!.contentWindow,
) {
  await act(async () =>
    window.dispatchEvent(
      new MessageEvent("message", {
        origin: "https://office.example",
        source,
        data: JSON.stringify({ MessageId, Values }),
      }),
    ),
  );
}
describe("Collabora save acknowledgement", () => {
  it("shows a loading error and allows a fresh session instead of leaving a blank editor", async () => {
    await render();
    await message("App_LoadingStatus", { Status: "Failed" });
    expect(container.textContent).toContain("Failed to open");
    expect(container.querySelector("iframe")).toBeNull();
    await act(async () => container.querySelector("button")!.click());
    expect(container.querySelector("iframe")).not.toBeNull();
    expect(container.textContent).toContain("Opening document");
  });
  it("sends the listening handshake when the frame loads", async () => {
    await render();
    const frame = container.querySelector("iframe")!;
    const post = vi.spyOn(frame.contentWindow!, "postMessage");
    await act(async () => frame.dispatchEvent(new Event("load")));
    expect(post).toHaveBeenCalledWith(
      JSON.stringify({ MessageId: "Host_PostmessageReady" }),
      "https://office.example",
    );
  });
  it("refuses a save before the editor has loaded", async () => {
    await render();
    await expect(saveRef.current!()).rejects.toThrow("not ready");
  });
  it("requests notification and waits for the matching editor acknowledgement", async () => {
    await render();
    await message("App_LoadingStatus", { Status: "Document_Loaded" });
    const post = vi.spyOn(
      container.querySelector("iframe")!.contentWindow!,
      "postMessage",
    );
    const saved = vi.fn();
    const promise = saveRef.current!().then(saved);
    expect(JSON.parse(post.mock.calls[0][0])).toEqual({
      MessageId: "Action_Save",
      Values: { DontTerminateEdit: true, Notify: true },
    });
    await message("Action_Save_Resp", { success: true }, window);
    expect(saved).not.toHaveBeenCalled();
    await message("Action_Save_Resp", { success: true });
    await promise;
    expect(saved).toHaveBeenCalledOnce();
  });
  it("rejects an unsuccessful save instead of allowing materialization", async () => {
    await render();
    await message("App_LoadingStatus", { Status: "Document_Loaded" });
    const assertion = expect(saveRef.current!()).rejects.toThrow(
      "Failed to save",
    );
    await message("Action_Save_Resp", { success: false });
    await assertion;
  });
  it("times out a save that Collabora never confirms", async () => {
    await render();
    await message("App_LoadingStatus", { Status: "Document_Loaded" });
    vi.useFakeTimers();
    const assertion = expect(saveRef.current!()).rejects.toThrow("timed out");
    await act(async () => vi.advanceTimersByTime(30000));
    await assertion;
  });
});
