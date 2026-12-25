import type {
  ManagedPipelineDefinition,
  ManagedPipelineNodeRead,
  ManagedPipelineNodeTypeDefinition,
} from "../api";
import { PIPELINE_DOWNSTREAM_CONSUMER_KINDS } from "../managedPipelineTypes";
import { RunOrderSection } from "./RunOrderSection";
import { StaticInputAssetsSection } from "./StaticInputAssetsSection";
import { UpstreamLinkSection } from "./UpstreamLinkSection";

/**
 * THE inputs surface, identical on every step that can take things:
 * the canvas-wired upstream link for every consumer kind, plus the
 * optional attach-assets list wherever the node type actually accepts
 * static_input_assets. Inspectors mount this instead of hand-picking
 * sections, so no step ever misses its inputs UI.
 */
export function NodeInputsSections({
  definition,
  node,
  nodeTypeDefinition,
  onDefinitionUpdated,
}: {
  definition: ManagedPipelineDefinition;
  node: ManagedPipelineNodeRead;
  nodeTypeDefinition: ManagedPipelineNodeTypeDefinition | null;
  onDefinitionUpdated: (definition: ManagedPipelineDefinition) => void;
}) {
  const consumesUpstream = (
    PIPELINE_DOWNSTREAM_CONSUMER_KINDS as readonly string[]
  ).includes(node.node_type);
  const acceptsAttachedInputs = Boolean(
    nodeTypeDefinition?.optional_config?.includes("static_input_assets"),
  );
  return (
    <>
      {consumesUpstream ? (
        <UpstreamLinkSection
          definition={definition}
          node={node}
          onDefinitionUpdated={onDefinitionUpdated}
        />
      ) : null}
      <RunOrderSection
        definition={definition}
        node={node}
        onDefinitionUpdated={onDefinitionUpdated}
      />
      {acceptsAttachedInputs ? (
        <StaticInputAssetsSection
          definition={definition}
          node={node}
          onDefinitionUpdated={onDefinitionUpdated}
        />
      ) : null}
    </>
  );
}
