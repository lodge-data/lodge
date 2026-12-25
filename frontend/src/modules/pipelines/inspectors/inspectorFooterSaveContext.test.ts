import { describe, expect, it, vi } from "vitest";

import {
  latestFooterSave,
  type FooterSaveAction,
} from "./inspectorFooterSaveContext";

function action(save: FooterSaveAction["save"]): FooterSaveAction {
  return {
    id: "agent-instructions",
    label: "Save instructions",
    dirty: true,
    saving: false,
    save,
  };
}

describe("latestFooterSave", () => {
  it("invokes the newest editor save handler after later text edits", async () => {
    const firstEdit = vi.fn();
    const finalEdit = vi.fn();
    let current = action(firstEdit);
    const saveFromFooter = latestFooterSave(() => current);

    current = action(finalEdit);
    await saveFromFooter();

    expect(firstEdit).not.toHaveBeenCalled();
    expect(finalEdit).toHaveBeenCalledOnce();
  });
});
