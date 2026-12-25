import { defineText, type LocalizedText } from "@/lib/i18n";
import type { AgentChoice, SetupStepKey } from "./api";

export const STEP_TITLES: Record<SetupStepKey, LocalizedText> = {
  goal: defineText("Say what you want to do"),
  agent: defineText("Pick your AI"),
  data: defineText("Add your data"),
  first_app: defineText("Build your first app"),
  team: defineText("Invite your team"),
};

/** One line under each step's title saying what the step asks for. */
export const STEP_HINTS: Record<SetupStepKey, LocalizedText> = {
  goal: defineText("One sentence about the work Lodge should take on."),
  agent: defineText("Choose who builds with you: Lodge's agent or one you already use."),
  data: defineText("Upload files, connect an app, or ask your AI to bring data in."),
  first_app: defineText("Install a ready-made app or have your AI build one."),
  team: defineText("Bring in the people who will use what you build."),
};

export const AGENT_CHOICE_LABELS: Record<AgentChoice, LocalizedText> = {
  built_in: defineText("Lodge's built-in agent"),
  coding_agent: defineText("A coding agent such as Claude Code"),
  chat_assistant: defineText("Claude.ai, ChatGPT or Gemini"),
};

export const GOAL_EXAMPLES: readonly LocalizedText[] = [
  defineText("Track work orders across our shops and flag the late ones"),
  defineText("Combine our donor lists into one clean record per person"),
  defineText("Give each coach one page with their roster and schedule"),
];

/** One key per session: the person is sent to setup once, not on every visit. */
export function setupAutoOpenKey(projectId: string): string {
  return `lodge.setup.autoOpened.${projectId}`;
}

/** True the first time this session asks, false after. Storage can throw in
 * private windows, in which case the redirect still happens at most once per
 * mounted home page. */
export function claimSetupAutoOpen(projectId: string): boolean {
  try {
    const key = setupAutoOpenKey(projectId);
    if (window.sessionStorage.getItem(key)) return false;
    window.sessionStorage.setItem(key, "1");
  } catch {
    return true;
  }
  return true;
}

export function doneCount(steps: readonly { status: string }[]): number {
  return steps.filter((step) => step.status === "done").length;
}

/** Built-in agent deep link. The goal becomes the first message of a new
 *  chat (``new=1``), never a follow-up in whichever chat was open last. */
export function researchPathFor(projectId: string, goal: string | null) {
  const base = `/projects/${projectId}/research`;
  return goal?.trim()
    ? `${base}?new=1&q=${encodeURIComponent(goal.trim())}`
    : base;
}


export function seatsLine(
  used: number,
  limit: number | null,
  i18nT: (message: string, values?: Record<string, string | number>) => string,
): string {
  return limit === null
    ? i18nT("{value0} seats in use", { value0: used })
    : i18nT("{value0} of {value1} seats in use", {
        value0: used,
        value1: limit,
      });
}
