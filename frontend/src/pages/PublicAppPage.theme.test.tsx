// @vitest-environment jsdom
import { act } from "react";
import { createRoot, type Root } from "react-dom/client";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { PublicAppPage } from "./PublicAppPage";
import { APPEARANCE_STORAGE_KEY } from "./publicAppAppearance";
import type { AppPreviewSessionOptions } from "@/modules/app-workspace/appPreviewSession";
import type { PublishedAppTheme } from "@/modules/app-workspace/appTheme";

const fixtures = vi.hoisted(() => ({
  link: `exapp_${"e".repeat(48)}`,
  attach: vi.fn(),
  open: vi.fn(),
  network: { host: {}, views: () => [], retheme: vi.fn() },
  networkTheme: null as (() => unknown) | null,
}));
vi.mock("react-router-dom", () => ({ useParams: () => ({ token: fixtures.link }) }));
vi.mock("./publicAppSession", async (original) => ({
  ...await original<typeof import("./publicAppSession")>(),
  openPublicApp: fixtures.open,
}));
vi.mock("@/modules/app-workspace/appPreviewSession", () => ({ attachAppPreviewSession: fixtures.attach }));
vi.mock("@/modules/app-workspace/useAppEmbeddedNetworks", () => ({
  useAppEmbeddedNetworks: ({ theme }: { theme: () => unknown }) => {
    fixtures.networkTheme = theme;
    return fixtures.network;
  },
}));

/** A device whose `prefers-color-scheme` can be flipped mid-test. */
function stubDevice(dark: boolean) {
  const listeners = new Set<() => void>();
  const query = {
    get matches() {
      return dark;
    },
    addEventListener: (_: string, listener: () => void) => listeners.add(listener),
    removeEventListener: (_: string, listener: () => void) => listeners.delete(listener),
  };
  vi.stubGlobal("matchMedia", vi.fn(() => query));
  return {
    set(next: boolean) {
      dark = next;
      for (const listener of listeners) listener();
    },
  };
}

function ready(theme: PublishedAppTheme) {
  return {
    status: "ready",
    manifest: {
      name: "Roster", revision: 1,
      bundle: { url: "/b", sha256: "x", integrity: "sha256-x" }, css: "",
      theme,
      routes: [], operation_routes: [],
      access: { mode: "link", sign_in_url: null, embed_origins: [] },
    },
    javascript: "export default null",
  };
}

let root: Root;
let node: HTMLDivElement;
let themeSender: ReturnType<typeof vi.fn<(theme: unknown) => void>>;

async function mount(theme: PublishedAppTheme) {
  fixtures.open.mockResolvedValue(ready(theme));
  themeSender = vi.fn<(theme: unknown) => void>();
  fixtures.attach.mockImplementation((options: AppPreviewSessionOptions) => {
    options.registerThemeSender?.(themeSender);
    return vi.fn();
  });
  node = document.createElement("div");
  document.body.append(node);
  root = createRoot(node);
  await act(async () => root.render(<PublicAppPage />));
  await act(async () => { await new Promise((resolve) => setTimeout(resolve, 0)); });
}

const session = () => fixtures.attach.mock.calls.at(-1)?.[0] as AppPreviewSessionOptions;
const toggle = () => node.querySelector<HTMLButtonElement>('button[aria-label^="Switch to"]');
const documentMode = () =>
  document.documentElement.classList.contains("dark") ? "dark" : "light";

beforeEach(() => {
  vi.stubGlobal("IS_REACT_ACT_ENVIRONMENT", true);
});

afterEach(async () => {
  if (root) await act(async () => root.unmount());
  node?.remove();
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
  vi.clearAllMocks();
  localStorage.clear();
  document.documentElement.className = "";
});

describe("a published app that leaves light or dark to its viewer", () => {
  it("follows the device, then switches live and remembers the choice", async () => {
    stubDevice(true);
    await mount({ mode: "system", tone: "neutral", tokens: {} });

    expect(documentMode()).toBe("dark");
    expect(session().theme()).toMatchObject({ mode: "dark", tone: "neutral" });
    expect(fixtures.networkTheme?.()).toMatchObject({ mode: "dark" });
    expect(toggle()?.getAttribute("aria-label")).toBe("Switch to light mode");

    await act(async () => toggle()?.click());

    expect(documentMode()).toBe("light");
    // The running app and its panes re-theme in place; nothing reattaches.
    expect(themeSender).toHaveBeenLastCalledWith(expect.objectContaining({ mode: "light" }));
    expect(fixtures.network.retheme).toHaveBeenLastCalledWith(expect.objectContaining({ mode: "light" }));
    expect(fixtures.attach).toHaveBeenCalledTimes(1);
    // Frames that connect later read the current mode.
    expect(session().theme()).toMatchObject({ mode: "light" });
    expect(localStorage.getItem(APPEARANCE_STORAGE_KEY)).toBe("light");
    expect(toggle()?.getAttribute("aria-label")).toBe("Switch to dark mode");

    // Switching back to what the device prefers follows the device again.
    await act(async () => toggle()?.click());
    expect(documentMode()).toBe("dark");
    expect(themeSender).toHaveBeenLastCalledWith(expect.objectContaining({ mode: "dark" }));
    expect(localStorage.getItem(APPEARANCE_STORAGE_KEY)).toBeNull();
  });

  it("tracks a device change while the viewer has not chosen", async () => {
    const device = stubDevice(false);
    await mount({ mode: "system", tone: "warm", tokens: {} });
    expect(documentMode()).toBe("light");
    expect(document.documentElement.dataset.tone).toBe("warm");

    await act(async () => device.set(true));

    expect(documentMode()).toBe("dark");
    expect(themeSender).toHaveBeenLastCalledWith(expect.objectContaining({ mode: "dark", tone: "warm" }));
  });

  it("opens in the mode the viewer chose before, over the device's", async () => {
    stubDevice(true);
    localStorage.setItem(APPEARANCE_STORAGE_KEY, "light");
    await mount({ mode: "system", tone: "neutral", tokens: {} });
    expect(documentMode()).toBe("light");
    expect(session().theme()).toMatchObject({ mode: "light" });
  });

  it("still switches when the browser blocks storage", async () => {
    stubDevice(false);
    vi.spyOn(Storage.prototype, "getItem").mockImplementation(() => {
      throw new DOMException("blocked", "SecurityError");
    });
    vi.spyOn(Storage.prototype, "setItem").mockImplementation(() => {
      throw new DOMException("blocked", "SecurityError");
    });
    await mount({ mode: "system", tone: "neutral", tokens: {} });
    expect(documentMode()).toBe("light");

    await act(async () => toggle()?.click());

    expect(documentMode()).toBe("dark");
    expect(themeSender).toHaveBeenLastCalledWith(expect.objectContaining({ mode: "dark" }));
  });
});

describe("a published app pinned to one mode", () => {
  it("keeps the publisher's colors and offers no switch", async () => {
    stubDevice(false);
    const pinned: PublishedAppTheme = {
      mode: "dark",
      tone: "neutral",
      tokens: { "--primary": "oklch(0.72 0.1 80)", "--background": "oklch(0.13 0.01 80)" },
    };
    await mount(pinned);

    expect(documentMode()).toBe("dark");
    expect(session().theme()).toEqual(pinned);
    expect(fixtures.networkTheme?.()).toEqual(pinned);
    expect(toggle()).toBeNull();
  });

  it("ignores a remembered choice and still offers no switch", async () => {
    stubDevice(true);
    localStorage.setItem(APPEARANCE_STORAGE_KEY, "dark");
    await mount({ mode: "light", tone: "neutral", tokens: {} });

    expect(documentMode()).toBe("light");
    expect(session().theme()).toMatchObject({ mode: "light" });
    expect(toggle()).toBeNull();
  });
});

describe("a published app with a default appearance", () => {
  const darkByDefault: PublishedAppTheme = {
    mode: "system",
    tone: "neutral",
    tokens: {},
    default_appearance: "dark",
  };

  it("opens in the publisher's default over the device's", async () => {
    stubDevice(false);
    await mount(darkByDefault);

    expect(documentMode()).toBe("dark");
    expect(session().theme()).toMatchObject({ mode: "dark" });
    expect(toggle()?.getAttribute("aria-label")).toBe("Switch to light mode");
  });

  it("stays in the publisher's default when the device changes", async () => {
    const device = stubDevice(false);
    await mount(darkByDefault);

    await act(async () => device.set(true));
    await act(async () => device.set(false));

    expect(documentMode()).toBe("dark");
  });

  it("lets the viewer switch, remembers it, and forgets it on switching back", async () => {
    stubDevice(false);
    await mount(darkByDefault);

    await act(async () => toggle()?.click());

    expect(documentMode()).toBe("light");
    expect(themeSender).toHaveBeenLastCalledWith(expect.objectContaining({ mode: "light" }));
    expect(localStorage.getItem(APPEARANCE_STORAGE_KEY)).toBe("light");

    // The remembered choice wins on the next visit, over the publisher's default.
    await act(async () => root.unmount());
    node.remove();
    await mount(darkByDefault);
    expect(documentMode()).toBe("light");

    // Switching back to the publisher's default forgets the choice.
    await act(async () => toggle()?.click());
    expect(documentMode()).toBe("dark");
    expect(localStorage.getItem(APPEARANCE_STORAGE_KEY)).toBeNull();
  });

  it("follows the device when the publisher left the default unset", async () => {
    stubDevice(true);
    await mount({ mode: "system", tone: "neutral", tokens: {} });
    expect(documentMode()).toBe("dark");
  });
});

describe("the sign-in page of an app with a default appearance", () => {
  it("opens in the publisher's default and lets the viewer switch", async () => {
    stubDevice(false);
    fixtures.open.mockResolvedValue({
      status: "signed_out",
      reason: "required",
      access: {
        mode: "signed_in",
        sign_in_url: "https://accounts.example/sign-in",
        theme: { mode: "system", tone: "neutral", tokens: {}, default_appearance: "dark" },
      },
    });
    node = document.createElement("div");
    document.body.append(node);
    root = createRoot(node);
    await act(async () => root.render(<PublicAppPage />));
    await act(async () => { await new Promise((resolve) => setTimeout(resolve, 0)); });

    expect(documentMode()).toBe("dark");
    expect(toggle()?.getAttribute("aria-label")).toBe("Switch to light mode");

    await act(async () => toggle()?.click());
    expect(documentMode()).toBe("light");
    expect(localStorage.getItem(APPEARANCE_STORAGE_KEY)).toBe("light");
  });
});

describe("custom browser favicon on a published app", () => {
  it("replaces default icon links while mounted and restores them on unmount", async () => {
    const original = document.createElement("link");
    original.rel = "icon";
    original.href = "/favicon/icon.svg";
    document.head.appendChild(original);

    const favicon = `data:image/png;base64,${btoa("\x89PNG\r\n\x1a\n")}`;
    await mount({ mode: "system", tone: "neutral", tokens: {}, favicon });

    const iconsWhileMounted = Array.from(
      document.head.querySelectorAll<HTMLLinkElement>('link[rel~="icon"]'),
    );
    expect(iconsWhileMounted).toHaveLength(1);
    expect(iconsWhileMounted[0].href).toBe(favicon);

    await act(async () => root.unmount());
    const iconsAfterUnmount = Array.from(
      document.head.querySelectorAll<HTMLLinkElement>('link[rel~="icon"]'),
    );
    expect(iconsAfterUnmount).toHaveLength(1);
    expect(iconsAfterUnmount[0].getAttribute("href")).toBe("/favicon/icon.svg");
    original.remove();
  });
});
