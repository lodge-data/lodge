import { BASE_URL } from "@/api/client";

/** The deployment origin the person's coding agent should talk to. */
export function lodgeOrigin(): string {
  return new URL(BASE_URL, window.location.origin).origin;
}

/** The remote MCP endpoint (Streamable HTTP) for this deployment. */
export function mcpServerUrl(): string {
  return `${lodgeOrigin()}/api/mcp`;
}

export function buildStarterPrompt({
  origin,
  projectId,
  goal,
}: {
  origin: string;
  projectId: string;
  goal: string | null;
}): string {
  const goalLine = goal?.trim()
    ? `What I want to get done: ${goal.trim()}`
    : "What I want to get done: ask me first, then wait for my answer.";
  return [
    "You are setting up Lodge for me, one step at a time.",
    goalLine,
    "",
    `Work only in Lodge project ${projectId}. Start by reading the setup state at ${origin}/api/projects/${projectId}/setup (it lists what is done and what is left), and the API reference at ${origin}/api/public-docs.`,
    "Whenever you need me to decide something or confirm a change, create an input request in this project instead of guessing. I answer it in Lodge and you continue.",
    `Never ask me for passwords, API keys or tokens in chat. To connect a source, link me to ${origin}/projects/${projectId}/research?agent=closed&page=${encodeURIComponent(`/projects/${projectId}/connections?type=`)}{connector_type}, replacing connector_type with the provider. I will enter the credentials in Lodge myself.`,
    "Work in the order: bring in my data, organize it into the project's Data Map (its ontology), build the first app, then invite my team. Tell me in plain language what you did after each step.",
  ].join("\n");
}

export interface CodingAgentBlockInput {
  origin: string;
  apiKey: string;
  projectId: string;
  goal: string | null;
}

/** The single block the person copies into their coding agent. */
export function buildCodingAgentBlock(input: CodingAgentBlockInput): string {
  const { origin, apiKey, projectId, goal } = input;
  return [
    "# 1. Environment",
    `export LODGE_BASE_URL=${origin}`,
    `export LODGE_API_KEY=${apiKey}`,
    `export LODGE_PROJECT_ID=${projectId}`,
    "",
    "# 2. Connect Claude Code to Lodge",
    `claude mcp add --transport http lodge ${origin}/api/mcp --header "Authorization: Bearer ${apiKey}"`,
    "",
    "# 3. Paste this as your first message",
    buildStarterPrompt({ origin, projectId, goal }),
  ].join("\n");
}
