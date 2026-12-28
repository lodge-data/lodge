// @vitest-environment jsdom
import { act } from "react";
import { createRoot, type Root } from "react-dom/client";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { BrandingEffects } from "@/components/layout/BrandingEffects";
import { ThemeProvider, useTheme } from "./ThemeProvider";

const branding = vi.hoisted(() => ({ value: null as Record<string, unknown> | null }));
vi.mock("@/hooks/useBranding", async (original) => ({
  ...(await original<typeof import("@/hooks/useBranding")>()),
  useBranding: () => branding.value,
}));

function Probe() {
  const { theme, setTheme } = useTheme();
  return <button onClick={() => setTheme("light")}>{theme}</button>;
}

let root: Root | null = null;
let host: HTMLElement;
function show() {
  host = document.createElement("div");
  root = createRoot(host);
  act(() =>
    root!.render(
      <ThemeProvider>
        <BrandingEffects />
        <Probe />
      </ThemeProvider>,
    ),
  );
}
function cleanup() {
  act(() => root?.unmount());
  root = null;
}
const button = () => host.querySelector("button")!;
const theme = () => button().textContent;

describe("the organization's default theme", () => {
  beforeEach(() => {
    vi.stubGlobal("IS_REACT_ACT_ENVIRONMENT", true);
    localStorage.clear();
    branding.value = null;
    vi.stubGlobal("matchMedia", () => ({
      matches: false,
      addEventListener: () => undefined,
      removeEventListener: () => undefined,
    }));
  });
  afterEach(() => {
    cleanup();
    vi.unstubAllGlobals();
  });

  it("applies until the person picks a theme, which then wins", () => {
    branding.value = { default_theme: "dark" };
    show();
    expect(theme()).toBe("dark");
    expect(document.documentElement.classList.contains("dark")).toBe(true);

    act(() => button().click());
    expect(theme()).toBe("light");
    cleanup();
    show();
    expect(theme()).toBe("light");
  });

  it("opens in the last known default before branding loads", () => {
    branding.value = { default_theme: "dark" };
    show();
    cleanup();
    branding.value = null;
    show();
    expect(theme()).toBe("dark");
  });

  it("goes back to light when the organization removes its default", () => {
    localStorage.setItem("lodge_default_theme", "dark");
    branding.value = { default_theme: null };
    show();
    expect(theme()).toBe("light");
    expect(localStorage.getItem("lodge_default_theme")).toBeNull();
  });
});
