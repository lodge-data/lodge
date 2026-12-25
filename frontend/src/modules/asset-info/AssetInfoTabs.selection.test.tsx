// @vitest-environment jsdom
import { act, useState } from "react";
import { createRoot } from "react-dom/client";
import { expect, it, vi } from "vitest";
import { AssetInfoTabs } from "./AssetInfoTabs";

it("keeps the selected profile tab when its panels remount after a save", async () => {
  const el = document.createElement("div"); document.body.append(el);
  const root = createRoot(el);
  const previous = Object.getOwnPropertyDescriptor(HTMLElement.prototype, "scrollIntoView");
  Object.defineProperty(HTMLElement.prototype, "scrollIntoView", { configurable: true, value: vi.fn() });
  Object.assign(globalThis, { IS_REACT_ACT_ENVIRONMENT: true });
  function Profile({ loading }: { loading: boolean }) {
    const [tab, setTab] = useState<string>();
    return loading ? null : <AssetInfoTabs label="Entity" selectedId={tab} onSelect={setTab}
      tabs={[{ id: "timeline", label: "Timeline", content: "Timeline content" },
        { id: "properties", label: "Profile values", content: "Dated values" }]} />;
  }
  try {
    await act(async () => root.render(<Profile loading={false} />));
    const tab = Array.from(el.querySelectorAll<HTMLButtonElement>('[role="tab"]')).find((node) => node.textContent === "Profile values")!;
    await act(async () => tab.click());
    await act(async () => root.render(<Profile loading />));
    await act(async () => root.render(<Profile loading={false} />));
    expect(el.querySelector('[role="tab"][aria-selected="true"]')?.textContent).toBe("Profile values");
    expect(el.querySelector('[role="tabpanel"]')?.textContent).toBe("Dated values");
  } finally {
    await act(async () => root.unmount()); el.remove();
    if (previous) Object.defineProperty(HTMLElement.prototype, "scrollIntoView", previous);
    else Reflect.deleteProperty(HTMLElement.prototype, "scrollIntoView");
    Object.assign(globalThis, { IS_REACT_ACT_ENVIRONMENT: false });
  }
});
