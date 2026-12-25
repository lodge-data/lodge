// @vitest-environment jsdom
import { readFileSync } from "node:fs";
import { resolve } from "node:path";
import { createContext, runInContext } from "node:vm";
import { afterEach, describe, expect, it, vi } from "vitest";

/**
 * The frame half of a live theme change, run from the real bootstrap script:
 * a "theme" message re-themes the running app in place.
 */

// jsdom replaces URL, so the file is found from the frontend root vitest runs in.
const HOST_HTML = readFileSync(
  resolve(process.cwd(), "public/app-preview-host.html"),
  "utf8",
);
const match = HOST_HTML.match(
  /<script id="lodge-app-preview-bootstrap">([\s\S]*?)<\/script>/,
);
if (!match) throw new Error("The preview host has no bootstrap.");
const HOST_SCRIPT = match[1];

function bootFrame() {
  const parent = { postMessage: vi.fn() };
  const listeners = new Map<string, (event: MessageEvent) => void>();
  const port = {
    close: vi.fn(),
    onmessage: null as ((event: MessageEvent) => void) | null,
    postMessage: vi.fn(),
    start: vi.fn(),
  };
  const previewWindow = {
    addEventListener: vi.fn((type: string, listener: (event: MessageEvent) => void) => {
      listeners.set(type, listener);
    }),
    clearInterval: vi.fn(),
    clearTimeout: vi.fn(),
    location: { hash: "#preview-nonce-1234567890" },
    parent,
    removeEventListener: vi.fn(),
    setInterval: vi.fn(() => 17),
    setTimeout: vi.fn(() => 23),
  };
  const context = createContext({
    window: previewWindow,
    document,
    TextDecoder,
    performance: { now: () => 0 },
  });
  runInContext(HOST_SCRIPT, context);
  listeners.get("message")?.({
    data: { nonce: "preview-nonce-1234567890", type: "lodge-app-preview-connect" },
    ports: [port],
    source: parent,
  } as unknown as MessageEvent);
  const send = (data: unknown) =>
    port.onmessage?.({ data } as MessageEvent);
  return { send };
}

const themeStyles = () =>
  [...document.head.querySelectorAll<HTMLStyleElement>("style[data-lodge-app-theme]")];

afterEach(() => {
  document.head.innerHTML = "";
  document.documentElement.className = "";
  document.documentElement.removeAttribute("style");
  delete document.documentElement.dataset.tone;
});

describe("app frame theme", () => {
  it("re-themes in place, keeping the theme ahead of the app's own CSS", () => {
    const { send } = bootFrame();
    send({ type: "theme", theme: { mode: "light", tone: "neutral", tokens: { "--background": "white" } } });
    // The app's CSS lands after the theme, as a run appends it.
    const appCss = document.createElement("style");
    appCss.textContent = ":root { --background: tomato; }";
    document.head.append(appCss);

    send({ type: "theme", theme: { mode: "dark", tone: "warm", tokens: { "--foreground": "white" } } });

    const root = document.documentElement;
    expect(root.classList.contains("dark")).toBe(true);
    expect(root.classList.contains("light")).toBe(false);
    expect(root.dataset.tone).toBe("warm");
    expect(root.style.colorScheme).toBe("dark");
    const [style] = themeStyles();
    expect(themeStyles()).toHaveLength(1);
    expect(style.compareDocumentPosition(appCss) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
    const declarations = (style.sheet?.cssRules[0] as CSSStyleRule).style;
    expect(declarations.getPropertyValue("--foreground")).toBe("white");
    expect(declarations.getPropertyValue("--background")).toBe("");
  });

  it("ignores a theme without a light or dark mode", () => {
    const { send } = bootFrame();
    send({ type: "theme", theme: { mode: "light", tone: "neutral", tokens: {} } });
    send({ type: "theme", theme: { mode: "system", tone: "neutral", tokens: {} } });
    expect(document.documentElement.classList.contains("light")).toBe(true);
    expect(themeStyles()).toHaveLength(1);
  });
});
