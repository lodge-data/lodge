import {
  IconBox,
  IconFileText,
  IconMovie,
  IconSettings,
  type TablerIcon,
} from "@tabler/icons-react";
import { createElement } from "react";

import { ConnectorLogo } from "@/modules/admin/connectors/ConnectorLogo";
import {
  AnalysisLogo,
  ConnectorLogo as ConnectorAssetLogo,
  ExaLogo,
  NominatimLogo,
  PythonLogo,
  SqlLogo,
} from "@/modules/workspace/runtimeLogos";

import type { ManagedPipelineNodeTypeDefinition } from "./api";
import {
  AgentTaskLogo,
  DataTableMaterializeLogo,
  NotificationLogo,
  OntologyQueryLogo,
  OperationExecuteLogo,
  OperationProposeLogo,
  OperationReportLogo,
  QualityCheckLogo,
  StreamAnalyticsLogo,
  WebhookLogo,
  FunctionLogo,
} from "./pipelineStepLogos";

const PIPELINE_ICON_BY_NAME: Record<string, TablerIcon> = {
  activity: StreamAnalyticsLogo,
  "ai-agent": AgentTaskLogo,
  analysis: AnalysisLogo,
  bell: NotificationLogo,
  bot: AgentTaskLogo,
  brain: AgentTaskLogo,
  compass: OntologyQueryLogo,
  code: FunctionLogo,
  database: DataTableMaterializeLogo,
  exa: ExaLogo,
  "file-text": IconFileText,
  "git-branch": AnalysisLogo,
  "list-checks": OperationReportLogo,
  network: OntologyQueryLogo,
  nominatim: NominatimLogo,
  play: OperationExecuteLogo,
  plug: ConnectorAssetLogo,
  send: OperationProposeLogo,
  python: PythonLogo,
  "quality-check": QualityCheckLogo,
  settings: IconSettings,
  sparkles: QualityCheckLogo,
  sql: SqlLogo,
  transform: SqlLogo,
  video: IconMovie,
  webhook: WebhookLogo,
};

export function PipelineNodeTypeLogo({
  nodeTypeDefinition,
  connectorType,
  className = "h-3.5 w-3.5",
  connectorClassName = "rounded-sm bg-white p-[1px]",
  connectorSize = 18,
}: {
  nodeTypeDefinition?: ManagedPipelineNodeTypeDefinition | null;
  connectorType?: string | null;
  className?: string;
  connectorClassName?: string;
  connectorSize?: number;
}) {
  const concreteConnectorType =
    nodeTypeDefinition?.category === "connector"
      ? (nodeTypeDefinition.concrete_type ?? connectorType ?? null)
      : connectorType;
  if (concreteConnectorType) {
    return (
      <ConnectorLogo
        connectorType={concreteConnectorType}
        size={connectorSize}
        className={connectorClassName}
      />
    );
  }

  return createElement(iconForPipelineNodeType(nodeTypeDefinition), {
    className,
    "aria-hidden": true,
  });
}

function iconForPipelineNodeType(
  nodeTypeDefinition?: ManagedPipelineNodeTypeDefinition | null,
): TablerIcon {
  const iconName = nodeTypeDefinition?.icon;
  return iconName ? (PIPELINE_ICON_BY_NAME[iconName] ?? IconBox) : IconBox;
}
