import { describe, expect, it, vi } from "vitest";
import { downloadForBuild } from "./appCompilerDownloads";

describe("downloads a build needs", () => {
  it("tries again when the connection drops", async () => {
    const download = vi
      .fn()
      .mockRejectedValueOnce(new TypeError("Failed to fetch"))
      .mockResolvedValue("ready");
    await expect(downloadForBuild("react", download, 0)).resolves.toBe("ready");
    expect(download).toHaveBeenCalledTimes(2);
  });

  it("names what it could not download and says the code is not at fault", async () => {
    const download = vi.fn().mockRejectedValue(new TypeError("Failed to fetch"));
    await expect(downloadForBuild("react", download, 0)).rejects.toThrow(
      /Could not download react\. This is a connection problem/,
    );
    expect(download).toHaveBeenCalledTimes(3);
  });

  it("does not repeat a download that was stopped", async () => {
    const download = vi.fn().mockRejectedValue(new DOMException("stop", "AbortError"));
    await expect(downloadForBuild("react", download, 0)).rejects.toThrow("Could not download react");
    expect(download).toHaveBeenCalledTimes(1);
  });

  it("passes any other failure through unchanged", async () => {
    const failure = new Error("Dependency fetch failed (404): x");
    const download = vi.fn().mockRejectedValue(failure);
    await expect(downloadForBuild("x", download, 0)).rejects.toBe(failure);
    expect(download).toHaveBeenCalledTimes(1);
  });
});
