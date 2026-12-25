import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it, vi } from "vitest";
import { TooltipProvider } from "@/components/ui/tooltip";
import { GeoMarkupToolbar } from "./GeoMarkupToolbar";
import { resolveRegionName } from "./regionName";
import type { GeoAnnotation } from "./annotations/types";
import type { DrawnPolygon } from "./drawing/types";

const ZONE: DrawnPolygon = {
  id: "zone-1",
  name: "North yard",
  geometry: {
    type: "Polygon",
    coordinates: [
      [
        [-89.5, 43],
        [-89, 43],
        [-89, 43.5],
        [-89.5, 43.5],
        [-89.5, 43],
      ],
    ],
  },
  use_as_filter: true,
};

const ANNOTATION: GeoAnnotation = {
  id: "annotation-1",
  kind: "point",
  label: "Blocked entrance",
  description: "Use the north gate.",
  tone: "red",
  geometry: { type: "Point", coordinates: [-89.25, 43.25] },
  created_at: "2026-08-12T12:00:00Z",
};

function markup({
  selected = false,
  regionSelected = false,
  drawing = false,
} = {}) {
  return renderToStaticMarkup(
    <TooltipProvider>
      <GeoMarkupToolbar
        relationships={{ visible: true, onToggle: vi.fn() }}
        trails={{ visible: false, onToggle: vi.fn() }}
        drawing={{
          mode: drawing ? "draw" : "pan",
          onModeChange: vi.fn(),
          zones: [ZONE],
          editingZoneId: regionSelected ? ZONE.id : null,
          onEditZone: vi.fn(),
          onRenameZone: vi.fn(),
          onToggleZone: vi.fn(),
          onSetZoneTone: vi.fn(),
          onDeleteZone: vi.fn(),
          onSelectRegion: vi.fn(),
          pendingZoneId: null,
          draftVertexCount: drawing ? 3 : 0,
          draftInvalid: false,
          canDraw: true,
          error: null,
          onDismissError: vi.fn(),
        }}
        annotation={{
          mode: "pan",
          onModeChange: vi.fn(),
          annotations: [ANNOTATION],
          draftLength: 0,
          onFinishLine: vi.fn(),
          onCancel: vi.fn(),
          onSelect: vi.fn(),
          onClearSelection: vi.fn(),
          selectedId: selected ? ANNOTATION.id : null,
          onUpdate: vi.fn(),
          onAddComment: vi.fn(),
          onRemove: vi.fn(),
        }}
      />
    </TooltipProvider>,
  );
}

describe("GeoMarkupToolbar", () => {
  it("offers one compact direct-manipulation palette", () => {
    const html = markup();
    expect(html).toContain('aria-label="Pan and select map objects"');
    expect(html).toContain('aria-label="Draw region"');
    expect(html).toContain('aria-label="Undo map edit"');
    expect(html).not.toContain("2 marks");
  });

  it("shows operational fields only for selected objects", () => {
    expect(markup()).not.toContain("Use the north gate.");
    const html = markup({ selected: true });
    expect(html).toContain("Comments on Blocked entrance");
    expect(html).not.toContain("Use the north gate.");
    expect(html).not.toContain("North yard");
  });

  it("keeps drawing guidance short and contextual", () => {
    const html = markup({ drawing: true });
    expect(html).toContain("3 corners");
    expect(html).toContain("press Enter to close");
    expect(html).not.toContain("Pan and zoom the map");
  });

  it("offers a compact color palette for the selected region", () => {
    const html = markup({ regionSelected: true });
    expect(html).toContain('aria-label="Region color"');
    expect(html).toContain('aria-label="blue region"');
  });

  it("allows a region name to be cleared while editing and validates on commit", () => {
    expect(resolveRegionName("North yard", "")).toBe("North yard");
    expect(resolveRegionName("North yard", "  South yard  ")).toBe(
      "South yard",
    );
  });
});
