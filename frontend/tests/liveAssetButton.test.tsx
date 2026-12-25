import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it, vi } from "vitest";

import type {
  AssetDescriptor,
  AssetLiveAttachment,
} from "@/modules/workspace/api";

vi.mock("@/components/ui/tooltip", () => ({
  Tooltip: ({ children }: { children: React.ReactNode }) => <>{children}</>,
  TooltipContent: ({ children }: { children: React.ReactNode }) => (
    <span data-tooltip="true">{children}</span>
  ),
  TooltipTrigger: ({ children }: { children: React.ReactNode }) => (
    <>{children}</>
  ),
}));

import { LiveAssetButton } from "@/modules/workspace/LiveAssetButton";

function live(
  state: AssetLiveAttachment["state"],
): AssetLiveAttachment {
  return {
    state,
    run_id: "run-1",
    definition_id: "definition-1",
    trigger_id: "trigger-1",
    trigger_key: "market-stream",
    pipeline_name: "Market stream",
    run_status: state === "paused" ? "cancelled" : "running",
    attached_via: "direct_output",
    updated_at: "2026-06-20T14:00:00Z",
  };
}

function asset(state: AssetLiveAttachment["state"]): AssetDescriptor {
  return {
    id: "table-1",
    kind: "datatable",
    name: "Live prices",
    project_id: "project-1",
    tenant_id: "tenant-1",
    created_at: "2026-06-20T14:00:00Z",
    updated_at: "2026-06-20T14:00:00Z",
    archived_at: null,
    last_materialized_at: null,
    staleness: "unknown",
    quality_status: "not_run",
    size_metric: null,
    owner_id: null,
    source_ref: null,
    tags: [],
    thumbnail: null,
    live: live(state),
  };
}

function renderButton(state: AssetLiveAttachment["state"]): string {
  return renderToStaticMarkup(
    <LiveAssetButton asset={asset(state)} onToggle={vi.fn()} />,
  );
}

describe("LiveAssetButton", () => {
  it("shows the current live state immediately in the row control", () => {
    expect(renderButton("running")).toContain(">Live</button>");
    expect(renderButton("paused")).toContain(">Paused</button>");
  });

  it("shows pending states as disabled busy controls", () => {
    const pausing = renderButton("pausing");
    const resuming = renderButton("resuming");

    expect(pausing).toContain("aria-busy=\"true\"");
    expect(pausing).toContain("disabled=\"\"");
    expect(pausing).toContain(">Pausing</button>");
    expect(resuming).toContain("aria-busy=\"true\"");
    expect(resuming).toContain("disabled=\"\"");
    expect(resuming).toContain(">Resuming</button>");
  });

  it("keeps action names specific to the live asset", () => {
    expect(renderButton("running")).toContain(
      "aria-label=\"Pause live: Live prices\"",
    );
    expect(renderButton("paused")).toContain(
      "aria-label=\"Resume live: Live prices\"",
    );
  });
});
