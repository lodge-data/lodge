import { describe, expect, it, vi } from "vitest";
import { ConfirmAccessChange, type MovePreview } from "./api";
import { confirmedLibraryChange } from "./confirmLibraryChange";

function preview(token: string, leaving = 1, entering = 0): MovePreview {
  return {
    confirmation_token: token,
    item_count: 1,
    access_changed_count: 0,
    message: null,
    leaving_my_files_count: leaving,
    entering_my_files_count: entering,
    destination_name: "Team",
  };
}

describe("confirmedLibraryChange", () => {
  it("asks once and retries with the token for the person's choice", async () => {
    const calls: [string | undefined, boolean | undefined][] = [];
    const apply = vi.fn(async (token?: string, keep?: boolean) => {
      calls.push([token, keep]);
      if (token === (keep ? "kept" : "opened")) return "moved";
      throw new ConfirmAccessChange(preview(keep ? "kept" : "opened"));
    });
    const confirm = vi.fn();
    const confirmMyFiles = vi.fn(async () => ({ keepSharing: true }));
    await expect(
      confirmedLibraryChange(apply, confirm, confirmMyFiles),
    ).resolves.toBe("moved");
    expect(confirmMyFiles).toHaveBeenCalledTimes(1);
    expect(confirm).not.toHaveBeenCalled();
    expect(calls).toEqual([
      [undefined, false],
      [undefined, true],
      ["kept", true],
    ]);
  });

  it("asks again when the server's facts changed after the choice", async () => {
    let attempt = 0;
    const apply = vi.fn(async (token?: string) => {
      attempt += 1;
      if (token === "final") return "moved";
      throw new ConfirmAccessChange(
        attempt === 1 ? preview("first") : preview("final", 2),
      );
    });
    const confirmMyFiles = vi.fn(async () => ({ keepSharing: true }));
    await expect(
      confirmedLibraryChange(apply, vi.fn(), confirmMyFiles),
    ).resolves.toBe("moved");
    expect(confirmMyFiles).toHaveBeenCalledTimes(2);
  });

  it("stops when the person cancels", async () => {
    const apply = vi.fn(async () => {
      throw new ConfirmAccessChange(preview("t", 0, 1));
    });
    await expect(
      confirmedLibraryChange(apply, vi.fn(), async () => null),
    ).resolves.toBeNull();
    expect(apply).toHaveBeenCalledTimes(1);
  });
});
