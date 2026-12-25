import { describe, expect, it } from "vitest";
import { MAX_LOGO_BYTES, logoFollowsText, parseAppLogo } from "./appLogo";

const svg = (markup: string) => `data:image/svg+xml;base64,${btoa(markup)}`;
const png = `data:image/png;base64,${btoa("\x89PNG\r\n\x1a\n")}`;

describe("a publication's sign-in logo", () => {
  it("is read only as an inline image that loads nothing", () => {
    expect(parseAppLogo(png)).toBe(png);
    for (const unsafe of [
      "https://cdn.example/logo.png",
      "data:text/html;base64,PHNjcmlwdD4=",
      "data:image/gif;base64,R0lGODlh",
      'data:image/svg+xml;base64,PHN2Zz4=") ; background: url(https://evil.example',
      "data:image/svg+xml,<svg onload=alert(1)>",
      42,
      null,
    ]) {
      expect(parseAppLogo(unsafe)).toBeUndefined();
    }
  });

  it("accepts the largest logo the server stores and nothing longer", () => {
    const largest = `data:image/svg+xml;base64,${"A".repeat(Math.ceil(MAX_LOGO_BYTES / 3) * 4)}`;

    expect(parseAppLogo(largest)).toBe(largest);
    expect(parseAppLogo(`${largest}AAAA`)).toBeUndefined();
  });

  it("follows the text color only when it is a single-color SVG", () => {
    expect(logoFollowsText(svg('<svg><path fill="currentColor"/><path/></svg>'))).toBe(true);
    expect(logoFollowsText(svg('<svg><path fill="#000"/><path stroke="none"/></svg>'))).toBe(true);
    expect(logoFollowsText(svg('<svg><path fill="#e11d48"/></svg>'))).toBe(false);
    expect(logoFollowsText(svg('<svg><stop stop-color="red"/></svg>'))).toBe(false);
    expect(logoFollowsText(png)).toBe(false);
    expect(logoFollowsText("data:image/svg+xml;base64,%%%")).toBe(false);
  });
});
