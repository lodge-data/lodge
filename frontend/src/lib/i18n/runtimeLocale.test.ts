import { describe, expect, it } from "vitest";
import { resolveRuntimeLocale } from "./runtimeLocale";

const defaults = {
  authenticated: true,
  userLocaleLoaded: true,
  userLocale: null,
  localLocale: null,
  brandingDefaultLocale: null,
  browserLocale: "en",
};

describe("resolveRuntimeLocale", () => {
  it("keeps a Traditional Chinese login selection when the account preference is unset", () => {
    expect(resolveRuntimeLocale({ ...defaults, localLocale: "zh-TW" })).toBe(
      "zh-TW",
    );
  });

  it("keeps a Russian login selection while the account preference loads", () => {
    expect(
      resolveRuntimeLocale({
        ...defaults,
        userLocaleLoaded: false,
        localLocale: "ru",
      }),
    ).toBe("ru");
  });

  it("prefers an explicit authenticated account locale", () => {
    expect(
      resolveRuntimeLocale({
        ...defaults,
        userLocale: "fr",
        localLocale: "zh-TW",
      }),
    ).toBe("fr");
  });

  it("falls back through branding, browser, and English", () => {
    expect(
      resolveRuntimeLocale({ ...defaults, brandingDefaultLocale: "ru" }),
    ).toBe("ru");
    expect(resolveRuntimeLocale(defaults)).toBe("en");
    expect(resolveRuntimeLocale({ ...defaults, browserLocale: null })).toBe(
      "en",
    );
  });
});
