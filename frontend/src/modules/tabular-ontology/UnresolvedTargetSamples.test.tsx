// @vitest-environment jsdom
import { act } from "react";
import { createRoot } from "react-dom/client";
import { describe, expect, it } from "vitest";

import { UnresolvedTargetSamples } from "./UnresolvedTargetSamples";
import { unresolvedTargetSummary } from "./unresolvedTargets";

function stages(details: Record<string, unknown>) {
  return { deterministic_relationship_projection: { status: "completed", details } };
}

describe("unresolved relationship targets of the last run", () => {
  it("reads the count and each sample with its reason", () => {
    expect(
      unresolvedTargetSummary(
        stages({
          unresolved_targets: 3,
          unresolved_target_samples: [
            {
              relationship_type: "played_for",
              target_identity: { court_metrics_team_id: "300" },
              reason: "ambiguous: 2 live team records hold this court_metrics_team_id",
            },
            { relationship_type: "works_for", reason: "target not resolved" },
            { relationship_type: "coached_by", target_identity: { code: 7 } },
          ],
        }),
      ),
    ).toEqual({
      count: 3,
      samples: [
        {
          relationshipType: "played_for",
          identity: { court_metrics_team_id: "300" },
          reason: "ambiguous: 2 live team records hold this court_metrics_team_id",
        },
        { relationshipType: "works_for", identity: null, reason: "target not resolved" },
        { relationshipType: "coached_by", identity: { code: "7" }, reason: null },
      ],
    });
  });

  it("reports nothing when every reference linked or the stage is missing", () => {
    expect(unresolvedTargetSummary(stages({ unresolved_targets: 0 }))).toBeNull();
    expect(unresolvedTargetSummary({})).toBeNull();
    expect(unresolvedTargetSummary(undefined)).toBeNull();
  });

  it("shows the reasons next to the values, and only the reason for another project", async () => {
    Object.assign(globalThis, { IS_REACT_ACT_ENVIRONMENT: true });
    const host = document.createElement("div");
    document.body.append(host);
    const root = createRoot(host);
    await act(async () =>
      root.render(
        <UnresolvedTargetSamples
          stageStatuses={stages({
            unresolved_targets: 5,
            unresolved_target_samples: [
              {
                relationship_type: "played_for",
                target_identity: { court_metrics_team_id: "999" },
                reason: "no live team holds this court_metrics_team_id",
              },
              { relationship_type: "works_for", reason: "target project not readable" },
            ],
          })}
        />,
      ),
    );
    try {
      const items = [...host.querySelectorAll("li")].map((item) => item.textContent);
      expect(host.textContent).toContain(
        "5 relationship references were not linked. Examples from the last run:",
      );
      expect(items).toEqual([
        "played for court metrics team id: 999 - no live team holds this court_metrics_team_id",
        "works for - target project not readable",
      ]);
    } finally {
      await act(async () => root.unmount());
      host.remove();
    }
  });
});
