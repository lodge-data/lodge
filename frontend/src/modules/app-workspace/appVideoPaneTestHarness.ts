import { transform } from "esbuild-wasm";
import { JSDOM } from "jsdom";
import * as React from "react";
import { afterEach, beforeAll, beforeEach, vi } from "vitest";
import { APP_VIDEO_MODULE_SOURCE } from "./appVideoModule";

// Shared harness for the VideoPane tests. Importing it registers the hooks
// that compile the module and install a DOM.
//
// The module apps import is source text compiled inside their sandbox. Compile
// that exact text here and run it against React and a stub of @lodge/sdk, so
// these tests exercise what an app receives rather than a parallel copy.
//
// esbuild refuses to start inside a jsdom realm, so this file runs under Node
// and installs a DOM only after the module is compiled.
type VideoPaneComponent = React.ForwardRefExoticComponent<Record<string, unknown>>;
type ReactDomClient = typeof import("react-dom/client");
export let VideoPane: VideoPaneComponent;
let createRoot: ReactDomClient["createRoot"];
export let act: typeof React.act;
export const sdk = {
  getMediaUrl: vi.fn(),
  getVideo: vi.fn(),
  getVideoStoryboard: vi.fn(),
  getVideoStoryboardSheet: vi.fn(),
};

beforeAll(async () => {
  const { code } = await transform(APP_VIDEO_MODULE_SOURCE, {
    loader: "tsx",
    format: "cjs",
    target: "es2022",
    jsx: "transform",
  });
  const module = { exports: {} as Record<string, unknown> };
  const requireStub = (id: string) => {
    if (id === "react") return React;
    if (id === "@lodge/sdk") return sdk;
    throw new Error(`unexpected import ${id}`);
  };
  new Function("require", "module", "exports", code)(requireStub, module, module.exports);
  VideoPane = module.exports.VideoPane as VideoPaneComponent;

  const { window } = new JSDOM("<!doctype html><html><body></body></html>", {
    pretendToBeVisual: true,
  });
  for (const name of [
    "window",
    "document",
    "navigator",
    "Node",
    "Element",
    "HTMLElement",
    "HTMLMediaElement",
    "HTMLVideoElement",
    "SVGElement",
    "Event",
    "KeyboardEvent",
    "MouseEvent",
    "getComputedStyle",
    "requestAnimationFrame",
    "cancelAnimationFrame",
  ]) {
    Object.defineProperty(globalThis, name, {
      configurable: true,
      writable: true,
      value: (window as unknown as Record<string, unknown>)[name],
    });
  }
  (globalThis as Record<string, unknown>).IS_REACT_ACT_ENVIRONMENT = true;
  ({ createRoot } = await import("react-dom/client"));
  act = React.act;
});

// jsdom has no media pipeline: give the element just enough state to drive.
class FakeMedia {
  currentTime = 0;
  duration = 120;
  paused = true;
  playbackRate = 1;
  readyState = 1;
  videoWidth = 1280;
  videoHeight = 720;
  error: { code: number } | null = null;
  seeking = false;
}
const media = new WeakMap<HTMLMediaElement, FakeMedia>();
export const state = (element: HTMLMediaElement) => {
  let value = media.get(element);
  if (!value) {
    value = new FakeMedia();
    media.set(element, value);
  }
  return value;
};

beforeEach(() => {
  for (const key of [
    "currentTime",
    "duration",
    "paused",
    "playbackRate",
    "readyState",
    "videoWidth",
    "videoHeight",
    "error",
    "seeking",
  ] as const) {
    Object.defineProperty(key === "videoWidth" || key === "videoHeight" ? HTMLVideoElement.prototype : HTMLMediaElement.prototype, key, {
      configurable: true,
      get(this: HTMLMediaElement) {
        return state(this)[key];
      },
      set(this: HTMLMediaElement, value: never) {
        (state(this) as unknown as Record<string, unknown>)[key] = value;
        if (key === "currentTime") this.dispatchEvent(new Event("seeked"));
      },
    });
  }
  HTMLMediaElement.prototype.play = function play(this: HTMLMediaElement) {
    state(this).paused = false;
    this.dispatchEvent(new Event("play"));
    return Promise.resolve();
  };
  HTMLMediaElement.prototype.pause = function pause(this: HTMLMediaElement) {
    state(this).paused = true;
    this.dispatchEvent(new Event("pause"));
  };
  globalThis.ResizeObserver = class {
    observe() {}
    disconnect() {}
  } as unknown as typeof ResizeObserver;
  sdk.getMediaUrl.mockReset();
  sdk.getVideo.mockReset();
  sdk.getVideoStoryboard.mockReset();
  sdk.getVideoStoryboardSheet.mockReset();
  sdk.getVideoStoryboard.mockResolvedValue({ status: "unavailable" });
  sdk.getMediaUrl.mockResolvedValue({
    url: "http://lodge.test/api/media/m1.token",
    contentType: "video/mp4",
    expiresAt: new Date(Date.now() + 3 * 3600_000).toISOString(),
  });
});

export let root: ReturnType<ReactDomClient["createRoot"]> | null = null;
let host: HTMLDivElement | null = null;
afterEach(() => {
  act(() => root?.unmount());
  host?.remove();
  root = null;
  host = null;
});

export async function render(props: Record<string, unknown>) {
  host = document.createElement("div");
  document.body.append(host);
  root = createRoot(host);
  await act(async () => {
    root!.render(React.createElement(VideoPane, props));
  });
  const video = host.querySelector("video");
  if (video) {
    await act(async () => {
      video.dispatchEvent(new Event("loadedmetadata"));
    });
  }
  return { host, video, pane: host.querySelector("[data-lodge-video-pane]") as HTMLElement };
}

export async function key(pane: HTMLElement, name: string, init: KeyboardEventInit = {}) {
  await act(async () => {
    pane.dispatchEvent(new KeyboardEvent("keydown", { key: name, bubbles: true, ...init }));
  });
}
