// @vitest-environment jsdom
import { act } from "react";
import { createRoot, type Root } from "react-dom/client";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { CustomDomainLandingGate } from "./CustomDomainLandingGate";

const loadPublicBranding = vi.fn();
const cachedPublicBranding = vi.fn();

vi.mock("@/hooks/useBranding", () => ({
  cachedPublicBranding: () => cachedPublicBranding(),
  loadPublicBranding: () => loadPublicBranding(),
}));

vi.mock("@/pages/PublicAppPage", () => ({
  PublicAppView: ({ token }: { token?: string }) => (
    <div data-testid="inline-public-app">Public app: {token}</div>
  ),
}));

(globalThis as { IS_REACT_ACT_ENVIRONMENT?: boolean }).IS_REACT_ACT_ENVIRONMENT =
  true;

describe("CustomDomainLandingGate", () => {
  const originalLocation = window.location;
  let replaceSpy: ReturnType<typeof vi.fn>;
  let container: HTMLDivElement;
  let root: Root;

  beforeEach(() => {
    replaceSpy = vi.fn();
    Object.defineProperty(window, "location", {
      configurable: true,
      value: {
        ...originalLocation,
        pathname: "/",
        search: "",
        replace: replaceSpy,
      },
    });
    cachedPublicBranding.mockReset();
    loadPublicBranding.mockReset();
    container = document.createElement("div");
    document.body.appendChild(container);
    root = createRoot(container);
  });

  afterEach(async () => {
    await act(async () => {
      root.unmount();
    });
    container.remove();
    Object.defineProperty(window, "location", {
      configurable: true,
      value: originalLocation,
    });
  });

  it("renders a mapped app inline at / without redirecting to /a/exapp_...", async () => {
    cachedPublicBranding.mockReturnValue(undefined);
    loadPublicBranding.mockResolvedValue({
      landings: [{ path: "/", opens: "app", link: "exapp_basketball" }],
    });

    await act(async () => {
      root.render(
        <CustomDomainLandingGate>
          <div>Signed-in shell</div>
        </CustomDomainLandingGate>,
      );
    });
    await act(async () => {
      await Promise.resolve();
    });

    const node = container.querySelector('[data-testid="inline-public-app"]');
    expect(node?.textContent).toBe("Public app: exapp_basketball");
    expect(replaceSpy).not.toHaveBeenCalled();
    expect(container.textContent).not.toContain("Signed-in shell");
  });

  it("redirects apps_page landings to /apps", async () => {
    cachedPublicBranding.mockReturnValue({
      landings: [{ path: "/", opens: "apps_page", link: null }],
    });

    await act(async () => {
      root.render(
        <CustomDomainLandingGate>
          <div>Signed-in shell</div>
        </CustomDomainLandingGate>,
      );
    });

    expect(replaceSpy).toHaveBeenCalledWith("/apps");
  });

  it("renders signed-in children when no landing matches", async () => {
    cachedPublicBranding.mockReturnValue({ landings: [] });

    await act(async () => {
      root.render(
        <CustomDomainLandingGate>
          <div>Signed-in shell</div>
        </CustomDomainLandingGate>,
      );
    });

    expect(container.textContent).toContain("Signed-in shell");
    expect(replaceSpy).not.toHaveBeenCalled();
  });
});
