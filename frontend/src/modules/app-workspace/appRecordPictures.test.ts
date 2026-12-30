// @vitest-environment jsdom
import { beforeAll, describe, expect, it, vi } from "vitest";
import { recordPictureId, showRecordPictures } from "./appRecordPictures";
import { APP_SDK_MODULE_SOURCE, APP_SDK_SHARED_MODULES } from "./appSdkModule";

const ADA = "5687d20b-2d38-4171-a697-12b30b15d3e6";
const BEA = "b0b115e0-1018-493d-a48a-9545a9d79739";
const avatar = (id: string) => `/api/assets/entity/${id}/avatar`;
const load = vi.fn(async (id: string) => (id === ADA ? "blob:ada" : null));
const settle = () => new Promise((resolve) => setTimeout(resolve, 0));

// Patches the element for the whole file, as it does for an app's whole life.
beforeAll(() => showRecordPictures(load));

describe("record pictures in an app", () => {
  it("recognizes only a record's picture", () => {
    expect(recordPictureId(avatar(ADA))).toBe(ADA);
    expect(recordPictureId(`https://app.example${avatar(ADA)}?v=2`)).toBe(ADA);
    expect(recordPictureId("https://other.example/a.jpg")).toBeNull();
    expect(recordPictureId(`/api/assets/file/${ADA}/avatar`)).toBeNull();
    expect(recordPictureId(null)).toBeNull();
  });

  it("loads the picture for both ways of setting an address", async () => {
    const first = document.createElement("img");
    first.setAttribute("src", avatar(ADA));
    expect(first.getAttribute("src")).toBeNull();
    const second = new Image();
    second.src = avatar(ADA);
    await settle();

    expect(first.getAttribute("src")).toBe("blob:ada");
    expect(second.getAttribute("src")).toBe("blob:ada");
    expect(load).toHaveBeenCalledTimes(1);
  });

  it("tells the app when a record has no picture", async () => {
    const image = document.createElement("img");
    const failed = vi.fn();
    image.onerror = failed;
    image.setAttribute("src", avatar(BEA));
    await settle();

    expect(failed).toHaveBeenCalledTimes(1);
    expect(image.getAttribute("src")).toBeNull();
  });

  it("never puts back a picture the app has since replaced or removed", async () => {
    const replaced = document.createElement("img");
    replaced.setAttribute("src", avatar(ADA));
    replaced.setAttribute("src", "data:image/png;base64,AA==");
    const removed = document.createElement("img");
    removed.setAttribute("src", avatar(ADA));
    removed.removeAttribute("src");
    await settle();

    expect(replaced.getAttribute("src")).toBe("data:image/png;base64,AA==");
    expect(removed.getAttribute("src")).toBeNull();
  });

  it("is part of the SDK every app imports", () => {
    expect(APP_SDK_MODULE_SOURCE).toContain(
      "showRecordPictures(getEntityAvatar)",
    );
    expect(APP_SDK_SHARED_MODULES["@lodge/sdk/record-pictures"]).toContain(
      "export function showRecordPictures",
    );
  });
});
