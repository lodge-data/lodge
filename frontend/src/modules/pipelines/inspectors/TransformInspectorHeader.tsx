import type { ComponentType } from "react";

import type { ManagedPipelineNodeTypeDefinition } from "../api";
import { PipelineNodeTypeLogo } from "../PipelineNodeRuntimeLogo";
import {
  InspectorHeader,
  InspectorSubtitle,
  InspectorTitle,
} from "./Inspector";

interface TransformInspectorHeaderProps {
  nodeTypeDefinition?: ManagedPipelineNodeTypeDefinition | null;
  fallbackLogo: ComponentType<{ className?: string; "aria-hidden"?: boolean }>;
  title: string;
  subtitle: string;
}

export function TransformInspectorHeader({
  nodeTypeDefinition,
  fallbackLogo: FallbackLogo,
  title,
  subtitle,
}: TransformInspectorHeaderProps) {
  return (
    <InspectorHeader>
      {nodeTypeDefinition ? (
        <PipelineNodeTypeLogo
          nodeTypeDefinition={nodeTypeDefinition}
          className="h-4 w-4"
        />
      ) : (
        <FallbackLogo className="h-4 w-4" aria-hidden />
      )}
      <div className="flex-1 min-w-0">
        <InspectorTitle>{title}</InspectorTitle>
        <InspectorSubtitle>{subtitle}</InspectorSubtitle>
      </div>
    </InspectorHeader>
  );
}
