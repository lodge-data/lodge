import { readFileSync } from "node:fs";
import { describe, expect, it } from "vitest";

import type { GeoSiteModel } from "../geo/useGeoSiteModels";
import {
  chooseDefaultSpatialModel,
  chooseObservedSpatialModel,
} from "./spatialModelSelection";

const WORLD_SOURCE = readFileSync(
  new URL("./SpatialWorldPane.tsx", import.meta.url),
  "utf8",
);
const SUMMARY_SOURCE = readFileSync(
  new URL("./SpatialPlacementSummary.tsx", import.meta.url),
  "utf8",
);
const HEADER_SOURCE = readFileSync(
  new URL("./SpatialPaneHeaderControls.tsx", import.meta.url),
  "utf8",
);
const GRAPH_PANE_SOURCE = readFileSync(
  new URL("../NetworkGraphPane.tsx", import.meta.url),
  "utf8",
);

function model(
  id: string,
  status: GeoSiteModel["status"],
  active = false,
): GeoSiteModel {
  return {
    id,
    project_branch_id: null,
    facility_entity_id: "room",
    source_file_id: `file-${id}`,
    name: id,
    version: 1,
    source_format: "glb",
    status,
    progress: {},
    error: null,
    active,
    root_url: status === "ready" ? `/models/${id}/tileset.json` : null,
    asset_source_model_id: null,
    copyright: null,
  };
}

describe("chooseDefaultSpatialModel", () => {
  it("prefers the active ready model", () => {
    expect(
      chooseDefaultSpatialModel([
        model("ready", "ready"),
        model("active", "ready", true),
      ])?.id,
    ).toBe("active");
  });

  it("never selects an unvalidated model", () => {
    expect(chooseDefaultSpatialModel([model("queued", "queued")])).toBeNull();
  });

  it("prefers an active branch revision over the inherited active Main model", () => {
    const inherited = model("main", "ready", true);
    const revision = {
      ...model("revision", "ready", true),
      project_branch_id: "branch-1",
    };
    expect(chooseDefaultSpatialModel([inherited, revision])?.id).toBe(
      "revision",
    );
  });
});

describe("chooseObservedSpatialModel", () => {
  it("uses the reconstruction's declared immutable asset source", () => {
    const source = model("source", "ready", true);
    const reconstruction = {
      ...model("reconstruction", "ready", true),
      project_branch_id: "branch-1",
      asset_source_model_id: source.id,
    };

    expect(
      chooseObservedSpatialModel([reconstruction, source], reconstruction)?.id,
    ).toBe("source");
  });

  it("falls back to the inherited model with the same facility and file", () => {
    const source = model("source", "ready", true);
    const reconstruction = {
      ...source,
      id: "reconstruction",
      project_branch_id: "branch-1",
      asset_source_model_id: null,
    };

    expect(
      chooseObservedSpatialModel([reconstruction, source], reconstruction)?.id,
    ).toBe("source");
  });
});

describe("spatial pane chrome", () => {
  it("inherits the host visibility contract and stable header slots", () => {
    const spatialCall = GRAPH_PANE_SOURCE.slice(
      GRAPH_PANE_SOURCE.indexOf("<SpatialWorldPane"),
      GRAPH_PANE_SOURCE.indexOf(
        "/>\n          ) : source.kind",
        GRAPH_PANE_SOURCE.indexOf("<SpatialWorldPane"),
      ),
    );

    expect(spatialCall).toContain("visibility={visibility}");
    expect(spatialCall).toContain("headerToolsSlot={headerToolsSlot}");
    expect(spatialCall).toContain("headerSearchSlot={headerSearchSlot}");
    expect(spatialCall).toContain("summaryCard={summaryCard}");
    expect(spatialCall).toContain("onCardLink={onCardLink}");
    expect(spatialCall).toContain("onOpenEntityPage={onOpenEntityPage}");
  });

  it("opens the shared entity summary at a spatial pick point", () => {
    expect(WORLD_SOURCE).toContain("onSelectEntity={selectSpatialEntity}");
    expect(WORLD_SOURCE).toContain("<SpatialPlacementSummary");
    expect(SUMMARY_SOURCE).toContain("<NodeSummaryPopover");
    expect(SUMMARY_SOURCE).toContain("x={summary.x}");
    expect(SUMMARY_SOURCE).toContain("y={summary.y}");
    expect(WORLD_SOURCE).toContain("cardOptions={summaryCard}");
    expect(WORLD_SOURCE).toContain("useSpatialPaneState(");
    expect(WORLD_SOURCE).toContain("selectionHandle");
  });

  it("keeps authoring controls in one non-wrapping header row", () => {
    expect(HEADER_SOURCE).toContain(
      'className="flex min-w-max flex-nowrap items-center gap-1"',
    );
    expect(HEADER_SOURCE).toContain("visibility.canvasTools && toolsSlot");
    expect(HEADER_SOURCE).toContain("visibility.search && searchSlot");
    expect(HEADER_SOURCE).toContain(
      "<SpatialUploadControls\n              compact",
    );
    expect(HEADER_SOURCE).not.toContain("absolute inset-x");
  });

  it("hides every spatial overlay controlled by an embedded app", () => {
    expect(WORLD_SOURCE).toContain("showControls={visibility.canvasTools}");
    expect(WORLD_SOURCE).toContain("<SpatialContextStatus");
    expect(WORLD_SOURCE).toContain("visible={visibility.status !== false}");
    expect(WORLD_SOURCE).toContain("visibility.timeline ?");
    expect(WORLD_SOURCE).toContain("projectId && visibility.inspector");
    expect(WORLD_SOURCE).toContain("selectedModel && visibility.canvasTools");
  });
});
