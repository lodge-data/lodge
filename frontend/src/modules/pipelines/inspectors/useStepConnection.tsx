import { useEffect, useMemo, useRef, useState } from "react";
import { toast } from "sonner";
import { apiFetch, ApiRequestError } from "@/api/client";
import { Button } from "@/components/ui/button";
import { useContextualConnection } from "@/modules/admin/connectors/useContextualConnection";
import {
  parseConnectionRequirement,
  type ConnectionRequirement,
} from "@/modules/admin/connectors/contextualConnection";
import { defineSourceText } from "@/lib/i18n";
import { InspectorSection } from "./Inspector";
import {
  pipelineNodeToSpec,
  updateManagedPipelineDefinition,
  type ManagedPipelineDefinition,
  type ManagedPipelineNodeRead,
} from "../api";

function inferredRequirement(
  node: ManagedPipelineNodeRead,
  provider?: string,
): ConnectionRequirement | null {
  const config = node.config ?? {};
  if (node.node_type === "connector_write") {
    if (
      typeof config.connector_type !== "string" ||
      typeof config.record_type !== "string"
    )
      return null;
    return {
      connector_type: config.connector_type,
      actions: [
        `${config.connector_type}.${config.record_type}.${config.operation ?? "create"}`,
      ],
      background: false,
    };
  }
  if (node.node_type === "notification" && config.provider === "gmail") {
    return {
      connector_type: "gmail",
      actions: ["gmail.send"],
      background: false,
    };
  }
  const type =
    typeof config.connector_type === "string"
      ? config.connector_type
      : provider;
  return node.node_type === "connector_sync" && type
    ? { connector_type: type, actions: ["read"], background: false }
    : null;
}

export function stepConnectionRequirement(
  node: ManagedPipelineNodeRead,
  provider?: string,
): ConnectionRequirement | null {
  const raw = node.config?.connection;
  const declared =
    raw && typeof raw === "object"
      ? parseConnectionRequirement({ ...raw, background: false })
      : null;
  const inferred = inferredRequirement(node, provider);
  if (inferred && declared)
    return {
      ...inferred,
      actions: [...new Set([...inferred.actions, ...declared.actions])],
    };
  return inferred ?? declared;
}

export function useStepConnection({
  definition,
  node,
  provider,
  onDefinitionUpdated,
  onRunStep,
  hasUnsavedChanges = false,
}: {
  definition?: ManagedPipelineDefinition;
  node?: ManagedPipelineNodeRead;
  provider?: string;
  hasUnsavedChanges?: boolean;
  onDefinitionUpdated?: (definition: ManagedPipelineDefinition) => void;
  onRunStep: () => void;
}) {
  const connection = useContextualConnection(definition?.project_id ?? "");
  const requirement = useMemo(
    () => (node ? stepConnectionRequirement(node, provider) : null),
    [node, provider],
  );
  const controller = useRef<AbortController | null>(null);
  const [busy, setBusy] = useState(false);
  useEffect(() => () => controller.current?.abort(), [node?.node_key]);

  const connect = async (run: boolean) => {
    if (!requirement || !definition || !node || !onDefinitionUpdated) {
      if (run) onRunStep();
      return;
    }
    if (hasUnsavedChanges) {
      toast.info(
        defineSourceText(
          "Save your step settings before changing its connection.",
        ),
      );
      return;
    }
    if (controller.current) return;
    const abort = new AbortController();
    controller.current = abort;
    setBusy(true);
    try {
      const needed = {
        ...requirement,
        background: !run && definition.triggers_enabled,
      };
      if (run) {
        try {
          await apiFetch("/connectors/check-access", {
            method: "POST",
            signal: abort.signal,
            body: JSON.stringify({
              ...needed,
              project_id: definition.project_id,
              connector_id: node.config?.connector_id ?? null,
            }),
          });
          if (!abort.signal.aborted) onRunStep();
          return;
        } catch (error) {
          if (
            !(error instanceof ApiRequestError) ||
            error.status !== 409 ||
            (error.rawDetail as { code?: string } | null)?.code !==
              "connection_required"
          )
            throw error;
        }
      }
      const connectorId = await (run ? connection.prompt : connection.request)(
        needed,
        abort.signal,
      );
      if (!connectorId || abort.signal.aborted) return;
      await apiFetch("/connectors/check-access", {
        method: "POST",
        signal: abort.signal,
        body: JSON.stringify({
          ...needed,
          project_id: definition.project_id,
          connector_id: connectorId,
        }),
      });
      const current = await apiFetch<ManagedPipelineDefinition>(
        `/admin/pipelines/definitions/${definition.id}`,
        { signal: abort.signal },
      );
      const currentNode = current.nodes.find(
        (item) => item.node_key === node.node_key,
      );
      if (
        !currentNode ||
        JSON.stringify(currentNode.config) !== JSON.stringify(node.config)
      ) {
        onDefinitionUpdated(current);
        throw new Error(
          defineSourceText(
            "This step changed during sign-in. Review it before connecting.",
          ),
        );
      }
      const nodes = current.nodes.map((item) => {
        const spec = pipelineNodeToSpec(item);
        return item.node_key === node.node_key
          ? { ...spec, config: { ...spec.config, connector_id: connectorId } }
          : spec;
      });
      const updated = await updateManagedPipelineDefinition(definition.id, {
        nodes,
      });
      if (abort.signal.aborted) return;
      onDefinitionUpdated(updated);
      // A repair changes the reviewed account. Keep Run explicit and let the
      // caller receive the new definition before it executes any outward action.
      toast.success(
        defineSourceText("Connection ready. Review the step, then run it."),
      );
    } catch (error) {
      if (!abort.signal.aborted)
        toast.error(
          error instanceof Error
            ? error.message
            : defineSourceText("Could not connect this step."),
        );
    } finally {
      if (controller.current === abort) controller.current = null;
      setBusy(false);
    }
  };
  const button =
    requirement && definition && node ? (
      <Button
        size="sm"
        variant="outline"
        disabled={busy}
        onClick={() => void connect(false)}
      >
        {node.config?.connector_id
          ? defineSourceText("Change account")
          : defineSourceText("Connect account")}
      </Button>
    ) : null;
  return {
    run: () => void connect(true),
    button,
    control: button ? (
      <InspectorSection label={defineSourceText("Account")}>
        <div className="flex items-center justify-between gap-3 rounded-md border border-border px-3 py-2 text-label">
          <span className="text-muted-foreground">
            {node?.config?.connector_id
              ? defineSourceText("This step uses a saved account.")
              : defineSourceText("Connect an account so this step can run.")}
          </span>
          {button}
        </div>
      </InspectorSection>
    ) : null,
    dialog: connection.dialog,
  };
}
