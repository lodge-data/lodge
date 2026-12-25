import { describe, expect, it, vi } from "vitest";
import type { NetworkSourceSelection } from "./DatasetSwitcher";
import { applyViewModeCommand, parseViewMode } from "./networkViewModeCommand";

vi.mock("sonner", () => ({ toast: { error: vi.fn() } }));

const MAPPING_ID = "44444444-4444-4444-8444-444444444444";

function graphs(): NetworkSourceSelection[] {
  return [
    { kind: "ontology" },
    { kind: "mapping", id: MAPPING_ID, name: "Funders" },
  ];
}

describe("parseViewMode", () => {
  it("accepts the three known modes", () => {
    expect(parseViewMode("relational")).toBe("relational");
    expect(parseViewMode("geographic")).toBe("geographic");
    expect(parseViewMode("spatial")).toBe("spatial");
    expect(parseViewMode("isometric")).toBeNull();
    expect(parseViewMode(3)).toBeNull();
    expect(parseViewMode(undefined)).toBeNull();
  });
});

describe("applyViewModeCommand", () => {
  it("targets the active pane when no pane_index is given", () => {
    const onSourceChangeAt = vi.fn();
    applyViewModeCommand(
      { view_mode: "geographic" },
      graphs(),
      0,
      onSourceChangeAt,
    );
    expect(onSourceChangeAt).toHaveBeenCalledWith(0, {
      kind: "ontology",
      view: "geographic",
    });
  });

  it("targets pane_index when given", () => {
    const onSourceChangeAt = vi.fn();
    applyViewModeCommand(
      { pane_index: 0, view_mode: "geographic" },
      graphs(),
      1,
      onSourceChangeAt,
    );
    expect(onSourceChangeAt).toHaveBeenCalledWith(0, {
      kind: "ontology",
      view: "geographic",
    });
  });

  it("switches back to relational", () => {
    const onSourceChangeAt = vi.fn();
    applyViewModeCommand(
      { view_mode: "relational" },
      [{ kind: "ontology", view: "geographic" }],
      0,
      onSourceChangeAt,
    );
    expect(onSourceChangeAt).toHaveBeenCalledWith(0, { kind: "ontology" });
  });

  it("refuses a geographic view on a source with no placement", () => {
    const onSourceChangeAt = vi.fn();
    applyViewModeCommand(
      { pane_index: 1, view_mode: "geographic" },
      graphs(),
      0,
      onSourceChangeAt,
    );
    expect(onSourceChangeAt).not.toHaveBeenCalled();
  });

  it("is a no-op when the pane is already in that mode", () => {
    const onSourceChangeAt = vi.fn();
    applyViewModeCommand(
      { view_mode: "relational" },
      graphs(),
      0,
      onSourceChangeAt,
    );
    expect(onSourceChangeAt).not.toHaveBeenCalled();
  });

  it("ignores an out-of-range pane index", () => {
    const onSourceChangeAt = vi.fn();
    for (const pane_index of [-1, 7, 1.5]) {
      applyViewModeCommand(
        { pane_index, view_mode: "geographic" },
        graphs(),
        0,
        onSourceChangeAt,
      );
    }
    expect(onSourceChangeAt).not.toHaveBeenCalled();
  });

  it("defers to the lifecycle step for commands that rewrite the pane", () => {
    // The tool folds view_mode into source_spec for these, so acting
    // here would set the mode on the pane that is about to be
    // replaced and then lose it to the replacement.
    const onSourceChangeAt = vi.fn();
    for (const action of ["add_pane", "set_source"]) {
      applyViewModeCommand(
        { action, view_mode: "geographic" },
        graphs(),
        0,
        onSourceChangeAt,
      );
    }
    applyViewModeCommand(
      { reset_all: true, view_mode: "geographic" },
      graphs(),
      0,
      onSourceChangeAt,
    );
    expect(onSourceChangeAt).not.toHaveBeenCalled();
  });

  it("does nothing when the command carries no view_mode", () => {
    const onSourceChangeAt = vi.fn();
    applyViewModeCommand({ max_nodes: 100 }, graphs(), 0, onSourceChangeAt);
    expect(onSourceChangeAt).not.toHaveBeenCalled();
  });
});
