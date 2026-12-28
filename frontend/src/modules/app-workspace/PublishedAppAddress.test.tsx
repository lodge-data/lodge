// @vitest-environment jsdom
import { act } from "react";
import { createRoot, type Root } from "react-dom/client";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { PublishedAppAddress } from "./PublishedAppAddress";
import type { PublicAppPublication } from "./appPublication";

const updatePublicAppSubdomain = vi.fn();
const renameAsset = vi.fn();

vi.mock("./appPublication", () => ({
  updatePublicAppSubdomain: (...args: unknown[]) =>
    updatePublicAppSubdomain(...args),
}));

vi.mock("@/modules/asset-info/api", () => ({
  renameAsset: (...args: unknown[]) => renameAsset(...args),
}));

vi.mock("sonner", () => ({
  toast: { success: vi.fn(), error: vi.fn() },
}));

(globalThis as { IS_REACT_ACT_ENVIRONMENT?: boolean }).IS_REACT_ACT_ENVIRONMENT =
  true;

const basePublication: PublicAppPublication = {
  id: "pub-1",
  revision: 3,
  published_at: "2026-12-28T00:00:00Z",
  published_by: "user-1",
  token: "exapp_abc",
  sources: [],
  viewer_source_project_ids: [],
  evidence_documents: [],
  theme_mode: "system",
  default_appearance: "system",
  logo: null,
  badge_shown: true,
  subdomain_slug: null,
  subdomain_url: null,
  subdomain_base: "lodge.ac",
};

function setInputValue(input: HTMLInputElement, value: string) {
  const setter = Object.getOwnPropertyDescriptor(
    HTMLInputElement.prototype,
    "value",
  )?.set;
  setter?.call(input, value);
  input.dispatchEvent(new Event("input", { bubbles: true }));
}

describe("PublishedAppAddress", () => {
  let container: HTMLDivElement;
  let root: Root;

  beforeEach(() => {
    updatePublicAppSubdomain.mockReset();
    renameAsset.mockReset();
    container = document.createElement("div");
    document.body.appendChild(container);
    root = createRoot(container);
  });

  afterEach(async () => {
    await act(async () => {
      root.unmount();
    });
    container.remove();
  });

  it("renames the app and saves a self-serve subdomain", async () => {
    renameAsset.mockResolvedValue({
      kind: "app_workspace",
      id: "ws-1",
      name: "Wisconsin Basketball",
      old_name: "Untitled",
      renamed: true,
    });
    updatePublicAppSubdomain.mockResolvedValue({
      can_manage: true,
      publication: {
        ...basePublication,
        subdomain_slug: "basketball",
        subdomain_url: "https://basketball.lodge.ac",
      },
    });
    const onSaved = vi.fn();
    const onRenamed = vi.fn();

    await act(async () => {
      root.render(
        <PublishedAppAddress
          workspaceId="ws-1"
          appName="Untitled"
          publication={basePublication}
          disabled={false}
          onSaved={onSaved}
          onRenamed={onRenamed}
        />,
      );
    });

    const inputs = container.querySelectorAll("input");
    const saveButtons = Array.from(container.querySelectorAll("button")).filter(
      (b) => b.textContent?.trim() === "Save",
    );

    await act(async () => {
      setInputValue(inputs[0], "Wisconsin Basketball");
    });
    await act(async () => {
      saveButtons[0].click();
    });

    expect(renameAsset).toHaveBeenCalledWith(
      "app_workspace",
      "ws-1",
      "Wisconsin Basketball",
    );
    expect(onRenamed).toHaveBeenCalledTimes(1);

    await act(async () => {
      setInputValue(inputs[1], "Basketball");
    });
    await act(async () => {
      saveButtons[1].click();
    });

    expect(updatePublicAppSubdomain).toHaveBeenCalledWith("ws-1", "basketball");
    expect(onSaved).toHaveBeenCalledTimes(1);
  });

  it("validates malformed slugs before calling the server", async () => {
    await act(async () => {
      root.render(
        <PublishedAppAddress
          workspaceId="ws-1"
          appName="Tempo"
          publication={basePublication}
          disabled={false}
          onSaved={vi.fn()}
        />,
      );
    });

    const inputs = container.querySelectorAll("input");
    const saveButtons = Array.from(container.querySelectorAll("button")).filter(
      (b) => b.textContent?.trim() === "Save",
    );

    await act(async () => {
      setInputValue(inputs[1], "-invalid-");
    });
    await act(async () => {
      saveButtons[1].click();
    });

    expect(container.querySelector('[role="alert"]')).not.toBeNull();
    expect(updatePublicAppSubdomain).not.toHaveBeenCalled();
  });

  it("clears an existing subdomain", async () => {
    updatePublicAppSubdomain.mockResolvedValue({
      can_manage: true,
      publication: {
        ...basePublication,
        subdomain_slug: null,
        subdomain_url: null,
      },
    });
    const onSaved = vi.fn();

    await act(async () => {
      root.render(
        <PublishedAppAddress
          workspaceId="ws-1"
          appName="Tempo"
          publication={{
            ...basePublication,
            subdomain_slug: "basketball",
            subdomain_url: "https://basketball.lodge.ac",
          }}
          disabled={false}
          onSaved={onSaved}
        />,
      );
    });

    const clearBtn = Array.from(container.querySelectorAll("button")).find(
      (b) => b.textContent?.trim() === "Clear",
    );
    await act(async () => {
      clearBtn?.click();
    });

    expect(updatePublicAppSubdomain).toHaveBeenCalledWith("ws-1", null);
    expect(onSaved).toHaveBeenCalledTimes(1);
  });

  it("suggests a slug from the app name and links to custom domains for admins", async () => {
    await act(async () => {
      root.render(
        <PublishedAppAddress
          workspaceId="ws-1"
          appName="Basketball Tempo Study"
          publication={basePublication}
          canManageCustomDomains={true}
          disabled={false}
          onSaved={vi.fn()}
        />,
      );
    });

    const customLink = container.querySelector<HTMLAnchorElement>(
      'a[href="/admin/custom-domains"]',
    );
    expect(customLink?.textContent).toContain("Use your own domain");

    const suggestionBtn = Array.from(container.querySelectorAll("button")).find(
      (b) => b.textContent?.trim() === "basketball-tempo-study.lodge.ac",
    );
    expect(suggestionBtn).toBeDefined();

    await act(async () => {
      suggestionBtn!.click();
    });

    const inputs = container.querySelectorAll("input");
    expect(inputs[1].value).toBe("basketball-tempo-study");
  });
});
