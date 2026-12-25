// @vitest-environment jsdom
import { describe, expect, it, vi } from "vitest";
import { InlineRename } from "./inline-rename";
import { click, key, mount, query, type } from "./__tests__/mount";

async function startEditing(onSave = vi.fn()) {
  const view = await mount(
    <InlineRename value="Analyst" label="Role name" onSave={onSave} />,
  );
  await click(query(view.host, '[aria-label="Rename Role name"]'));
  const input = query<HTMLInputElement>(view.host, "input");
  return { ...view, input, onSave };
}

describe("InlineRename", () => {
  it("saves the trimmed name on Enter", async () => {
    const { host, input, onSave } = await startEditing();
    await type(input, "  Lead analyst ");
    await key(input, "Enter");
    expect(onSave).toHaveBeenCalledWith("Lead analyst");
    expect(host.querySelector("input")).toBeNull();
  });

  it("cancels on Escape without saving", async () => {
    const { host, input, onSave } = await startEditing();
    await type(input, "Other");
    await key(input, "Escape");
    expect(onSave).not.toHaveBeenCalled();
    expect(host.textContent).toContain("Analyst");
  });

  it("does not save an unchanged or empty name", async () => {
    const { host, input, onSave } = await startEditing();
    await click(query(host, '[aria-label="Save"]'));
    await click(query(host, '[aria-label="Rename Role name"]'));
    await type(query<HTMLInputElement>(host, "input"), "   ");
    await key(query(host, "input"), "Enter");
    expect(onSave).not.toHaveBeenCalled();
    expect(input.isConnected).toBe(false);
  });

  it("offers no edit control when disabled", async () => {
    const { host } = await mount(
      <InlineRename
        value="Analyst"
        label="Role name"
        disabled
        onSave={vi.fn()}
      />,
    );
    expect(host.querySelector("button")).toBeNull();
  });
});
