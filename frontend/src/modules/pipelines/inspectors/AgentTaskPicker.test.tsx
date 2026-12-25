import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it } from "vitest";
import { ReadOnlyAgentTaskView } from "./AgentTaskPicker";

const task = {
  id: "task-1",
  name: "Draft outreach emails",
  description: null,
  goal_prompt: "Write a draft email for each contact.",
  output_contract: { deliverable: "string", verification: "string" },
};

describe("ReadOnlyAgentTaskView declared output fields", () => {
  it("shows the action's own declared parameters, not the task's generic contract, when the action declares parameters", () => {
    const markup = renderToStaticMarkup(
      <ReadOnlyAgentTaskView
        selectedId="task-1"
        task={task}
        operationParameters={[
          {
            id: "p1",
            name: "amount_paid",
            label: "Amount paid",
            type: "number",
            required: true,
            description: "",
          },
          {
            id: "p2",
            name: "payment_date",
            label: "Payment date",
            type: "date",
            required: false,
            description: "",
          },
        ]}
      />,
    );
    expect(markup).toContain("Declared output fields");
    expect(markup).toContain("Amount paid");
    expect(markup).toContain("Payment date");
    // Never the generic task-record fields when the action has its own.
    expect(markup).not.toContain("deliverable");
    expect(markup).not.toContain("verification");
    expect(markup).not.toContain("Agent task result contract");
  });

  it("falls back to the labeled generic task contract when the action declares no parameters", () => {
    const markup = renderToStaticMarkup(
      <ReadOnlyAgentTaskView
        selectedId="task-1"
        task={task}
        operationParameters={[]}
      />,
    );
    expect(markup).toContain("Agent task result contract");
    expect(markup).toContain("deliverable");
    expect(markup).toContain("verification");
    // Never mislabeled as this action's own declared fields.
    expect(markup).not.toContain("Declared output fields");
  });

  it("falls back to the generic contract when operationParameters is not provided at all", () => {
    const markup = renderToStaticMarkup(
      <ReadOnlyAgentTaskView selectedId="task-1" task={task} />,
    );
    expect(markup).toContain("Agent task result contract");
    expect(markup).not.toContain("Declared output fields");
  });
});
