// @vitest-environment jsdom
import { act, useState } from "react";
import { createRoot } from "react-dom/client";
import { afterEach, describe, expect, it } from "vitest";
import { Inspector, SectionShell } from "./ui";
import { SurfaceActivityContext } from "@/components/ui/surface-activity";

(
  globalThis as typeof globalThis & { IS_REACT_ACT_ENVIRONMENT: boolean }
).IS_REACT_ACT_ENVIRONMENT = true;
let cleanup: (() => void) | undefined;
afterEach(() => cleanup?.());

function mount() {
  const host = document.createElement("div");
  document.body.append(host);
  const root = createRoot(host);
  cleanup = () => {
    act(() => root.unmount());
    host.remove();
  };
  function Workbench({ active = true, revision = 0 }) {
    const [open, setOpen] = useState(false);
    return (
      <SurfaceActivityContext value={active}>
        <SectionShell
          inspector={
            open ? (
              <Inspector title="Customer" onClose={() => setOpen(false)}>
                <input aria-label="Name" defaultValue="Draft" />
                <p>Revision {revision}</p>
              </Inspector>
            ) : null
          }
        >
          <button onClick={() => setOpen(true)}>Open customer</button>
        </SectionShell>
      </SurfaceActivityContext>
    );
  }
  const render = (active = true, revision = 0) =>
    act(() => root.render(<Workbench active={active} revision={revision} />));
  render();
  const trigger = host.querySelector("button")!;
  trigger.focus();
  act(() => trigger.click());
  return { host, trigger, render };
}

describe("ontology detail modals", () => {
  it("portals details above the collection, preserves drafts during polling, and closes with Escape", async () => {
    const { host, trigger, render } = mount();
    const dialog = document.body.querySelector('[role="dialog"]')!;
    expect(host.querySelector('[role="dialog"]')).toBeNull();
    expect(dialog.textContent).toContain("Customer");
    expect(dialog.getAttribute("aria-modal")).toBe("true");
    const input = dialog.querySelector("input")!;
    input.value = "Unsaved customer";
    render(true, 1);
    expect(document.body.querySelector('[role="dialog"]')).toBe(dialog);
    expect(input.value).toBe("Unsaved customer");
    expect(dialog.textContent).toContain("Revision 1");
    await act(async () =>
      document.dispatchEvent(
        new KeyboardEvent("keydown", { key: "Escape", bubbles: true }),
      ),
    );
    expect(document.body.querySelector('[role="dialog"]')).toBeNull();
    await act(async () => new Promise((resolve) => setTimeout(resolve, 0)));
    expect(document.activeElement).toBe(trigger);
  });

  it("dismisses through its accessible close control and follows workspace visibility", async () => {
    const { render, trigger } = mount();
    render(false);
    expect(document.body.querySelector('[role="dialog"]')).toBeNull();
    render(true);
    const close = document.body.querySelector<HTMLButtonElement>(
      '[aria-label="Close"]',
    )!;
    await act(async () => close.click());
    expect(document.body.querySelector('[role="dialog"]')).toBeNull();
    await act(async () => new Promise((resolve) => setTimeout(resolve, 0)));
    expect(document.activeElement).toBe(trigger);
  });
});
