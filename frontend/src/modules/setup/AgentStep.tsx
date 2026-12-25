import { useState } from "react";
import { useNavigate } from "react-router-dom";
import { IconCheck } from "@tabler/icons-react";

import { Button } from "@/components/ui/button";
import { useAdminCan } from "@/hooks/useAdminAccess";
import { useI18n } from "@/lib/i18n";
import {
  fetchSetupState,
  saveSetupAgent,
  type AgentChoice,
  type ProjectSetupState,
} from "./api";
import { issueAgentKey } from "./agentKey";
import {
  buildCodingAgentBlock,
  lodgeOrigin,
  mcpServerUrl,
} from "./codingAgent";
import { CopyBlock } from "./CopyBlock";
import { ConnectAIWalkthrough } from "@/modules/admin/ai/ConnectAIWalkthrough";
import { useWorkspaceAI } from "@/modules/admin/ai/useWorkspaceAI";
import { AGENT_CHOICE_LABELS, researchPathFor } from "./setupModel";
import { handedPrompt } from "@/modules/research-agent/handedPrompt";

const CHOICES: AgentChoice[] = ["built_in", "coding_agent", "chat_assistant"];

/** The agent step is the signed-in person's own: it is done when they have
 * connected an AI themselves (``agent_connections``), never because a
 * teammate did. The project's preferred AI (``agent_choice``) is recorded
 * alongside when the person may manage the engagement. */
export function AgentStep({
  projectId,
  projectName,
  canRecordChoice,
  setup,
  onSaved,
}: {
  projectId: string;
  projectName: string;
  /** Whether the person may record the project's preferred AI. */
  canRecordChoice: boolean;
  setup: ProjectSetupState;
  onSaved: (next: ProjectSetupState) => void;
}) {
  const { t: i18nT } = useI18n();
  const navigate = useNavigate();
  const { can } = useAdminCan();
  // The server names the person's connected AI on the step; start there.
  const [selected, setSelected] = useState<AgentChoice>(
    (setup.steps.find((step) => step.key === "agent")?.detail as AgentChoice | null) ??
      "built_in",
  );
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [block, setBlock] = useState<string | null>(null);
  // The server records the choice on the goal's engagement.
  const noGoal = !setup.goal;
  const canRecord = canRecordChoice && !noGoal;
  const connected = setup.agent_connections.includes(selected);
  // A self-serve workspace runs Lodge's agent only on AI it has connected.
  const workspaceAI = useWorkspaceAI();
  const [connectingAI, setConnectingAI] = useState(false);

  async function run(action: () => Promise<void>, fallback: string) {
    if (busy) return;
    setBusy(true);
    setError(null);
    try {
      await action();
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : fallback);
    } finally {
      setBusy(false);
    }
  }

  const openBuiltIn = () =>
    run(async () => {
      if (canRecord) onSaved(await saveSetupAgent(projectId, "built_in"));
      navigate(researchPathFor(projectId, setup.goal), {
        state: setup.goal?.trim() ? handedPrompt(setup.goal.trim()) : undefined,
      });
    }, i18nT("Could not open the agent"));

  const createKey = () =>
    run(async () => {
      const apiKey = await issueAgentKey(projectId, projectName);
      setBlock(
        buildCodingAgentBlock({
          origin: lodgeOrigin(),
          apiKey,
          projectId,
          goal: setup.goal,
        }),
      );
      onSaved(
        canRecord
          ? await saveSetupAgent(projectId, "coding_agent")
          : await fetchSetupState(projectId),
      );
    }, i18nT("Could not create the key"));

  // Done only when Lodge holds a live sign-in from this person's assistant.
  const checkChat = () =>
    run(async () => {
      const next = await fetchSetupState(projectId);
      const found = next.agent_connections.includes("chat_assistant");
      onSaved(
        found && canRecord ? await saveSetupAgent(projectId, "chat_assistant") : next,
      );
      if (!found) {
        setError(
          i18nT(
            "No connection from you yet. Add the address in Claude.ai, ChatGPT or Gemini, sign in to Lodge when it asks, then try again.",
          ),
        );
      }
    }, i18nT("Could not check your connection"));

  return (
    <div className="flex min-w-0 flex-col gap-3">
      <div
        role="radiogroup"
        aria-label={i18nT("Pick your AI")}
        className="grid min-w-0 grid-cols-1 gap-2 sm:grid-cols-3"
      >
        {CHOICES.map((choice) => {
          const isSelected = selected === choice;
          return (
            <button
              key={choice}
              type="button"
              role="radio"
              aria-checked={isSelected}
              onClick={() => setSelected(choice)}
              className={`flex min-w-0 items-center justify-between gap-2 rounded-lg border px-3 py-2 text-left text-xs transition-all focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring ${
                isSelected
                  ? "selection-glass font-medium text-foreground"
                  : "border-border/80 bg-transparent text-muted-foreground hover:border-selection-border hover:bg-selection-fill hover:text-foreground"
              }`}
            >
              <span className="min-w-0 break-words">
                {i18nT(AGENT_CHOICE_LABELS[choice])}
              </span>
              {isSelected ? (
                <span
                  aria-hidden
                  className="grid size-3.5 shrink-0 place-items-center rounded-full bg-foreground text-background"
                >
                  <IconCheck size={10} stroke={3} />
                </span>
              ) : null}
            </button>
          );
        })}
      </div>

      {noGoal ? (
        <p role="status" className="text-xs text-muted-foreground">
          {i18nT("Save your goal in step 1 first. Your AI starts from it.")}
        </p>
      ) : null}

      {connected ? (
        <p
          role="status"
          className="text-xs text-emerald-600 dark:text-emerald-400"
        >
          {i18nT("You have connected this.")}
        </p>
      ) : null}

      {selected === "built_in" ? (
        <div className="flex min-w-0 flex-col gap-2">
          {workspaceAI.needsConnection ? (
            <div className="flex min-w-0 flex-wrap items-center justify-between gap-2">
              <div className="flex min-w-0 flex-col gap-0.5">
                <p className="text-xs text-muted-foreground">
                  {i18nT("It starts with your goal as its first message.")}
                </p>
                <p className="text-xs text-muted-foreground">
                  {i18nT(
                    "First connect the chat and search models this organization runs on. Your provider bills you directly.",
                  )}
                </p>
              </div>
              <Button
                size="sm"
                onClick={() => setConnectingAI(true)}
                className="rounded-md"
              >
                {i18nT("Connect your AI")}
              </Button>
            </div>
          ) : (
            <div className="flex min-w-0 flex-wrap items-center justify-between gap-2">
              <p className="text-xs text-muted-foreground">
                {i18nT("It starts with your goal as its first message.")}
              </p>
              <Button
                size="sm"
                disabled={busy || noGoal}
                onClick={() => void openBuiltIn()}
                className="rounded-md"
              >
                {i18nT("Open the built-in agent")}
              </Button>
            </div>
          )}
          {connectingAI && workspaceAI.status ? (
            <ConnectAIWalkthrough
              status={workspaceAI.status}
              onClose={() => setConnectingAI(false)}
              onSaved={workspaceAI.setStatus}
            />
          ) : null}
        </div>
      ) : null}

      {selected === "coding_agent" ? (
        <div className="flex min-w-0 flex-col gap-2">
          {block ? (
            <>
              <p className="text-xs text-muted-foreground">
                {i18nT(
                  "Copy this now. The key is shown once and expires in 30 days.",
                )}
              </p>
              <CopyBlock text={block} label={i18nT("Coding agent setup")} />
            </>
          ) : can("tenant.credential.manage") ? (
            <div className="flex min-w-0 flex-wrap items-center justify-between gap-2">
              <p className="min-w-0 flex-1 text-xs text-muted-foreground">
                {i18nT(
                  "Creates a key that works only in this project. You get one block to paste into your coding agent.",
                )}
              </p>
              <Button
                size="sm"
                disabled={busy || noGoal}
                onClick={() => void createKey()}
                className="rounded-md"
              >
                {busy
                  ? i18nT("Creating")
                  : i18nT("Create key and instructions")}
              </Button>
            </div>
          ) : (
            <p className="text-xs text-muted-foreground">
              {i18nT(
                "Only a workspace admin who can manage API keys can create this key. Ask one to do this step.",
              )}
            </p>
          )}
        </div>
      ) : null}

      {selected === "chat_assistant" ? (
        <div className="flex min-w-0 flex-col gap-2">
          <CopyBlock text={mcpServerUrl()} label={i18nT("Lodge server address")} />
          <ol className="m-0 flex list-decimal flex-col gap-1 pl-5 text-xs">
            <li>
              {i18nT(
                "Claude.ai: open Settings, then Connectors, choose Add custom connector, and paste the address.",
              )}
            </li>
            <li>
              {i18nT(
                "ChatGPT: open Plugins, select +, then Add custom MCP server. Name it Lodge, paste the address as the Server URL, and select OAuth. Review the warning and choose Create as a plugin, then install it.",
              )}
            </li>
            <li>
              {i18nT(
                "Gemini web: open Settings, then Connected Apps (under Personal Intelligence if needed). In Custom apps, add the Lodge server address, choose Next, and follow the sign-in steps. Name the app Lodge. In chat, type @ and select Lodge.",
              )}
            </li>
            <li>
              {i18nT(
                "When asked, sign in to Lodge and review the permissions. The connection can access your permitted projects in this organization. To limit it to one project, choose Advanced. Then choose Approve. In ChatGPT, start a chat and select @Lodge before asking it to build.",
              )}
            </li>
          </ol>
          <p className="text-xs text-muted-foreground">
            {i18nT(
              "Gemini custom apps require a personal Google Account, age 18+, US availability, English, and activity history enabled. Work and school accounts are not supported.",
            )}
          </p>
          <div>
            <Button
              size="sm"
              disabled={busy}
              onClick={() => void checkChat()}
              className="rounded-md"
            >
              {busy ? i18nT("Checking") : i18nT("I added it")}
            </Button>
          </div>
        </div>
      ) : null}

      {error ? (
        <div role="alert" className="break-words text-xs text-destructive">
          {error}
        </div>
      ) : null}
    </div>
  );
}
