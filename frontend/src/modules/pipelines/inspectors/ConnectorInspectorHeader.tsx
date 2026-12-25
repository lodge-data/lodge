import { IconPlug } from "@tabler/icons-react";

import { ConnectorLogo } from "@/modules/admin/connectors/ConnectorLogo";

import {
  InspectorHeader,
  InspectorSubtitle,
  InspectorTitle,
} from "./Inspector";
import { StatusBadge } from "./ConnectorInspectorRunSection";
import { humanConnectorType } from "./connectorInspectorRuntime";
import type { AdminConnector, ConnectorTypeSpec } from "@/api/types";
import { useI18n } from "@/lib/i18n";

export function ConnectorInspectorHeader({
  connector,
  spec,
  shellConnectorType,
  displayName,
}: {
  connector: AdminConnector | null;
  spec: ConnectorTypeSpec | null;
  shellConnectorType: string | null;
  displayName: string;
}) {
  const { t: i18nT } = useI18n();
  return (
    <InspectorHeader>
      {connector?.connector_type || shellConnectorType ? (
        <ConnectorLogo
          connectorType={connector?.connector_type ?? shellConnectorType ?? ""}
          size={18}
          className="rounded-sm bg-white p-[1px]"
        />
      ) : (
        <IconPlug className="h-4 w-4" aria-hidden />
      )}
      <div className="flex-1 min-w-0">
        <InspectorTitle>
          {connector?.display_name ?? spec?.display_name ?? displayName}
        </InspectorTitle>
        <InspectorSubtitle>
          {connector
            ? i18nT("Pulls data from {value0}", {
                value0: humanConnectorType(connector.connector_type),
              })
            : shellConnectorType
              ? i18nT("{value0} · not connected yet", {
                  value0: humanConnectorType(shellConnectorType),
                })
              : i18nT("Pulls data from a connection")}
        </InspectorSubtitle>
      </div>
      {connector && <StatusBadge status={connector.status} />}
    </InspectorHeader>
  );
}
