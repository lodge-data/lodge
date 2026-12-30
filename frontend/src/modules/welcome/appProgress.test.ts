import { describe, expect, it } from "vitest";
import type { ChatMessage } from "@/hooks/useResearchStream";
import { appProgress } from "./appProgress";

const turn = (...inputs: Record<string, unknown>[]): ChatMessage => ({
  id: "a",
  role: "assistant",
  blocks: inputs.map((input, index) => ({
    type: "tool_start",
    tool: "control_app_workspace",
    input,
    toolCallId: String(index),
  })),
});

describe("what the AI is doing with the app", () => {
  it("writes it until it first runs it", () => {
    expect(appProgress(undefined)).toEqual({ doing: "writing" });
    expect(appProgress(turn({ action: "update_files" }))).toEqual({ doing: "writing" });
  });

  it("names the control it used last", () => {
    const click = { action: "run_preview", steps: [{ do: "click", on: "PO-1006" }] };
    expect(appProgress(turn({ action: "run_preview", steps: [] }))).toEqual({
      doing: "trying",
      control: null,
    });
    expect(appProgress(turn(click))).toEqual({ doing: "trying", control: "PO-1006" });
    expect(
      appProgress(
        turn(click, {
          action: "run_preview",
          steps: [{ do: "choose", on: "Timing", text: "Expected late" }],
        }),
      ),
    ).toEqual({ doing: "trying", control: "Expected late" });
  });
});
