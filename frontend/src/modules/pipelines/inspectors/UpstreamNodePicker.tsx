import { useI18n } from "@/lib/i18n";

import { eligibleUpstreamNodes } from "../pipelineDependencyGraph";
import { COMPACT_SELECT_CLASS } from "./inspectorConfigFields";
import { usePipelineStep } from "./pipelineStepContext";

/** An earlier step of this pipeline, named by its label. Steps that already
 *  depend on this one are left out, since choosing one would form a loop. */
export function UpstreamNodePicker({
  label,
  value,
  onChange,
  emptyLabel,
}: {
  label: string;
  value: unknown;
  onChange: (next: unknown) => void;
  /** What choosing no step means, when the schema says. */
  emptyLabel?: string;
}) {
  const { t: i18nT } = useI18n();
  const step = usePipelineStep();
  const current = step?.definition.nodes.find((node) => node.node_key === step.nodeKey);
  if (!step || !current) {
    return (
      <p className="text-xs text-muted-foreground">
        {i18nT("Choose a step from the pipeline editor.")}
      </p>
    );
  }
  const options = eligibleUpstreamNodes(step.definition, current);
  const chosen = typeof value === "string" ? value : "";
  const missing = chosen !== "" && !options.some((node) => node.node_key === chosen);
  return (
    <select
      aria-label={label}
      value={chosen}
      onChange={(event) => onChange(event.target.value || undefined)}
      className={COMPACT_SELECT_CLASS}
    >
      <option value="">{emptyLabel ?? i18nT("No step")}</option>
      {missing ? (
        <option value={chosen}>{i18nT("A step no longer in this pipeline")}</option>
      ) : null}
      {options.map((node) => (
        <option key={node.node_key} value={node.node_key}>
          {node.display_name}
        </option>
      ))}
    </select>
  );
}
