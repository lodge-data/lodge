// @vitest-environment jsdom
import { act } from "react";
import { createRoot } from "react-dom/client";
import { afterEach, describe, expect, it, vi } from "vitest";

import { apiFetch } from "@/api/client";
import { TooltipProvider } from "@/components/ui/tooltip";
import type { TabularOntologyMapping } from "./api";
import { MappingRefreshPauseControl } from "./MappingRefreshPauseControl";

vi.mock("@/api/client", () => ({ apiFetch: vi.fn() }));
vi.mock("sonner", () => ({ toast: { success: vi.fn(), error: vi.fn() } }));

function mapping(
  patch: Partial<TabularOntologyMapping> = {},
): TabularOntologyMapping {
  return {
    id: "6f1c2f0e-0000-4000-8000-0000000000aa",
    project_id: "p",
    datatable_id: "t",
    proposal_id: null,
    version: 3,
    status: "active",
    name: "Purchase orders",
    schema_fingerprint: "f",
    mapping_config: {},
    approved_at: "2026-11-10T00:00:00Z",
    created_at: "2026-11-10T00:00:00Z",
    updated_at: "2026-11-10T00:00:00Z",
    automatic_refresh_paused_at: null,
    ...patch,
  };
}

async function render(node: React.ReactNode) {
  Object.assign(globalThis, { IS_REACT_ACT_ENVIRONMENT: true });
  const host = document.createElement("div");
  document.body.append(host);
  const root = createRoot(host);
  await act(async () => root.render(<TooltipProvider>{node}</TooltipProvider>));
  return {
    host,
    async unmount() {
      await act(async () => root.unmount());
      host.remove();
    },
  };
}

function toggle(host: HTMLElement): HTMLButtonElement {
  const button = host.querySelector<HTMLButtonElement>(
    '[data-testid="mapping-refresh-pause-toggle"]',
  );
  if (!button) throw new Error("pause toggle not rendered");
  return button;
}

afterEach(() => vi.mocked(apiFetch).mockReset());

describe("pausing a mapping's automatic runs", () => {
  it("pauses an active mapping and reloads the list", async () => {
    vi.mocked(apiFetch).mockResolvedValue(mapping());
    const onReload = vi.fn(async () => undefined);
    const onError = vi.fn();
    const view = await render(
      <MappingRefreshPauseControl
        mapping={mapping()}
        disabled={false}
        onReload={onReload}
        onError={onError}
      />,
    );
    expect(toggle(view.host).textContent).toContain("Pause automatic runs");
    await act(async () => toggle(view.host).click());
    expect(apiFetch).toHaveBeenCalledExactlyOnceWith(
      "/ontology/tabular/mappings/6f1c2f0e-0000-4000-8000-0000000000aa/pause",
      { method: "POST" },
    );
    expect(onReload).toHaveBeenCalledOnce();
    expect(onError).not.toHaveBeenCalled();
    await view.unmount();
  });

  it("resumes a paused mapping", async () => {
    const paused = mapping({
      automatic_refresh_paused_at: "2026-11-10T01:00:00Z",
    });
    vi.mocked(apiFetch).mockResolvedValue(mapping());
    const view = await render(
      <MappingRefreshPauseControl
        mapping={paused}
        disabled={false}
        onReload={async () => undefined}
        onError={vi.fn()}
      />,
    );
    expect(toggle(view.host).textContent).toContain("Resume automatic runs");
    await act(async () => toggle(view.host).click());
    expect(apiFetch).toHaveBeenCalledExactlyOnceWith(
      "/ontology/tabular/mappings/6f1c2f0e-0000-4000-8000-0000000000aa/resume",
      { method: "POST" },
    );
    await view.unmount();
  });

  it("reports a refused request instead of reloading", async () => {
    vi.mocked(apiFetch).mockRejectedValue(new Error("Mapping is retired"));
    const onReload = vi.fn(async () => undefined);
    const onError = vi.fn();
    const view = await render(
      <MappingRefreshPauseControl
        mapping={mapping()}
        disabled={false}
        onReload={onReload}
        onError={onError}
      />,
    );
    await act(async () => toggle(view.host).click());
    expect(onError).toHaveBeenCalledExactlyOnceWith("Mapping is retired");
    expect(onReload).not.toHaveBeenCalled();
    expect(toggle(view.host).disabled).toBe(false);
    await view.unmount();
  });

  it("renders nothing for a mapping that no longer runs", async () => {
    const view = await render(
      <MappingRefreshPauseControl
        mapping={mapping({ status: "retired" })}
        disabled={false}
        onReload={async () => undefined}
        onError={vi.fn()}
      />,
    );
    expect(
      view.host.querySelector('[data-testid="mapping-refresh-pause-toggle"]'),
    ).toBeNull();
    await view.unmount();
  });
});
