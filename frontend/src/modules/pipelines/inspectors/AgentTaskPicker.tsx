import { useCallback, useEffect, useState } from "react";
import { IconLoader2, IconPlus } from "@tabler/icons-react";

import { apiFetch, ApiRequestError } from "@/api/client";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import type { OperationParameterForm } from "@/modules/admin/entityTypes/types";
import { useRegisterFooterSave } from "./inspectorFooterSaveContext";
import { useSessionDraft } from "./useSessionDraft";
import { defineSourceText, useI18n } from "@/lib/i18n";

/**
 * Agent-step task picker with inline authoring. The whole setup happens
 * here: pick an existing task or write a goal and create one - no separate
 * surfaces, no input-type selection (inputs are typed by what is wired
 * into the step on the canvas).
 *
 * A project member who can read the action but cannot manage agent tasks
 * (no ``tenant.pipeline.manage``) cannot list or author tasks here. When
 * ``operationTypeId`` names the action already pointing at one, the picker
 * falls back to the member-readable single-task read and shows its full,
 * untruncated instructions and declared output fields read-only.
 */

interface AgentTaskRead {
  id: string;
  name: string;
  description: string | null;
  goal_prompt: string;
}

interface OperationAgentTaskRead extends AgentTaskRead {
  output_contract: Record<string, unknown>;
}

async function fetchTasks(projectId: string): Promise<AgentTaskRead[] | null> {
  try {
    return await apiFetch<AgentTaskRead[]>(
      `/admin/pipelines/agent-tasks?project_id=${encodeURIComponent(projectId)}`,
    );
  } catch (err) {
    // A 403/404 means this caller cannot manage agent tasks in this
    // project; null (as opposed to an empty list) tells the picker to fall
    // back to the read-only single-task view instead of claiming there is
    // nothing to pick from.
    if (err instanceof ApiRequestError) return null;
    return [];
  }
}

async function fetchReadOnlyTask(operationTypeId: string): Promise<OperationAgentTaskRead | null> {
  try {
    return await apiFetch<OperationAgentTaskRead>(
      `/ontology/operation-types/${encodeURIComponent(operationTypeId)}/agent-task`,
    );
  } catch {
    return null;
  }
}

export function AgentTaskPicker({
  projectId,
  operationTypeId,
  operationParameters,
  value,
  onChange,
}: {
  projectId: string;
  /** The action this picker belongs to, when it already exists. Lets a
   * caller who cannot list agent tasks still read the one already chosen. */
  operationTypeId?: string;
  /** This action's OWN declared parameters (``operation_type.parameter_schema``),
   * already available to any caller who can read the action. These are the
   * exact fields ``report_operation_result`` asks the agent to report back
   * once it runs -- the action's real, per-item output contract. When
   * present, the read-only view shows these instead of the agent task's
   * generic, reusable ``output_contract`` ("deliverable", "verification"),
   * which describes the task record, not what this specific action expects. */
  operationParameters?: OperationParameterForm[];
  value: unknown;
  onChange: (next: unknown) => void;
}) {
  const { t: i18nT, rich: i18nRich } = useI18n();
  const [tasks, setTasks] = useState<AgentTaskRead[] | null>(null);
  const [listForbidden, setListForbidden] = useState(false);
  const [readOnlyTask, setReadOnlyTask] = useState<OperationAgentTaskRead | null>(null);
  const [creating, setCreating] = useState(false);
  const selectedId = typeof value === "string" ? value : "";
  const selected = (tasks ?? []).find((task) => task.id === selectedId) ?? null;

  const reload = useCallback(() => {
    void fetchTasks(projectId).then((result) => {
      setTasks(result ?? []);
      setListForbidden(result === null);
    });
  }, [projectId]);
  useEffect(reload, [reload]);

  useEffect(() => {
    if (!listForbidden || !operationTypeId || !selectedId) {
      setReadOnlyTask(null);
      return;
    }
    let active = true;
    void fetchReadOnlyTask(operationTypeId).then((result) => {
      if (active) setReadOnlyTask(result);
    });
    return () => {
      active = false;
    };
  }, [listForbidden, operationTypeId, selectedId]);

  if (listForbidden) {
    return (
      <ReadOnlyAgentTaskView
        selectedId={selectedId}
        task={readOnlyTask}
        operationParameters={operationParameters}
      />
    );
  }

  return (
    <div className="space-y-1.5">
      <select
        value={selectedId}
        onChange={(event) => onChange(event.target.value || undefined)}
        className="h-9 w-full rounded-md border border-input bg-transparent px-3 text-sm outline-none dark:bg-input/30"
      >
        <option value="">{i18nT("Pick an agent task…")}</option>
        {(tasks ?? []).map((task) => (
          <option key={task.id} value={task.id}>
            {task.name}
          </option>
        ))}
      </select>
      {selected ? (
        <div className="rounded-md border border-border/60 bg-muted/20 p-2 text-caption leading-relaxed text-muted-foreground">
          {selected.goal_prompt.length > 400
            ? i18nT("{value0}…", { value0: selected.goal_prompt.slice(0, 400) })
            : selected.goal_prompt}
        </div>
      ) : null}
      {creating ? (
        <TaskCreator
          projectId={projectId}
          onClose={() => setCreating(false)}
          onCreated={(task) => {
            setCreating(false);
            reload();
            onChange(task.id);
          }}
        />
      ) : (
        <Button
          type="button"
          variant="outline"
          size="sm"
          className="h-7 gap-1 px-2 text-xs"
          onClick={() => setCreating(true)}
        >
          <IconPlus className="h-3.5 w-3.5" /> {i18nRich("New task")}
        </Button>
      )}
    </div>
  );
}

export function ReadOnlyAgentTaskView({
  selectedId,
  task,
  operationParameters,
}: {
  selectedId: string;
  task: OperationAgentTaskRead | null;
  operationParameters?: OperationParameterForm[];
}) {
  const { t: i18nT } = useI18n();
  // The action's own declared parameters ARE what `report_operation_result`
  // asks the agent to report back, so they are the real per-item output
  // contract for this action. Only fall back to the task's generic,
  // reusable output_contract (and label it as exactly that -- a task
  // contract, not this action's declared fields) when the action itself
  // declares no parameters at all.
  const hasOperationOutputFields = Boolean(operationParameters?.length);
  const genericOutputFields = task ? Object.keys(task.output_contract ?? {}) : [];

  if (!selectedId) {
    return (
      <div className="text-caption text-muted-foreground">
        {i18nT("No agent task chosen yet.")}
      </div>
    );
  }
  if (!task) {
    return (
      <div className="text-caption text-muted-foreground">
        {i18nT("Loading the agent task this action runs…")}
      </div>
    );
  }
  return (
    <div className="space-y-1.5 rounded-md border border-border/70 bg-muted/20 p-2.5">
      <div className="text-xs font-medium">{task.name}</div>
      {task.description ? (
        <div className="text-caption text-muted-foreground">{task.description}</div>
      ) : null}
      <div>
        <div className="mb-1 text-caption font-medium uppercase tracking-wide text-muted-foreground">
          {i18nT("Instructions")}
        </div>
        <div
          data-testid="agent-task-readonly-goal"
          className="max-h-64 overflow-y-auto whitespace-pre-wrap rounded-md border border-input p-2 text-caption leading-relaxed text-foreground"
        >
          {task.goal_prompt}
        </div>
      </div>
      {hasOperationOutputFields ? (
        <div>
          <div className="mb-1 text-caption font-medium uppercase tracking-wide text-muted-foreground">
            {i18nT("Declared output fields")}
          </div>
          <div className="flex flex-wrap gap-1">
            {(operationParameters ?? []).map((param) => (
              <span
                key={param.id}
                title={param.description || undefined}
                className="rounded border border-border/70 px-1.5 py-0.5 text-caption"
              >
                {param.label || param.name}
                {param.required ? " *" : ""}
              </span>
            ))}
          </div>
        </div>
      ) : genericOutputFields.length > 0 ? (
        <div>
          <div className="mb-1 text-caption font-medium uppercase tracking-wide text-muted-foreground">
            {i18nT("Agent task result contract")}
          </div>
          <p className="mb-1 text-caption text-muted-foreground">
            {i18nT(
              "This action declares no parameters of its own, so this is the reusable task's generic result shape, not a per-item output.",
            )}
          </p>
          <div className="flex flex-wrap gap-1">
            {genericOutputFields.map((field) => (
              <span
                key={field}
                className="rounded border border-border/70 px-1.5 py-0.5 text-caption"
              >
                {field}
              </span>
            ))}
          </div>
        </div>
      ) : null}
      <div className="text-caption text-muted-foreground">
        {i18nT("Read-only: you can see what this action runs but not change it.")}
      </div>
    </div>
  );
}

function TaskCreator({
  projectId,
  onClose,
  onCreated,
}: {
  projectId: string;
  onClose: () => void;
  onCreated: (task: AgentTaskRead) => void;
}) {
  const { t: i18nT, rich: i18nRich } = useI18n();
  const [name, setName] = useState("");
  const [goal, setGoal] = useState("");
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const clearGoalDraft = useSessionDraft(
    `agent-task-new-goal:${projectId}`,
    goal,
    setGoal,
  );
  const clearNameDraft = useSessionDraft(
    `agent-task-new-name:${projectId}`,
    name,
    setName,
  );

  async function save() {
    setSaving(true);
    setError(null);
    try {
      const task = await apiFetch<AgentTaskRead>(
        "/admin/pipelines/agent-tasks",
        {
          method: "POST",
          body: JSON.stringify({
            project_id: projectId,
            name,
            goal_prompt: goal,
          }),
        },
      );
      clearGoalDraft();
      clearNameDraft();
      onCreated(task);
    } catch (err) {
      setError(err instanceof Error ? err.message : defineSourceText("Create failed"));
    } finally {
      setSaving(false);
    }
  }

  const footered = useRegisterFooterSave({
    id: "agent-task-create",
    label: i18nT("Create task"),
    dirty: Boolean(name.trim() && goal.trim()),
    saving,
    save,
  });

  return (
    <div className="space-y-1.5 rounded-md border border-border/70 bg-muted/20 p-2.5">
      <Input
        value={name}
        onChange={(event) => setName(event.target.value)}
        placeholder={i18nT("Task name (e.g. Draft outreach emails)")}
        className="h-8 text-xs"
      />
      <textarea
        value={goal}
        onChange={(event) => setGoal(event.target.value)}
        rows={6}
        placeholder={i18nT(
          "What should the agent do each run? It sees every input wired into this step.",
        )}
        className="w-full rounded-md border border-input bg-transparent p-2 text-xs leading-relaxed outline-none dark:bg-input/30"
      />
      {error ? (
        <div className="text-caption text-destructive">{error}</div>
      ) : null}
      <div className="flex items-center gap-1.5">
        {footered ? null : (
          <Button
            type="button"
            size="sm"
            className="h-7 px-2 text-xs"
            disabled={saving || !name.trim() || !goal.trim()}
            onClick={() => void save()}
          >
            {saving ? (
              <IconLoader2 className="h-3.5 w-3.5 animate-spin" />
            ) : null}{" "}
            {i18nRich("Create task")}
          </Button>
        )}
        <Button
          type="button"
          variant="ghost"
          size="sm"
          className="h-7 px-2 text-xs"
          onClick={onClose}
        >
          {i18nT("Cancel")}
        </Button>
      </div>
    </div>
  );
}
