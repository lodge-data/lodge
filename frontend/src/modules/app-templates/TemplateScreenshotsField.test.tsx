// @vitest-environment jsdom
import { act } from "react";
import { createRoot, type Root } from "react-dom/client";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { TemplateScreenshotsField } from "./TemplateScreenshotsField";

const mocks = vi.hoisted(() => ({
  listTemplateScreenshots: vi.fn(),
  addTemplateScreenshot: vi.fn(),
  reorderTemplateScreenshots: vi.fn(),
  removeTemplateScreenshot: vi.fn(),
}));

vi.mock("./api", async (importOriginal) => ({
  ...(await importOriginal<typeof import("./api")>()),
  ...mocks,
}));

const shot = (id: string) => ({ id, content_type: "image/png" });

let host: HTMLDivElement;
let root: Root;

beforeEach(() => {
  Object.assign(globalThis, { IS_REACT_ACT_ENVIRONMENT: true });
  for (const mock of Object.values(mocks)) mock.mockReset();
  host = document.createElement("div");
  document.body.appendChild(host);
  root = createRoot(host);
});

afterEach(async () => {
  await act(async () => root.unmount());
  host.remove();
});

async function render() {
  await act(async () =>
    root.render(
      <TemplateScreenshotsField
        projectId="p1"
        appId="app1"
        name="Pipeline CRM"
        disabled={false}
      />,
    ),
  );
}

function images(): string[] {
  return [...host.querySelectorAll("img")].map(
    (img) => img.getAttribute("src")!,
  );
}

async function click(label: string, index = 0) {
  const buttons = host.querySelectorAll<HTMLButtonElement>(
    `button[aria-label="${label}"]`,
  );
  await act(async () => buttons[index].click());
}

async function pick(files: File[]) {
  const input = host.querySelector<HTMLInputElement>(
    '[data-testid="template-screenshot-input"]',
  )!;
  Object.defineProperty(input, "files", { value: files, configurable: true });
  await act(async () => {
    input.dispatchEvent(new Event("change", { bubbles: true }));
  });
}

function tile(id: string): HTMLElement {
  return host.querySelector<HTMLElement>(`[data-screenshot-id="${id}"]`)!;
}

// jsdom has no DataTransfer or drag geometry: every tile measures zero wide,
// so a pointer at x=1 is over its right half.
async function drag(type: string, target: HTMLElement) {
  const event = new Event(type, { bubbles: true, cancelable: true });
  Object.assign(event, {
    clientX: 1,
    dataTransfer: {
      effectAllowed: "",
      dropEffect: "",
      setData: () => {},
      getData: () => "",
    },
  });
  await act(async () => {
    target.dispatchEvent(event);
  });
}

async function dragOnto(from: string, to: string) {
  await drag("dragstart", tile(from));
  await drag("dragover", tile(to));
}

function image(name: string, bytes = 16): File {
  return new File([new Uint8Array(bytes)], name, { type: "image/png" });
}

describe("TemplateScreenshotsField", () => {
  it("shows the screenshots in order with the first as the cover", async () => {
    mocks.listTemplateScreenshots.mockResolvedValue([shot("a"), shot("b")]);
    await render();
    expect(images()).toEqual([
      "/api/projects/p1/app-template/screenshots/a?app_id=app1",
      "/api/projects/p1/app-template/screenshots/b?app_id=app1",
    ]);
    expect(host.textContent).toContain("Cover");
  });

  it("adds each picked image in order", async () => {
    mocks.listTemplateScreenshots.mockResolvedValue([shot("a")]);
    mocks.addTemplateScreenshot
      .mockResolvedValueOnce(shot("b"))
      .mockResolvedValueOnce(shot("c"));
    await render();
    const files = [image("one.png"), image("two.png")];
    await pick(files);
    expect(mocks.addTemplateScreenshot.mock.calls).toEqual([
      ["p1", files[0], "app1"],
      ["p1", files[1], "app1"],
    ]);
    expect(images().map((src) => src.split("?")[0].split("/").pop())).toEqual([
      "a",
      "b",
      "c",
    ]);
  });

  it("refuses an image over 4 MB or past the limit without uploading", async () => {
    mocks.listTemplateScreenshots.mockResolvedValue(
      ["a", "b", "c", "d", "e"].map(shot),
    );
    await render();
    await pick([image("huge.png", 4 * 1024 * 1024 + 1)]);
    expect(host.textContent).toContain("huge.png is larger than 4 MB");
    await pick([image("one.png"), image("two.png")]);
    expect(host.textContent).toContain("You can add 1 more");
    expect(mocks.addTemplateScreenshot).not.toHaveBeenCalled();
  });

  it("moves and removes screenshots, keeping the server's order", async () => {
    mocks.listTemplateScreenshots.mockResolvedValue([shot("a"), shot("b")]);
    mocks.reorderTemplateScreenshots.mockResolvedValue([shot("b"), shot("a")]);
    await render();
    await click("Move later", 0);
    expect(mocks.reorderTemplateScreenshots).toHaveBeenCalledWith(
      "p1",
      ["b", "a"],
      "app1",
    );
    expect(images().map((src) => src.split("?")[0].split("/").pop())).toEqual([
      "b",
      "a",
    ]);

    mocks.removeTemplateScreenshot.mockResolvedValue(undefined);
    await click("Remove screenshot", 0);
    expect(mocks.removeTemplateScreenshot).toHaveBeenCalledWith(
      "p1",
      "b",
      "app1",
    );
    expect(images().map((src) => src.split("?")[0].split("/").pop())).toEqual([
      "a",
    ]);
  });

  it("keeps the list and shows the refusal when a change fails", async () => {
    mocks.listTemplateScreenshots.mockResolvedValue([shot("a"), shot("b")]);
    mocks.removeTemplateScreenshot.mockRejectedValue(
      new Error("Request failed"),
    );
    await render();
    await click("Remove screenshot", 1);
    expect(images()).toHaveLength(2);
    expect(host.textContent).toContain("Request failed");
  });

  it("drags a screenshot onto another, previews the order and saves it", async () => {
    mocks.listTemplateScreenshots.mockResolvedValue(["a", "b", "c"].map(shot));
    mocks.reorderTemplateScreenshots.mockResolvedValue(
      ["b", "a", "c"].map(shot),
    );
    await render();
    expect(tile("a").getAttribute("draggable")).toBe("true");
    await dragOnto("a", "b");
    expect(images().map((src) => src.split("?")[0].split("/").pop())).toEqual([
      "b",
      "a",
      "c",
    ]);
    expect(mocks.reorderTemplateScreenshots).not.toHaveBeenCalled();
    await drag("drop", tile("b"));
    expect(mocks.reorderTemplateScreenshots).toHaveBeenCalledWith(
      "p1",
      ["b", "a", "c"],
      "app1",
    );
    expect(images().map((src) => src.split("?")[0].split("/").pop())).toEqual([
      "b",
      "a",
      "c",
    ]);
    expect(host.textContent).toContain("Cover");
  });

  it("puts the order back when a drag ends without a drop", async () => {
    mocks.listTemplateScreenshots.mockResolvedValue(["a", "b"].map(shot));
    await render();
    await dragOnto("a", "b");
    await drag("dragend", tile("a"));
    expect(images().map((src) => src.split("?")[0].split("/").pop())).toEqual([
      "a",
      "b",
    ]);
    expect(mocks.reorderTemplateScreenshots).not.toHaveBeenCalled();
  });

  it("restores the old order and shows the refusal when a drop fails to save", async () => {
    mocks.listTemplateScreenshots.mockResolvedValue(["a", "b"].map(shot));
    mocks.reorderTemplateScreenshots.mockRejectedValue(
      new Error("Request failed"),
    );
    await render();
    await dragOnto("a", "b");
    await drag("drop", tile("b"));
    expect(images().map((src) => src.split("?")[0].split("/").pop())).toEqual([
      "a",
      "b",
    ]);
    expect(host.textContent).toContain("Request failed");
  });

  it("does not let a screenshot be dragged while a change saves", async () => {
    mocks.listTemplateScreenshots.mockResolvedValue(["a", "b"].map(shot));
    mocks.removeTemplateScreenshot.mockReturnValue(new Promise(() => {}));
    await render();
    await click("Remove screenshot", 1);
    expect(tile("a").getAttribute("draggable")).toBe("false");
  });
});
