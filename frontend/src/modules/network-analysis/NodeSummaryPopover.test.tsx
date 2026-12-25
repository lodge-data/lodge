import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it, vi } from "vitest";

import { NodeSummaryPopover } from "./NodeSummaryPopover";
import { keyboardDragDelta } from "./useNodeSummaryDrag";
import type { GraphNode } from "./types";

vi.mock("@/api/client", () => ({
  // Never settles: these tests assert the synchronous render — the card
  // must be useful from graph-node data alone before any fetch lands.
  apiFetch: vi.fn(() => new Promise(() => {})),
}));

const NODE: GraphNode = {
  id: "22222222-2222-2222-2222-222222222222",
  label: "Seattle/Tacoma International",
  entity_type: "airport",
  mention_count: 34,
  source_document_count: 7,
  metrics: { degree: 12, pagerank: 0.04, betweenness: 0.1, community: 3 },
};

function markup(overrides: Partial<Parameters<typeof NodeSummaryPopover>[0]>) {
  return renderToStaticMarkup(
    <NodeSummaryPopover
      nodeId={NODE.id}
      x={120}
      y={80}
      projectId="11111111-1111-1111-1111-111111111111"
      node={NODE}
      canOpenDetails
      cardOptions={null}
      onOpenDetails={() => {}}
      onClose={() => {}}
      {...overrides}
    />,
  );
}

describe("NodeSummaryPopover drag handle", () => {
  it("makes the header a focusable, labelled drag handle", () => {
    const handle = markup({}).match(
      /<div[^>]*data-testid="node-summary-drag-handle"[^>]*>/,
    )?.[0];
    expect(handle).toBeDefined();
    expect(handle).toContain('tabindex="0"');
    expect(handle).toContain('aria-roledescription="draggable card header"');
    expect(handle).toContain("Move card: drag, or use the arrow keys");
    expect(handle).toContain("cursor-grab");
  });

  it("keeps the close button inside the header, reachable by keyboard", () => {
    const html = markup({});
    const header = html.slice(
      html.indexOf('data-testid="node-summary-drag-handle"'),
    );
    expect(header).toContain('aria-label="Close summary"');
  });
});

describe("keyboardDragDelta", () => {
  it("moves by a step per arrow key and a larger one with Shift", () => {
    expect(keyboardDragDelta("ArrowLeft", false)).toEqual([-16, 0]);
    expect(keyboardDragDelta("ArrowDown", false)).toEqual([0, 16]);
    expect(keyboardDragDelta("ArrowUp", true)).toEqual([0, -64]);
    expect(keyboardDragDelta("ArrowRight", true)).toEqual([64, 0]);
    expect(keyboardDragDelta("Enter", false)).toBeNull();
    expect(keyboardDragDelta("Escape", false)).toBeNull();
  });
});

describe("NodeSummaryPopover", () => {
  it("renders name, type, and stats synchronously from the graph node", () => {
    const html = markup({});
    expect(html).toContain("Seattle/Tacoma International");
    expect(html).toContain("airport");
    expect(html).toContain("12");
    expect(html).toContain("connections");
    expect(html).toContain("34");
    expect(html).toContain("mentions");
    expect(html).toContain("7");
    expect(html).toContain("sources");
    expect(html).toContain("Loading properties");
  });

  it("holds the card at its final height while the detail loads", () => {
    // Three fact rows and the connections block, the curated default's shape:
    // the card must not open small and grow under the cursor as the read
    // lands. The placeholder rows are counted rather than merely present so
    // a shorter skeleton fails here instead of in the operator's hand.
    const html = markup({});
    expect(html).toContain('data-testid="node-summary-skeleton"');
    expect(html.match(/animate-pulse/g)?.length).toBe(
      3 * 2 + 1 + 4 * 2,
    );
  });

  it("leads with what the clicked mark asserts about the entity", () => {
    const html = markup({
      contextRows: ["Here Jan 2010 – Dec 2017", "Here Jan 2026 – present"],
    });
    expect(html).toContain("Here Jan 2010 – Dec 2017");
    expect(html).toContain("Here Jan 2026 – present");
    expect(markup({})).not.toContain("node-summary-context");
  });

  it("puts the brief where the connections list stood when the card asks for it", () => {
    const html = markup({ cardOptions: { default: { brief: { score_property: "cii_score" } } } });
    expect(html).toContain('data-testid="node-summary-brief-skeleton"');
    expect(markup({})).not.toContain("node-summary-brief");
    // Both summary variants allow room for complete names and values.
    expect(html).toContain("w-[26rem]");
    expect(markup({})).toContain("w-[26rem]");
  });

  it("shows the details handoff only when a side panel exists", () => {
    expect(markup({ canOpenDetails: true })).toContain("Open details");
    expect(markup({ canOpenDetails: false })).not.toContain("Open details");
  });

  it("honors card customization available before the fetch", () => {
    const html = markup({
      cardOptions: {
        default: { stats: false },
        by_type: {
          airport: {
            stats: false,
            links: [
              { label: "Airport site", href: "https://example.com/{id}" },
              { label: "Open in app", action: "open_airport" },
            ],
          },
        },
      },
      onCardLink: () => {},
    });
    expect(html).not.toContain("connections");
    expect(html).toContain("Airport site");
    expect(html).toContain(`https://example.com/${NODE.id}`);
    expect(html).toContain("Open in app");
  });

  it("drops action links without a receiver", () => {
    const html = markup({
      cardOptions: {
        default: { links: [{ label: "Open in app", action: "x" }] },
      },
      onCardLink: undefined,
    });
    expect(html).not.toContain("Open in app");
  });

  it("shows the customize pencil only when editable and loaded", () => {
    // canEditCard alone is not enough: the draft seeds from the fetched
    // detail, so the pencil waits for it (SSR never reaches loaded state).
    const html = markup({
      canEditCard: true,
      onSaveTypeCard: async () => {},
    });
    expect(html).not.toContain("node-summary-edit");
    expect(markup({ canEditCard: false })).not.toContain("node-summary-edit");
  });

  it("renders a saved type template when no embed config overrides it", () => {
    const html = markup({
      typeCards: new Map([
        ["airport", { typeId: "t-1", card: { stats: false } }],
      ]),
    });
    expect(html).not.toContain("connections");
  });

  it("renders from the id alone when the node is not in the graph window", () => {
    const html = markup({ node: undefined });
    // Geographic assets selected off a trail have no scene node; the card
    // must still mount (showing the id until the detail fetch names it).
    expect(html).toContain(NODE.id);
    expect(html).toContain("node-summary-popover");
  });

  it("links to the entity page in a new tab, or hands off to an embed host", () => {
    const direct = markup({});
    expect(direct).toContain("Open entity page");
    expect(direct).toContain(
      `href="/projects/11111111-1111-1111-1111-111111111111/entities/${NODE.id}"`,
    );
    expect(direct).toContain('target="_blank"');
    const embedded = markup({ onOpenEntityPage: () => {} });
    expect(embedded).toContain("Open entity page");
    expect(embedded).not.toContain(`/entities/${NODE.id}`);
  });

});
