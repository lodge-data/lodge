// @vitest-environment jsdom
import { act } from "react";
import { describe, expect, it, vi } from "vitest";
import { DensityProvider } from "./density";
import { IconAction } from "./icon-action";
import { click, mount, query } from "./__tests__/mount";

describe("IconAction", () => {
  it("names the button and shows a real tooltip on focus", async () => {
    const { host } = await mount(
      <IconAction label="Share" onClick={() => undefined}>
        <span />
      </IconAction>,
    );
    const button = query<HTMLButtonElement>(host, "button");
    expect(button.getAttribute("aria-label")).toBe("Share");
    expect(button.hasAttribute("title")).toBe(false);
    await act(async () => button.focus());
    expect(document.querySelector('[role="tooltip"]')?.textContent).toBe(
      "Share",
    );
  });

  it("reflects the pressed state", async () => {
    const { host } = await mount(
      <IconAction label="Details" pressed onClick={() => undefined}>
        <span />
      </IconAction>,
    );
    expect(query(host, "button").getAttribute("aria-pressed")).toBe("true");
  });

  it("keeps row actions out of the tab order and away from the row", async () => {
    const onRow = vi.fn();
    const onAction = vi.fn();
    const { host } = await mount(
      <div onClick={onRow}>
        <IconAction label="Star" rowAction onClick={onAction}>
          <span />
        </IconAction>
      </div>,
    );
    const button = query<HTMLButtonElement>(host, "button");
    expect(button.tabIndex).toBe(-1);
    await click(button);
    expect(onAction).toHaveBeenCalledOnce();
    expect(onRow).not.toHaveBeenCalled();
  });

  it("lets ordinary actions bubble", async () => {
    const onRow = vi.fn();
    const { host } = await mount(
      <div onClick={onRow}>
        <IconAction label="Star" onClick={() => undefined}>
          <span />
        </IconAction>
      </div>,
    );
    await click(query(host, "button"));
    expect(onRow).toHaveBeenCalledOnce();
  });

  it("sizes itself from density, and an explicit size wins", async () => {
    const { host } = await mount(
      <DensityProvider density="compact">
        <IconAction label="A" onClick={() => undefined}>
          <span />
        </IconAction>
        <IconAction label="B" size="row" onClick={() => undefined}>
          <span />
        </IconAction>
      </DensityProvider>,
    );
    const [compact, row] = host.querySelectorAll("button");
    expect(compact.className).toContain("size-7");
    expect(row.className).toContain("size-8");
  });

  it("is comfortable on a page and uses the danger tone on request", async () => {
    const { host } = await mount(
      <IconAction label="Remove" tone="danger" onClick={() => undefined}>
        <span />
      </IconAction>,
    );
    const button = query(host, "button");
    expect(button.className).toContain("size-9");
    expect(button.className).toContain("hover:text-destructive");
  });
});
