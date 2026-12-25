import { describe, expect, it } from "vitest";

import { buildTemplatePayload } from "./managedPipelineUi";

describe("connector template trigger scope", () => {
  it.each(["live_market_data", "connector_to_table"] as const)(
    "targets each completion trigger at its matching root for %s",
    (templateId) => {
      const payload = buildTemplatePayload(
        templateId,
        "project-id",
        "Pipeline",
        { connectorIds: ["games", "players"] },
      );

      const completionTriggers = payload.triggers.filter(
        (trigger) => trigger.trigger_type === "connector_completion",
      );
      expect(completionTriggers).toHaveLength(2);
      expect(
        completionTriggers.map((trigger) => trigger.config.start_node_keys),
      ).toEqual(payload.nodes.map((node) => [node.node_key]));
    },
  );
});
