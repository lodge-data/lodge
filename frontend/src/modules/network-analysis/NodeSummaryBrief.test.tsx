import { useNodeSummaryBriefRead } from "./useNodeSummaryBriefRead";
import { apiFetch } from "@/api/client";
import { entityRead, forgetEntityReads } from "./entityReadCache";
import { networkEntityBriefPath } from "./entityDetailPaths";
import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it, vi } from "vitest";

import { NodeSummaryBrief, NodeSummaryBriefBody } from "./NodeSummaryBrief";
import type { EntityBrief } from "./entity-types";

vi.mock("@/api/client", () => ({
  apiFetch: vi.fn(() => new Promise(() => {})),
}));

const BRIEF: EntityBrief = {
  id: "e1",
  entity_type: "route_chokepoint",
  canonical_name: "Bohai Strait",
  as_of: "2026-09-18T19:40:00+00:00",
  score: {
    value: 44.8,
    band: "elevated",
    components: [
      { key: "linked_score", property: "cii_score", value: 29.5, source: "China", readings: 1, weight: 0.5, contribution: 14.8 },
      { key: "active_links", value: 2, weight: 15, contribution: 30 },
    ],
  },
  learned_scores: [{ property: "risk_score", value: 0.71 }],
  relationships: [
    {
      relationship_type: "chokepoint_carries_commodity",
      direction: "outgoing",
      total: 8,
      entities: [
        { id: "c1", name: "Wheat", entity_type: "commodity", glance: { change_pct: 2.793 } },
        { id: "c2", name: "Copper", entity_type: "commodity", glance: { change_pct: -1.03 } },
      ],
    },
    { relationship_type: "chokepoint_borders_country", direction: "outgoing", total: 1, entities: [{ id: "k1", name: "China", entity_type: "country" }] },
    { relationship_type: "hazard_threatens_chokepoint", direction: "incoming", total: 2, entities: [{ id: "h1", name: "Typhoon Ragasa", entity_type: "natural_hazard" }] },
    { relationship_type: "asset_near_chokepoint", direction: "incoming", total: 4, entities: [] },
  ],
  relationships_total: 15,
  activity: {
    active: [
      { id: "h1", name: "Typhoon Ragasa", entity_type: "natural_hazard", relationship_type: "hazard_threatens_chokepoint", direction: "incoming", starts: "2026-09-17T00:00:00+00:00", ends: "2026-09-20T00:00:00+00:00" },
    ],
    recent_count: 1,
  },
  signals: [
    { id: "n1", name: "China tightens Bohai shipping lanes", entity_type: "news_item", at: "2026-09-18T09:12:00+00:00", matched: "Bohai Strait" },
  ],
  signal_days: 7,
  timed_types: ["natural_hazard", "news_item"],
};

it("shows the completed refresh timestamp beside prepared context", () => {
  const html = renderToStaticMarkup(<NodeSummaryBriefBody brief={{...BRIEF, completed_refresh: true}} />);
  expect(html).toContain('data-testid="node-summary-brief-refreshed"');
  expect(html).toContain(`dateTime="${BRIEF.as_of}"`);
  const live = renderToStaticMarkup(<NodeSummaryBriefBody brief={BRIEF} />);
  expect(live).not.toContain('data-testid="node-summary-brief-refreshed"');
});

describe("NodeSummaryBriefBody", () => {
  it("reads the score, the groups, what is active and the latest signal", () => {
    const html = renderToStaticMarkup(<NodeSummaryBriefBody brief={BRIEF} />);
    expect(html).toContain("44.8");
    expect(html).toContain("Elevated");
    expect(html).toContain("Linked score 29.5");
    expect(html).toContain("Wheat");
    expect(html).toContain("+6 more");
    expect(html).toContain("1 more kinds of connection");
    expect(html).toContain("Typhoon Ragasa");
    expect(html).toContain("until");
    expect(html).toContain("China tightens Bohai shipping lanes");
    expect(html).toContain("risk score");
    expect(html).toContain("0.71");
  });

  it("draws a week of recorded scores and the change across it, never from one point", () => {
    const trend = {
      property: "brief_score",
      days: 7,
      points: [
        { at: "2026-09-12T00:00:00+00:00", value: 30 },
        { at: "2026-09-15T00:00:00+00:00", value: 38 },
        { at: "2026-09-18T00:00:00+00:00", value: 44.8 },
      ],
      delta: 14.8,
    };
    const html = renderToStaticMarkup(<NodeSummaryBriefBody brief={{ ...BRIEF, trend }} />);
    expect(html).toContain('data-testid="node-summary-brief-trend"');
    expect(html).toContain("+14.8");
    expect(html).toContain('data-testid="trend-chart"');
    expect(html).toContain("<path d=\"M0,");
    expect(html).toContain("linearGradient");
    const single = { ...trend, points: trend.points.slice(0, 1), delta: null };
    expect(renderToStaticMarkup(<NodeSummaryBriefBody brief={{ ...BRIEF, trend: single }} />)).not.toContain(
      "node-summary-brief-trend",
    );
    const falling = { ...trend, delta: -6 };
    expect(renderToStaticMarkup(<NodeSummaryBriefBody brief={{ ...BRIEF, trend: falling }} />)).toContain("−6");
  });

  it("counts the whole window when more signals fell in it than it shows", () => {
    const html = renderToStaticMarkup(
      <NodeSummaryBriefBody brief={{ ...BRIEF, signal_total: 231, signal_source: "text_mention" }} />,
    );
    expect(html).toContain("231 in the last 7 days");
    expect(renderToStaticMarkup(<NodeSummaryBriefBody brief={BRIEF} />)).toContain("Last 7 days");
  });

  it("shows each connected entity with the numbers the card asked for", () => {
    const html = renderToStaticMarkup(<NodeSummaryBriefBody brief={BRIEF} />);
    expect(html.match(/data-testid="node-summary-brief-glance"/g)?.length).toBe(2);
    expect(html).toContain("+2.79");
    expect(html).toContain("-1.03");
    expect(html).toContain("change % 2.79");
  });

  it("says why there is no score instead of showing a calm zero", () => {
    const html = renderToStaticMarkup(
      <NodeSummaryBriefBody brief={{ ...BRIEF, score: null, learned_scores: [], activity: { active: [], recent_count: 0 }, signals: [] }} />,
    );
    expect(html).toContain("No score");
    expect(html).not.toContain("0 ·");
    expect(html).toContain("Nothing active around it");
    expect(html).toContain("Nothing reported");
  });

  it("tells the operator when nothing can be active because no type is timed", () => {
    const html = renderToStaticMarkup(
      <NodeSummaryBriefBody brief={{ ...BRIEF, activity: { active: [], recent_count: 0 }, timed_types: [] }} />,
    );
    expect(html).toContain("No timed types declared");
  });

  it("navigates from a named entity when a handler is given", () => {
    const html = renderToStaticMarkup(<NodeSummaryBriefBody brief={BRIEF} onNavigate={() => {}} />);
    expect(html.match(/<button/g)?.length).toBeGreaterThanOrEqual(5);
    expect(renderToStaticMarkup(<NodeSummaryBriefBody brief={BRIEF} />)).not.toContain("<button");
  });
});

describe("NodeSummaryBrief", () => {
  it("holds its final shape while the read is in flight", () => {
    const html = renderToStaticMarkup(
      <NodeSummaryBrief state={{status:"loading"}} />,
    );
    expect(html).toContain('data-testid="node-summary-brief-skeleton"');
    // Score line (2) + three sections of (1 heading + 3 rows × 2).
    expect(html.match(/animate-pulse/g)?.length).toBe(2 + 3 * (1 + 3 * 2));
  });
});

describe("NodeSummaryBriefBody nearby", () => {
  it("names what is active within reach with its distance, and the count of the whole radius", () => {
    const brief = {
      ...BRIEF,
      nearby: {
        radius_km: 300,
        available: true,
        total: 3,
        active: [{ id: "n1", name: "Dust storm", entity_type: "weather_alert", km: 61.4, ends: null }],
      },
    };
    const html = renderToStaticMarkup(<NodeSummaryBriefBody brief={brief} />);
    expect(html).toContain("3 active within 300 km");
    expect(html).toContain("Dust storm");
    expect(html).toContain("61 km");
  });

  it("hides the section where the database cannot measure distance", () => {
    const brief = { ...BRIEF, nearby: { radius_km: 300, available: false, total: 0, active: [] } };
    const html = renderToStaticMarkup(<NodeSummaryBriefBody brief={brief} />);
    expect(html).not.toContain("node-summary-brief-nearby");
  });
});

describe("NodeSummaryBriefBody breakdown", () => {
  it("draws the score as a bar with one segment per part and names each part's share", () => {
    const html = renderToStaticMarkup(<NodeSummaryBriefBody brief={BRIEF} />);
    expect(html).toContain('data-testid="node-summary-brief-breakdown"');
    for (const part of BRIEF.score!.components) {
      expect(html).toContain(`width:${Math.max(1, Math.min(100, part.contribution))}%`);
      expect(html).toContain(`+${part.contribution}`);
    }
  });
});

describe("NodeSummaryBriefBody surroundings", () => {
  it("says what is going on around a neighbour, in counts", () => {
    const brief = {
      ...BRIEF,
      relationships: [
        {
          relationship_type: "instrument_tracks_commodity",
          direction: "outgoing",
          total: 1,
          entities: [{ id: "w1", name: "Wheat", entity_type: "commodity", active_count: 3, mention_count: 12 }],
        },
      ],
    };
    const html = renderToStaticMarkup(<NodeSummaryBriefBody brief={brief} />);
    expect(html).toContain('data-testid="node-summary-brief-surroundings"');
    expect(html).toContain("3 active · 12 news");
  });
});


describe("prepared full brief", () => {
  it("renders the complete score and connections on the first paint", async () => {
    forgetEntityReads();
    vi.mocked(apiFetch).mockResolvedValueOnce(BRIEF);
    await entityRead(networkEntityBriefPath("e1", "p1", {}));
    const html = renderToStaticMarkup(<PreparedBrief />);
    expect(html).toContain("44.8");
    expect(html).toContain("Wheat");
    expect(html).toContain("China tightens Bohai shipping lanes");
    expect(html).not.toContain("node-summary-brief-skeleton");
    forgetEntityReads();
  });
});

function PreparedBrief() {
  const state=useNodeSummaryBriefRead("e1", "p1", {});
  return <NodeSummaryBrief state={state} />;
}
