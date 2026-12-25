// @vitest-environment jsdom
import { act } from "react";
import { createRoot } from "react-dom/client";
import { describe, expect, it } from "vitest";

import { humanizeToolName } from "./AgentActivityModel";
import { AgentActivityEntryList } from "./AgentActivityTranscript";

Object.assign(globalThis, { IS_REACT_ACT_ENVIRONMENT: true });

describe("AgentActivityEntryList", () => {
  it("renders quiet completed rows without Done pills and expands shell details cleanly", async () => {
    const container = document.createElement("div");
    const root = createRoot(container);
    try {
      await act(async () => {
        root.render(
          <AgentActivityEntryList
            humanizeToolName={humanizeToolName}
            entries={[
              {
                kind: "tool",
                id: "call-1",
                tool: "execute_shell",
                input: { command: "ls -la" },
                result: { returncode: 0, stdout_preview: "shipments.csv" },
                isError: false,
              },
              {
                kind: "tool",
                id: "call-2",
                tool: "query_project_sql",
                input: { sql: "SELECT * FROM missing" },
                result: { error: "table not found" },
                isError: true,
              },
            ]}
          />,
        );
      });

      expect(container.textContent).toContain("ls -la");
      expect(container.textContent).not.toContain("Done");
      expect(container.textContent).toContain("Failed");
      expect(
        container.querySelector('[data-activity-status="error"]'),
      ).not.toBeNull();

      const expandButton = container.querySelector<HTMLButtonElement>(
        'button[aria-label="Expand tool details"]',
      );
      expect(expandButton).not.toBeNull();
      await act(async () => {
        expandButton!.click();
      });

      expect(container.textContent).toContain("shipments.csv");
      expect(container.textContent).not.toContain("Technical details");
    } finally {
      await act(async () => root.unmount());
    }
  });
});
