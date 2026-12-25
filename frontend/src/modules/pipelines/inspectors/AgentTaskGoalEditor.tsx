import { useEffect, useState } from "react";
import { IconLoader2 } from "@tabler/icons-react";
import { toast } from "sonner";

import { Button } from "@/components/ui/button";

import {
  getWorkflowAgentTask,
  updateWorkflowAgentTask,
  type WorkflowAgentTaskRead,
} from "../api";
import { InspectorSection } from "./Inspector";
import { useRegisterFooterSave } from "./inspectorFooterSaveContext";
import { useSessionDraft } from "./useSessionDraft";
import { defineSourceText, useI18n } from "@/lib/i18n";

/**
 * Edits the durable agent task that an `agent_run` node points at: the
 * natural-language goal/instructions, the stop condition, and the output
 * contract. The task lives in its own record (referenced by the node's
 * `agent_task_id`), so this loads and saves it directly rather than through
 * the pipeline definition.
 */
export function AgentTaskGoalEditor({ agentTaskId }: { agentTaskId: string }) {
  const { t: i18nT, rich: i18nRich } = useI18n();
  const [task, setTask] = useState<WorkflowAgentTaskRead | null>(null);
  const [loadError, setLoadError] = useState<string | null>(null);
  const [goalPrompt, setGoalPrompt] = useState("");
  const [goalPromptEdited, setGoalPromptEdited] = useState(false);
  const [stopCondition, setStopCondition] = useState("");
  const [outputContract, setOutputContract] = useState("");
  const [saving, setSaving] = useState(false);

  useEffect(() => {
    let cancelled = false;
    setTask(null);
    setLoadError(null);
    getWorkflowAgentTask(agentTaskId)
      .then((loaded) => {
        if (cancelled) return;
        applyTask(loaded);
      })
      .catch((err) => {
        if (cancelled) return;
        setLoadError(
          err instanceof Error ? err.message : defineSourceText("Failed to load agent task"),
        );
      });
    return () => {
      cancelled = true;
    };
  }, [agentTaskId]);

  function applyTask(loaded: WorkflowAgentTaskRead) {
    setTask(loaded);
    setGoalPrompt(loaded.goal_prompt);
    setGoalPromptEdited(false);
    setStopCondition(loaded.stop_condition ?? "");
    setOutputContract(prettyJson(loaded.output_contract));
  }

  useEffect(() => {
    if (task && !goalPromptEdited && goalPrompt !== task.goal_prompt) {
      setGoalPrompt(task.goal_prompt);
    }
  }, [goalPrompt, goalPromptEdited, task]);

  const clearDraft = useSessionDraft(
    `agent-goal:${agentTaskId}`,
    task ? goalPrompt : "",
    (stored) => {
      setGoalPrompt(stored);
      setGoalPromptEdited(true);
    },
    Boolean(task),
    task?.goal_prompt,
    goalPromptEdited,
  );

  const dirty = Boolean(
    task &&
      (goalPrompt !== task.goal_prompt ||
        stopCondition !== (task.stop_condition ?? "") ||
        normalizeJson(outputContract) !==
          normalizeJson(prettyJson(task.output_contract))),
  );

  async function save() {
    if (!goalPrompt.trim()) {
      toast.error(i18nT("Instructions cannot be empty"));
      return;
    }
    let contract: Record<string, unknown>;
    try {
      contract = parseContract(outputContract);
    } catch {
      toast.error(i18nT("Output contract must be a valid JSON object"));
      return;
    }
    setSaving(true);
    try {
      const updated = await updateWorkflowAgentTask(agentTaskId, {
        goal_prompt: goalPrompt,
        stop_condition: stopCondition.trim() || null,
        output_contract: contract,
      });
      applyTask(updated);
      clearDraft();
      setGoalPromptEdited(false);
      toast.success(i18nT("Agent instructions saved"));
    } catch (err) {
      toast.error(
        err instanceof Error
          ? err.message
          : i18nT("Failed to save agent instructions"),
      );
    } finally {
      setSaving(false);
    }
  }

  const footered = useRegisterFooterSave({
    id: "agent-instructions",
    label: i18nT("Save instructions"),
    dirty,
    saving,
    save,
  });

  if (loadError) {
    return (
      <InspectorSection label={defineSourceText("Agent instructions")}>
        <div className="rounded border border-destructive/30 bg-destructive/5 px-3 py-2 text-xs text-destructive">
          {loadError}
        </div>
      </InspectorSection>
    );
  }

  if (!task) {
    return (
      <InspectorSection label={defineSourceText("Agent instructions")}>
        <div className="flex items-center gap-2 rounded border border-border bg-muted/20 px-3 py-2 text-xs text-muted-foreground">
          <IconLoader2 className="h-3.5 w-3.5 animate-spin" />
          {i18nT("Loading agent task...")}
        </div>
      </InspectorSection>
    );
  }

  return (
    <InspectorSection label={defineSourceText("Agent instructions")}>
      <div className="space-y-3">
        <div className="flex items-center gap-2 text-xs text-muted-foreground">
          <span className="truncate font-medium text-foreground">
            {task.name}
          </span>
        </div>

        <div className="space-y-1">
          <label
            htmlFor="agent-goal-prompt"
            className="block text-xs font-medium text-foreground"
          >
            {i18nT("Instructions")}
          </label>
          <textarea
            id="agent-goal-prompt"
            value={goalPrompt}
            onChange={(event) => {
              setGoalPromptEdited(true);
              setGoalPrompt(event.target.value);
            }}
            rows={8}
            className="min-h-40 w-full resize-y rounded border border-border bg-background px-3 py-2 text-sm leading-relaxed"
            placeholder={i18nT(
              "Describe what this agent should accomplish each run...",
            )}
          />
          <p className="text-caption text-muted-foreground">
            {i18nT(
              "The durable goal the agent runs every time this step executes.",
            )}
          </p>
        </div>

        <div className="space-y-1">
          <label
            htmlFor="agent-stop-condition"
            className="block text-xs font-medium text-foreground"
          >
            {i18nT("Stop condition")}
          </label>
          <input
            id="agent-stop-condition"
            type="text"
            value={stopCondition}
            onChange={(event) => setStopCondition(event.target.value)}
            className="w-full rounded border border-border bg-background px-3 py-2 text-sm"
            placeholder={i18nT(
              "When should the agent consider the task complete?",
            )}
          />
        </div>

        <details className="rounded border border-border bg-muted/10 px-3 py-2">
          <summary className="cursor-pointer text-xs font-medium text-foreground">
            {i18nT("Output contract (advanced)")}
          </summary>
          <textarea
            value={outputContract}
            onChange={(event) => setOutputContract(event.target.value)}
            rows={6}
            spellCheck={false}
            className="mt-2 min-h-32 w-full resize-y rounded border border-border bg-background px-3 py-2 font-mono text-caption leading-relaxed"
          />
          <p className="mt-1 text-caption text-muted-foreground">
            {i18nT("JSON describing the deliverable the agent must produce.")}
          </p>
        </details>

        {footered ? null : (
          <Button
            type="button"
            size="sm"
            className="h-8"
            onClick={() => void save()}
            disabled={saving || !dirty}
          >
            {saving ? <IconLoader2 className="h-4 w-4 animate-spin" /> : null}{" "}
            {i18nRich("Save instructions")}
          </Button>
        )}
      </div>
    </InspectorSection>
  );
}

function parseContract(raw: string): Record<string, unknown> {
  if (!raw.trim()) return {};
  const parsed = JSON.parse(raw);
  if (!parsed || typeof parsed !== "object" || Array.isArray(parsed)) {
    throw new Error(defineSourceText("output contract must be a JSON object"));
  }
  return parsed as Record<string, unknown>;
}

function prettyJson(value: Record<string, unknown>): string {
  if (!value || Object.keys(value).length === 0) return "";
  return JSON.stringify(value, null, 2);
}

function normalizeJson(raw: string): string {
  if (!raw.trim()) return "";
  try {
    return JSON.stringify(JSON.parse(raw));
  } catch {
    return raw;
  }
}
