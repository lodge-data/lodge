import { defineText, type LocalizedText } from "@/lib/i18n";
import type { ProjectSetupState } from "@/modules/setup/api";
import type { ProjectBranch } from "@/modules/branches/api";
import type { AssetDescriptor } from "@/modules/workspace/api";

export const CHAT_AIS = ["claude", "chatgpt", "gemini"] as const;
export const CODING_AIS = ["claude_code", "codex", "cursor"] as const;
export type ChatAI = (typeof CHAT_AIS)[number];
export type CodingAI = (typeof CODING_AIS)[number];
export type WelcomeAI = ChatAI | CodingAI | "lodge";

export const isCodingAI = (ai: WelcomeAI | null): ai is CodingAI =>
  (CODING_AIS as readonly (string | null)[]).includes(ai);
export const isChatAI = (ai: WelcomeAI | null): ai is ChatAI =>
  (CHAT_AIS as readonly (string | null)[]).includes(ai);
export type WelcomeStep = "pick" | "connect" | "ask" | "build";

/** Where the person is, kept in this browser so a reload resumes there. */
export interface WelcomeProgress {
  step: WelcomeStep;
  ai: WelcomeAI | null;
  /** Which instruction of the connect step is showing. */
  part: number;
  want: string;
  /** Apps and test versions that existed before the person asked, so only
   * what appears afterwards is shown as theirs. */
  known: string[];
  /** Whether they pasted the message into their AI. */
  sent: boolean;
  /** Setup tasks already done when they asked, so a new one means it started. */
  doneBefore: number;
  /** Whether they closed the pop-up that says their AI is building. */
  quiet: boolean;
}

export const FIRST_PROGRESS: WelcomeProgress = {
  step: "pick",
  ai: null,
  part: 0,
  want: "",
  known: [],
  sent: false,
  doneBefore: 0,
  quiet: false,
};

/** Product names, the same in every language. */
export const AI_NAMES: Record<WelcomeAI, string> = {
  claude: "Claude",
  chatgpt: "ChatGPT",
  gemini: "Gemini",
  claude_code: "Claude Code",
  codex: "Codex",
  cursor: "Cursor",
  lodge: "Lodge",
};

export const AI_LINKS: Partial<Record<WelcomeAI, string>> = {
  claude: "https://claude.ai/new",
  chatgpt: "https://chatgpt.com/",
  gemini: "https://gemini.google.com/app",
};

export const STEP_LABELS: readonly LocalizedText[] = [
  defineText("Connect your AI"),
  defineText("Ask for it"),
  defineText("Watch it in Lodge"),
];

export const NEW_PROJECT_IDEAS: readonly LocalizedText[] = [
  defineText("Show me which orders are running late"),
  defineText("Put my customer lists into one clean list"),
  defineText("Send my team a summary every Monday"),
];

export const JOINED_IDEAS: readonly LocalizedText[] = [
  defineText("Show me what is in this project and what I can do with it"),
  defineText("Answer a question from the data"),
];

/** Only for people whose role can change apps. */
export const JOINED_CHANGE_IDEA: LocalizedText = defineText("Change something in an app");

/** For someone who does not know what to ask for: their own AI knows their work. */
export const SUGGEST_IDEA: LocalizedText = defineText(
  "Not sure. Suggest something from what you know about me",
);
export const SUGGEST_REQUEST: LocalizedText = defineText(
  "Look at what you know about me and my work, and tell me the three most useful things you could build for me in Lodge. For each one, say what it does, what it saves me and which of my data it needs. Then build the one I pick",
);

/** For the AI that is already building, about what could come after. */
export const NEXT_QUESTION: LocalizedText = defineText(
  "While you work on that: from what you know about me and my work, what else could Lodge do for me? Tell me the three most useful things, and for each one what it does, what it saves me and which of my data it needs. Finish what you are building first.",
);

/** The same question for an AI that has never heard of Lodge. */
export const OUTSIDE_QUESTION: LocalizedText = defineText(
  "Lodge (lodgelabs.ai) is a platform where AI works across a company's systems. It connects spreadsheets, databases and tools like Slack, turns them into one shared picture of things like customers, orders and people, and builds the apps and automations a team uses every day.\n\nFrom what you know about me and my work, what are the three most useful things I could have built in Lodge first? For each one, say what it does, what it saves me and which of my data it needs. If you do not know enough about my work, ask me a question or two first. Finish with a short message for the best one that I can paste into Lodge to have it built.",
);

/** Opens an AI with the question already written. */
export const askOutsideLink = (ai: "chatgpt" | "claude", question: string): string =>
  `${ai === "chatgpt" ? "https://chatgpt.com/" : "https://claude.ai/new"}?q=${encodeURIComponent(question)}`;

const key = (userId: string, projectId: string) =>
  `lodge.welcome.${userId}.${projectId}`;

const STEPS: readonly string[] = ["pick", "connect", "ask", "build"];
const AIS: readonly string[] = [...CHAT_AIS, ...CODING_AIS, "lodge"];

export function readProgress(userId: string, projectId: string): WelcomeProgress {
  try {
    const saved = JSON.parse(
      window.localStorage.getItem(key(userId, projectId)) ?? "null",
    ) as Partial<WelcomeProgress> | null;
    if (!saved || !STEPS.includes(saved.step ?? "")) return FIRST_PROGRESS;
    if (saved.step !== "pick" && !AIS.includes(saved.ai ?? "")) return FIRST_PROGRESS;
    return {
      step: saved.step as WelcomeStep,
      ai: saved.ai ?? null,
      part: typeof saved.part === "number" ? saved.part : 0,
      want: typeof saved.want === "string" ? saved.want : "",
      known: Array.isArray(saved.known) ? saved.known : [],
      sent: saved.sent === true,
      doneBefore: typeof saved.doneBefore === "number" ? saved.doneBefore : 0,
      quiet: saved.quiet === true,
    };
  } catch {
    return FIRST_PROGRESS;
  }
}

export function saveProgress(
  userId: string,
  projectId: string,
  progress: WelcomeProgress,
) {
  try {
    window.localStorage.setItem(key(userId, projectId), JSON.stringify(progress));
  } catch {
    // Without storage a reload starts over; nothing on the server is lost.
  }
}

export const hasData = (setup: ProjectSetupState): boolean =>
  setup.steps.some((step) => step.key === "data" && step.status === "done");

export const tasksDone = (setup: ProjectSetupState): number =>
  Number(hasData(setup)) + Number(setup.data_map_ready);

/** Someone joining a project other people already use, not setting up their own. */
export function isJoining(setup: ProjectSetupState): boolean {
  return setup.steps.some((step) => step.key === "team" && step.status === "done");
}

/** The message the person pastes into their AI. It names the project so an AI
 * that can reach several works in the right one. */
export function firstMessage(
  want: string,
  project: { id: string; name: string },
): string {
  return `Use Lodge. Work in the project "${project.name}" (${project.id}). ${want.trim().replace(/[.!?]*$/, "")}. Ask me what you need to know, then walk me through it one step at a time. When there is something to open, give me its link in Lodge.`;
}

export interface BuildResult {
  app: AssetDescriptor | null;
  version: ProjectBranch | null;
}

/** What this person's AI made since they asked. A teammate's new app is not
 * theirs, so it never ends their walk. */
export function newWork(
  known: readonly string[],
  apps: readonly AssetDescriptor[],
  branches: readonly ProjectBranch[],
  userId: string,
): BuildResult {
  const before = new Set(known);
  return {
    app: apps.find((app) => !before.has(app.id) && app.owner_id === userId) ?? null,
    version:
      branches.find(
        (branch) => !before.has(branch.id) && branch.created_by === userId,
      ) ?? null,
  };
}

/** What the AI inside Lodge is asked. Said as it is, "show me the late orders"
 * is a question it can answer in a sentence; here they came to have it built. */
export function buildRequest(want: string): string {
  return `${/[.!?]$/.test(want) ? want : `${want}.`}\n\nBuild this as an app in this project that I can open and use every day. Put my data into Lodge first, and make the ordinary choices yourself instead of asking me.`;
}
