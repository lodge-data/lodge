import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

const harness = vi.hoisted(() => ({
  pending: null as unknown,
  active: { current: null as unknown },
  cleanup: () => {},
}));
// Exercise real callbacks and promises; browser verification covers React rendering.
vi.mock("react", async (original) => ({
  ...(await original<typeof import("react")>()),
  useState: () => [
    harness.pending,
    (next: unknown) => {
      harness.pending = next;
    },
  ],
  useRef: () => harness.active,
  useCallback: (callback: unknown) => callback,
  useEffect: (effect: () => () => void) => {
    harness.cleanup = effect();
  },
}));
vi.mock("@/lib/i18n", () => ({
  defineSourceText: (text: string) => text,
  useI18n: () => ({ t: (text: string) => text }),
}));
vi.mock("./AddConnectorDialog", () => ({ AddConnectorDialog: () => null }));
import { useContextualConnection } from "./useContextualConnection";

const requirement = {
  connector_type: "gmail",
  actions: ["gmail.send"],
  background: true,
};
function useNotice() {
  const props = useContextualConnection("project-1").dialog!.props;
  return { action: { onClick: props.onConnect }, onDismiss: props.onCancel };
}
beforeEach(() => {
  harness.pending = null;
  harness.active.current = null;
  vi.stubGlobal("window", {
    location: { pathname: "/projects/p", search: "?tab=app" },
  });
});
afterEach(() => {
  harness.cleanup();
  vi.unstubAllGlobals();
});
describe("connection refusal prompt", () => {
  it.each(["gmail", "quickbooks", "salesforce"])(
    "opens the scoped %s wizard only from the action",
    async (connector_type) => {
      const controller = new AbortController();
      const connection = useContextualConnection("project-1");
      const needed = {
        ...requirement,
        connector_type,
        actions: [`${connector_type}.write`],
      };
      const done = vi.fn();
      const result = connection.prompt(needed, controller.signal).then(done);
      expect(harness.pending).toMatchObject({ showPrompt: true });
      expect(done).not.toHaveBeenCalled();
      useNotice().action.onClick();
      const dialog = useContextualConnection("project-1").dialog!;
      expect(dialog.props).toMatchObject({
        initialProjectId: "project-1",
        initialConnectorType: connector_type,
        requiredActions: needed.actions,
        requireBackground: true,
        lockProjectId: true,
        oauthNext: "/projects/p?tab=app",
      });
      dialog.props.onCreated({ id: "chosen-account" });
      await result;
      expect(done).toHaveBeenCalledWith("chosen-account");
    },
  );
  it("closing the wizard restores its action without resuming the operation", async () => {
    const connection = useContextualConnection("p");
    const done = vi.fn();
    const result = connection
      .prompt(requirement, new AbortController().signal)
      .then(done);
    useNotice().action.onClick();
    useContextualConnection("p").dialog!.props.onClose();
    expect(harness.pending).toMatchObject({ showPrompt: true });
    expect(done).not.toHaveBeenCalled();
    useNotice().action.onClick();
    expect(
      useContextualConnection("p").dialog!.props.initialConnectorType,
    ).toBe("gmail");
    harness.cleanup();
    await result;
    expect(done).toHaveBeenCalledWith(null);
  });
  it("dismissal resolves without connecting and stale buttons cannot reopen it", async () => {
    const connection = useContextualConnection("p");
    const result = connection.prompt(requirement, new AbortController().signal);
    const prompt = useNotice();
    prompt.onDismiss();
    expect(await result).toBeNull();
    prompt.action.onClick();
    expect(harness.pending).toBeNull();
  });
  it("aborting an app request removes its prompt and prevents stale navigation", async () => {
    const connection = useContextualConnection("p");
    const controller = new AbortController();
    const result = connection.prompt(requirement, controller.signal);
    const prompt = useNotice();
    controller.abort();
    expect(await result).toBeNull();
    prompt.action.onClick();
    expect(harness.pending).toBeNull();
  });
  it("project cleanup settles the waiting action", async () => {
    const connection = useContextualConnection("p");
    const result = connection.prompt(requirement, new AbortController().signal);
    harness.cleanup();
    expect(await result).toBeNull();
  });
  it("explicit setup opens directly and concurrent requests cannot replace the account requirement", async () => {
    const connection = useContextualConnection("p");
    const result = connection.request(
      requirement,
      new AbortController().signal,
    );
    expect(harness.pending).not.toBeNull();
    expect(harness.pending).toMatchObject({ showPrompt: false });
    expect(
      await connection.prompt(
        { ...requirement, connector_type: "quickbooks" },
        new AbortController().signal,
      ),
    ).toBeNull();
    useContextualConnection("p").dialog!.props.onClose();
    expect(await result).toBeNull();
  });
});
