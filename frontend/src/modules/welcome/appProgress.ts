import type { ChatMessage } from "@/hooks/useResearchStream";

export type AppProgress = { doing: "writing" } | { doing: "trying"; control: string | null };

/** What the AI is doing with the app it is making: still writing it, or using
 *  it the way a person would, and which control it used last. */
export function appProgress(turn: ChatMessage | undefined): AppProgress {
  const run = turn?.blocks.findLast(
    (block) =>
      block.type === "tool_start" &&
      block.tool === "control_app_workspace" &&
      block.input.action === "run_preview",
  );
  if (run?.type !== "tool_start") return { doing: "writing" };
  const steps = Array.isArray(run.input.steps) ? run.input.steps : [];
  const last = steps.at(-1) as { do?: unknown; on?: unknown; text?: unknown } | undefined;
  // Choosing from a list is named by what it chose, anything else by the control.
  const name = last?.do === "choose" ? (last.text ?? last.on) : last?.on;
  return { doing: "trying", control: typeof name === "string" && name ? name : null };
}
