import type { LocalizedText } from "@/lib/i18n";
import { memo } from "react";
import type { ReactNode } from "react";
import { Handle, Position, type NodeProps } from "@xyflow/react";
import { CanvasChip, CanvasNode, type CanvasTone } from "@/modules/canvas";
import { EntityTypeIcon } from "@/modules/admin/entityTypes/EntityTypeIcon";
import type { OperationsGraphNode } from "./operationsGraphModel";
import {
  statePillForName,
  statePillsForNames,
} from "./operationsWorkbenchModel";
import { defineText, defineSourceText, useI18n } from "@/lib/i18n";
const HANDLE_SLOTS = [
  { id: "top", top: "28%" },
  { id: "middle", top: "50%" },
  { id: "bottom", top: "72%" },
] as const;

/** An action is a verb the operator runs; an object is a noun it runs on; a
 *  world entity is referenced but not governed here. The rail says which. */
const KIND_TONE: Record<OperationsGraphNode["data"]["kind"], CanvasTone> = {
  action: "action",
  object: "primary",
  world: "neutral",
};

const KIND_LABEL: Record<OperationsGraphNode["data"]["kind"], LocalizedText> = {
  action: defineText("Action"),
  object: defineText("Object"),
  world: defineText("World"),
};

export const OperationsFlowNode = memo(function OperationsFlowNode({
  id,
  data,
}: NodeProps<OperationsGraphNode>) {
  const { t: i18nT, rich: i18nRich } = useI18n();
  const actionSourceStates = data.action
    ? statePillsForNames(
        data.targetType ?? null,
        data.action.allowed_source_states,
      )
    : [];
  const actionResultState = data.action?.resulting_state
    ? statePillForName(data.targetType ?? null, data.action.resulting_state)
    : null;
  return (
    <CanvasNode
      tone={KIND_TONE[data.kind]}
      eyebrow={i18nT(KIND_LABEL[data.kind])}
      title={data.displayName}
      title_={data.displayName}
      subtitle={i18nT(data.detail)}
      icon={
        data.object || data.world ? (
          <EntityTypeIcon
            icon={data.object?.icon ?? data.world?.icon}
            className="h-4 w-4"
          />
        ) : null
      }
      selected={data.selected}
      muted={data.kind === "world"}
      width={350}
      onClick={() => data.onSelect(id)}
    >
      {(["source", "target"] as const).map((type) =>
        (
          [
            [Position.Left, "left"],
            [Position.Right, "right"],
          ] as const
        ).map(([position, side]) =>
          HANDLE_SLOTS.map((slot) => (
            <Handle
              key={`${side}-${type}-${slot.id}`}
              id={`${side}-${slot.id}`}
              type={type}
              position={position}
              style={{ top: slot.top }}
            />
          )),
        ),
      )}

      {data.kind === "object" && data.object ? (
        <div className="flex flex-wrap gap-1">
          {data.object.states.length ? (
            data.object.states.map((state) => (
              <CanvasChip
                key={state.name}
                color={state.color}
                tone={state.terminal ? "success" : undefined}
              >
                {state.display_name}
              </CanvasChip>
            ))
          ) : (
            <span className="text-caption text-muted-foreground">
              {i18nRich("No states yet")}
            </span>
          )}
        </div>
      ) : null}

      {data.kind === "action" && data.action ? (
        <div className="space-y-1.5">
          <ActionRow label={defineSourceText("Runs in")}>
            {actionSourceStates.length ? (
              actionSourceStates.map((state) => (
                <CanvasChip key={state.name} color={state.color}>
                  {state.display_name}
                </CanvasChip>
              ))
            ) : (
              <CanvasChip>{i18nRich("Any state")}</CanvasChip>
            )}
          </ActionRow>
          <ActionRow label={defineSourceText("Result")}>
            {actionResultState ? (
              <CanvasChip color={actionResultState.color}>
                {actionResultState.display_name}
              </CanvasChip>
            ) : (
              <CanvasChip>{i18nRich("No state change")}</CanvasChip>
            )}
          </ActionRow>
          {data.action.requires_approval ? (
            <CanvasChip tone="warning">{i18nRich("Approval")}</CanvasChip>
          ) : null}
        </div>
      ) : null}

      {data.kind === "world" && data.world ? (
        <div className="text-caption text-muted-foreground">
          {i18nRich("Referenced by operational actions")}
        </div>
      ) : null}
    </CanvasNode>
  );
});

function ActionRow({
  label,
  children,
}: {
  label: string;
  children: ReactNode;
}) {
  return (
    <div className="flex flex-wrap items-center gap-1">
      <span className="font-mono text-[9.5px] text-muted-foreground/80">
        {label}
      </span>
      {children}
    </div>
  );
}
