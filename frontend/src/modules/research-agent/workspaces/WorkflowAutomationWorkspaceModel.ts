
import { defineSourceText } from "@/lib/i18n";import {
  RUN_TERMINAL_STATUSES,
  type ManagedPipelineDefinition,
  type ManagedPipelineRunNodeRead,
  type ManagedPipelineRunRead,
} from "@/modules/pipelines/api";

export function workflowIdFrom(
  data: Record<string, unknown> | null,
): string | null {
  const raw =
    data?.workspace_id ??
    data?.workspaceId ??
    data?.workflow_id ??
    data?.definition_id;
  return typeof raw === "string" && raw.length > 0 ? raw : null;
}

export function warningText(warning: unknown): string {
  if (typeof warning === "string") return warning;
  if (!warning || typeof warning !== "object") return defineSourceText("Workflow warning");
  const record = warning as Record<string, unknown>;
  const message = record.message ?? record.detail ?? record.code;
  return typeof message === "string" ? message : defineSourceText("Workflow warning");
}

export function newestActiveRun(
  runs: ManagedPipelineRunRead[],
): ManagedPipelineRunRead | null {
  return runs.find((run) => !RUN_TERMINAL_STATUSES.has(run.status)) ?? null;
}

export function hasLiveRunInFlight(runs: ManagedPipelineRunRead[]): boolean {
  return newestActiveRun(runs) !== null;
}

export function activeRunNode(
  run: ManagedPipelineRunRead,
): ManagedPipelineRunNodeRead | null {
  return (
    run.nodes.find((node) => node.status === "running") ??
    run.nodes.find((node) => node.status === "awaiting_approval") ??
    run.nodes.find((node) => node.status === "pending") ??
    null
  );
}

export function runNodeDisplayName(
  definition: ManagedPipelineDefinition,
  runNode: ManagedPipelineRunNodeRead | null,
): string | null {
  if (!runNode) return null;
  return (
    definition.nodes.find((node) => node.node_key === runNode.node_key)
      ?.display_name ?? runNode.node_key
  );
}

export function runNodePhaseLabel(
  runNode: ManagedPipelineRunNodeRead | null,
): string | null {
  if (!runNode) return null;
  const phaseLabel = runNode.counts?.phase_label;
  if (typeof phaseLabel === "string" && phaseLabel.trim()) {
    return phaseLabel.trim();
  }
  if (runNode.status === "awaiting_approval") return defineSourceText("Waiting for approval");
  if (runNode.status === "pending") return defineSourceText("Waiting to start");
  return runNode.status === "running" ? defineSourceText("Running") : null;
}
