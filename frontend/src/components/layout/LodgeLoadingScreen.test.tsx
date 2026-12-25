import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it, vi } from "vitest";
import { LodgeLoadingScreen } from "./LodgeLoadingScreen";

vi.mock("@/components/BrandedLogo", () => ({
  BrandedLogo: () => <img alt="Lodge" />,
}));

describe("LodgeLoadingScreen", () => {
  it("renders the wordless Mosaic treatment with an accessible label", () => {
    const html = renderToStaticMarkup(
      <LodgeLoadingScreen label="Switching project branch" />,
    );

    expect(html).toContain('aria-label="Switching project branch"');
    expect(html).toContain("lodge-loader-mosaic");
    expect(html).not.toContain(">Switching project branch<");
  });
});
