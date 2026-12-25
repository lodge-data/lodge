import { describe, expect, it } from "vitest";
import { planDrop, planFiles } from "./directoryUpload";

function fileEntry(name: string, contents: string) {
  return {
    name,
    isFile: true,
    isDirectory: false,
    file: (resolve: (file: File) => void) =>
      resolve(new File([contents], name)),
  };
}
function directory(name: string, batches: unknown[][]) {
  return {
    name,
    isFile: false,
    isDirectory: true,
    createReader: () => {
      let cursor = 0;
      return {
        readEntries: (resolve: (entries: unknown[]) => void) =>
          resolve(batches[cursor++] ?? []),
      };
    },
  };
}
function transfer(entries: unknown[]) {
  return entries.map((entry) => ({
    webkitGetAsEntry: () => entry,
  })) as unknown as DataTransferItemList;
}
describe("directory upload fidelity", () => {
  it("reads every directory batch and retains empty nested directories", async () => {
    const entries = directory("Campaign", [
      [fileEntry("one.csv", "one")],
      [
        directory("Empty", [[]]),
        directory("Nested", [[fileEntry("two.txt", "two")]]),
      ],
      [],
    ]);
    const plan = await planDrop(
      transfer([entries]),
      [],
      new AbortController().signal,
    );
    expect(plan.directories).toEqual([
      "Campaign",
      "Campaign/Empty",
      "Campaign/Nested",
    ]);
    expect(plan.files.map((entry) => entry.path)).toEqual([
      "Campaign/one.csv",
      "Campaign/Nested/two.txt",
    ]);
    expect(
      await Promise.all(plan.files.map((entry) => entry.file.text())),
    ).toEqual(["one", "two"]);
  });
  it("retains two selected files with the same name as distinct uploads", () => {
    const plan = planFiles([
      new File(["first"], "report.txt"),
      new File(["second"], "report.txt"),
    ]);
    expect(plan.files).toHaveLength(2);
    expect(new Set(plan.files.map((entry) => entry.key)).size).toBe(2);
  });
  it("preserves relative paths from a folder picker", () => {
    const file = new File(["row"], "report.csv");
    Object.defineProperty(file, "webkitRelativePath", {
      value: "Folder/Child/report.csv",
    });
    expect(planFiles([file]).directories).toEqual(["Folder", "Folder/Child"]);
  });
  it("stops reading more directory batches after cancellation", async () => {
    const controller = new AbortController();
    let reads = 0;
    const root = {
      name: "Root",
      isFile: false,
      isDirectory: true,
      createReader: () => ({
        readEntries: (resolve: (entries: unknown[]) => void) => {
          reads++;
          controller.abort();
          resolve([fileEntry("one.txt", "one")]);
        },
      }),
    };
    await expect(
      planDrop(transfer([root]), [], controller.signal),
    ).rejects.toThrow();
    expect(reads).toBe(1);
  });
});
