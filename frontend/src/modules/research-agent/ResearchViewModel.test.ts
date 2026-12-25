import { describe, expect, it } from "vitest";

import type { ContentBlock } from "@/hooks/useResearchStream";

import {
  chatMessagesFromApiMessages,
  parseGoalCommand,
  type APIMessage,
} from "./ResearchViewModel";
import { shouldNormalizeChatOpenPercent } from "./researchViewConstants";

describe("agent panel open size", () => {
  it("normalizes the old narrow reopen size but preserves useful widths", () => {
    expect(shouldNormalizeChatOpenPercent(16)).toBe(true);
    expect(shouldNormalizeChatOpenPercent(26.9)).toBe(true);
    expect(shouldNormalizeChatOpenPercent(27)).toBe(false);
    expect(shouldNormalizeChatOpenPercent(30)).toBe(false);
    expect(shouldNormalizeChatOpenPercent(44)).toBe(false);
  });
});

function textBlocks(blocks: ContentBlock[]): string[] {
  return blocks.flatMap((block) => (block.type === "text" ? [block.text] : []));
}

describe("chatMessagesFromApiMessages", () => {
  it("replays the latest durable goal status without duplicating the card", () => {
    const [message] = chatMessagesFromApiMessages([
      {
        id: "msg-goal",
        role: "assistant",
        content: "",
        metadata_json: {
          research_events: [
            {
              type: "goal_update",
              goal: {
                objective: "Build every roster season",
                status: "active",
                tokens_used: 10,
                continuation_count: 0,
              },
            },
            {
              type: "goal_update",
              goal: {
                objective: "Build every roster season",
                status: "complete",
                tokens_used: 200,
                continuation_count: 2,
              },
            },
          ],
        },
      },
    ]);

    expect(message.blocks).toEqual([
      {
        type: "goal_status",
        objective: "Build every roster season",
        status: "complete",
        progress: null,
        tokensUsed: 200,
        tokenBudget: null,
        continuationCount: 2,
      },
    ]);
  });

  it("keeps replayed tool narration visible and uses persisted content as the final answer", () => {
    const messages: APIMessage[] = [
      {
        id: "msg-1",
        role: "assistant",
        content: "The workflow is fixed.",
        metadata_json: {
          research_events: [
            {
              type: "tool_start",
              tool: "query_workflow_automation",
              tool_call_id: "call-1",
              input: {},
            },
            {
              type: "tool_result",
              tool: "query_workflow_automation",
              tool_call_id: "call-1",
              result: {},
              is_error: false,
            },
            {
              type: "text",
              text: "Now I'm verifying the workflow state.",
            },
            {
              type: "tool_start",
              tool: "control_workflow_automation",
              tool_call_id: "call-2",
              input: {},
            },
            {
              type: "tool_result",
              tool: "control_workflow_automation",
              tool_call_id: "call-2",
              result: {},
              is_error: false,
            },
            {
              type: "text",
              text: "Emails was created with status draft.",
            },
          ],
        },
      },
    ];

    const [message] = chatMessagesFromApiMessages(messages);

    expect(textBlocks(message.blocks)).toEqual([
      "Now I'm verifying the workflow state.",
      "The workflow is fixed.",
    ]);
  });

  it("appends persisted content when replay has only tool events", () => {
    const messages: APIMessage[] = [
      {
        id: "msg-1",
        role: "assistant",
        content: "Done.",
        metadata_json: {
          research_events: [
            {
              type: "tool_result",
              tool: "control_workflow_automation",
              tool_call_id: "call-1",
              result: {},
              is_error: false,
            },
          ],
        },
      },
    ];

    const [message] = chatMessagesFromApiMessages(messages);

    expect(textBlocks(message.blocks)).toEqual(["Done."]);
  });
});

describe("parseGoalCommand", () => {
  it("arms durable execution without putting the command in the objective", () => {
    expect(parseGoalCommand("/goal build every roster season")).toEqual({
      objective: "build every roster season",
      runToCompletion: true,
    });
    expect(parseGoalCommand("build one season")).toEqual({
      objective: "build one season",
      runToCompletion: false,
    });
  });
});

describe("steering interjections on replay", () => {
  const steeredTurn: APIMessage[] = [
    {
      id: "msg-user",
      role: "user",
      content: "map the 2026 season",
      metadata_json: {},
    },
    {
      id: "msg-assistant",
      role: "assistant",
      content: "after the steer",
      metadata_json: {
        research_events: [
          { type: "text", text: "before the steer" },
          { type: "steering_received", text: "155mm only" },
          { type: "text", text: "after the steer" },
        ],
      },
    },
    {
      // The steer endpoint persists its own row too, ordered after the turn.
      id: "msg-steer",
      role: "user",
      content: "155mm only",
      metadata_json: { steering: true },
    },
  ];

  it("splits the turn so the interjection keeps its place", () => {
    const messages = chatMessagesFromApiMessages(steeredTurn);

    expect(messages.map((m) => m.role)).toEqual([
      "user",
      "assistant",
      "user",
      "assistant",
    ]);
    expect(textBlocks(messages[1].blocks)).toEqual(["before the steer"]);
    expect(textBlocks(messages[2].blocks)).toEqual(["155mm only"]);
    expect(messages[2].steering).toBe("delivered");
    expect(textBlocks(messages[3].blocks)).toEqual(["after the steer"]);
  });

  it("does not render the interjection twice", () => {
    const messages = chatMessagesFromApiMessages(steeredTurn);

    const steers = messages.filter((m) => m.steering);
    expect(steers).toHaveLength(1);
  });

  it("keeps a steer the run died before reading", () => {
    // No `steering_received` event: the loop never took it in. The standalone
    // row is the only record, so dropping it would erase what was sent.
    const messages = chatMessagesFromApiMessages([
      {
        id: "msg-assistant",
        role: "assistant",
        content: "partial",
        metadata_json: { research_events: [{ type: "text", text: "partial" }] },
      },
      {
        id: "msg-steer",
        role: "user",
        content: "never read",
        metadata_json: { steering: true },
      },
    ]);

    expect(messages.map((m) => m.role)).toEqual(["assistant", "user"]);
    expect(textBlocks(messages[1].blocks)).toEqual(["never read"]);
  });

  it("emits no empty bubble when the steer lands on the last block", () => {
    const messages = chatMessagesFromApiMessages([
      {
        id: "msg-assistant",
        role: "assistant",
        content: "all of it",
        metadata_json: {
          research_events: [
            { type: "text", text: "all of it" },
            { type: "steering_received", text: "wrap up" },
          ],
        },
      },
    ]);

    expect(messages.map((m) => m.role)).toEqual(["assistant", "user"]);
    expect(
      messages.every((m) => m.role === "user" || m.blocks.length > 0),
    ).toBe(true);
  });

  it("leaves an unsteered turn as a single bubble", () => {
    const messages = chatMessagesFromApiMessages([
      {
        id: "msg-assistant",
        role: "assistant",
        content: "answer",
        metadata_json: { research_events: [{ type: "text", text: "answer" }] },
      },
    ]);

    expect(messages).toHaveLength(1);
    expect(messages[0].id).toBe("msg-assistant");
    expect("steeringSplits" in messages[0]).toBe(false);
  });
});

describe("approval history", () => {
  it("restores the full approved prompt and its decision", () => {
    const patch = `*** Begin Patch\n${"  context\n".repeat(300)}*** End Patch\n`;
    const [message] = chatMessagesFromApiMessages([{
      id: "approval-history", role: "assistant", content: "Done.", metadata_json: {
        research_events: [
          { type: "approval_request", request_id: "req", tool: "control_app_workspace",
            reason: "Update app", subject: "app", details: [{ label: "patch", value: patch }],
            reversible: false },
          { type: "approval_resolved", request_id: "req", decision: "approve_once" },
        ],
      },
    }]);
    expect(message.blocks).toContainEqual({
      type: "approval", requestId: "req", tool: "control_app_workspace", summary: "Update app",
      subject: "app", details: [{ label: "patch", value: patch }], reversible: false,
      decision: "approve_once",
    });
  });

  it("shows unresolved history without offering a stale approval", () => {
    const [message] = chatMessagesFromApiMessages([{
      id: "approval-unresolved", role: "assistant", content: "Stopped.", metadata_json: {
        research_events: [{ type: "approval_request", request_id: "req", tool: "control_app_workspace",
          preview: { summary: "Update app", subject: "app", details: [{ label: "patch", value: "full patch" }] } }],
      },
    }]);
    expect(message.blocks).toContainEqual(expect.objectContaining({
      type: "approval", requestId: "req", decision: "unavailable",
      details: [{ label: "patch", value: "full patch" }],
    }));
  });
});

it("restores an abandoned approval without treating it as approved", () => {
  const [message] = chatMessagesFromApiMessages([{
    id: "approval-abandoned", role: "assistant", content: "Stopped.", metadata_json: {
      research_events: [
        { type: "approval_request", request_id: "req", tool: "control_app_workspace", reason: "Update app" },
        { type: "approval_resolved", request_id: "req", decision: "abandoned" },
      ],
    },
  }]);
  expect(message.blocks).toContainEqual(expect.objectContaining({
    type: "approval", requestId: "req", decision: "abandoned",
  }));
});

describe("a turn whose run ended without finishing", () => {
  const question: APIMessage = {
    id: "msg-q",
    role: "user",
    content: "How many customers churned?",
    metadata_json: null,
  };
  const partialAnswer = (turnInProgress: boolean): APIMessage => ({
    id: "msg-a",
    role: "assistant",
    content: "Looking at the sales tables",
    metadata_json: turnInProgress ? { turn_in_progress: true } : null,
  });

  it("ends the saved turn with a card whose retry continues it", () => {
    const rendered = chatMessagesFromApiMessages([question, partialAnswer(true)]);
    const last = rendered[rendered.length - 1];

    expect(textBlocks(last.blocks)).toEqual(["Looking at the sales tables"]);
    expect(last.blocks[last.blocks.length - 1]).toMatchObject({
      type: "error",
      kind: "interrupted",
      autoRetry: false,
    });
  });

  it("leaves a finished turn alone", () => {
    const rendered = chatMessagesFromApiMessages([question, partialAnswer(false)]);
    expect(
      rendered.flatMap((message) => message.blocks).some((block) => block.type === "error"),
    ).toBe(false);
  });

  it("only marks the trailing turn", () => {
    const rendered = chatMessagesFromApiMessages([
      question,
      partialAnswer(true),
      { ...question, id: "msg-q2" },
    ]);
    expect(
      rendered.flatMap((message) => message.blocks).some((block) => block.type === "error"),
    ).toBe(false);
  });
});
