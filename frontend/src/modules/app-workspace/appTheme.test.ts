import { afterEach, describe, expect, it, vi } from "vitest";
import {
  APP_THEME_TOKEN_NAMES,
  captureAppTheme,
  parsePublishedAppTheme,
  pinnedAppTheme,
  publisherDefaultAppearance,
} from "./appTheme";

describe("App Workspace theme snapshot", () => {
  afterEach(() => vi.unstubAllGlobals());

  it("captures only the Lodge semantic tokens and current tone", () => {
    const root = { dataset: { tone: "warm" } } as unknown as HTMLElement;
    vi.stubGlobal("getComputedStyle", () => ({
      getPropertyValue: (name: string) =>
        name === "--background"
          ? "oklch(0.155 0.012 80)"
          : name === "--foreground"
            ? "oklch(0.985 0.002 247.858)"
            : "",
    }));

    const theme = captureAppTheme("dark", root);

    expect(theme).toEqual({
      mode: "dark",
      tone: "warm",
      tokens: {
        "--background": "oklch(0.155 0.012 80)",
        "--foreground": "oklch(0.985 0.002 247.858)",
      },
    });
    expect(APP_THEME_TOKEN_NAMES).toContain("--primary");
    expect(APP_THEME_TOKEN_NAMES).toContain("--chart-5");
  });
});

describe("a publication's default appearance", () => {
  it("is read only from a theme that leaves light or dark to the viewer", () => {
    expect(
      parsePublishedAppTheme({ mode: "system", tone: "warm", default_appearance: "dark" }),
    ).toEqual({ mode: "system", tone: "warm", tokens: {}, default_appearance: "dark" });
    // A pinned theme decides light or dark itself.
    expect(parsePublishedAppTheme({ mode: "light", default_appearance: "dark" })).toEqual({
      mode: "light",
      tone: "neutral",
      tokens: {},
    });
    // Publications from before the default existed, and unknown values, follow the device.
    expect(parsePublishedAppTheme({ mode: "system" })).not.toHaveProperty("default_appearance");
    expect(
      parsePublishedAppTheme({ mode: "system", default_appearance: "sepia" }),
    ).not.toHaveProperty("default_appearance");
  });

  it("names the mode a viewer who has not switched opens in, or null for the device", () => {
    const theme = { mode: "system", tone: "neutral", tokens: {} } as const;
    expect(publisherDefaultAppearance({ ...theme, default_appearance: "dark" })).toBe("dark");
    expect(publisherDefaultAppearance({ ...theme, default_appearance: "light" })).toBe("light");
    expect(publisherDefaultAppearance({ ...theme, default_appearance: "system" })).toBeNull();
    expect(
      publisherDefaultAppearance({ ...theme, mode: "dark", default_appearance: "light" }),
    ).toBeNull();
    expect(publisherDefaultAppearance({ ...theme })).toBeNull();
    expect(publisherDefaultAppearance(null)).toBeNull();
  });

  it("leaves a pinned theme to decide light or dark itself", () => {
    expect(pinnedAppTheme({ mode: "dark", tone: "neutral", tokens: {} })).toEqual({
      mode: "dark",
      tone: "neutral",
      tokens: {},
    });
    expect(
      pinnedAppTheme({ mode: "system", tone: "neutral", tokens: {}, default_appearance: "dark" }),
    ).toBeNull();
  });
});
