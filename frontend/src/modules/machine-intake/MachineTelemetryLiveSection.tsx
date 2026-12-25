import { Skeleton } from "@/components/ui/skeleton";
import { useI18n } from "@/lib/i18n";
import {
  InspectorFact,
  InspectorSection,
} from "@/modules/pipelines/inspectors/Inspector";
import {
  ingestUrl,
  intakePaths,
  rejectionReason,
  transportLabel,
  useIntakeFetch,
  type IntakeEndpoint,
  type IntakeRejectedMessage,
} from "./api";
import {
  IntakeCounters,
  IntakeHealthBadge,
  IntakeHealthDetail,
  LastMessageAge,
  RejectionReasonList,
} from "./IntakeHealth";
import { IssueGatewayToken } from "./IssueGatewayToken";

/** Live receiving status of a machine telemetry connector, in its pipeline
 *  step inspector: how data arrives, whether it is arriving, what was turned
 *  away and why, and the gateway token for HTTPS push. */
export function MachineTelemetryLiveSection({
  connectorId,
  connectorName,
}: {
  connectorId: string;
  connectorName: string;
}) {
  const { t: i18nT, formatRelativeTime, formatDateTime } = useI18n();
  const endpoint = useIntakeFetch<IntakeEndpoint>(
    intakePaths.endpoint(connectorId),
  );
  const rejections = useIntakeFetch<IntakeRejectedMessage[]>(
    intakePaths.rejections(connectorId),
  );

  if (!endpoint.data) {
    return (
      <InspectorSection label={i18nT("Live data")}>
        {endpoint.error ? (
          <p role="alert" className="text-xs text-destructive">
            {endpoint.error}
          </p>
        ) : (
          <div
            role="status"
            aria-label={i18nT("Loading live data status")}
            className="space-y-1.5"
          >
            {[0, 1, 2, 3].map((row) => (
              <Skeleton key={row} className="h-4 w-full" />
            ))}
          </div>
        )}
      </InspectorSection>
    );
  }
  const { health } = endpoint.data;
  const push = health.transport === "https_push";
  return (
    <InspectorSection label={i18nT("Live data")}>
      <div className="flex flex-wrap items-center gap-2">
        <IntakeHealthBadge health={health} />
        <span className="min-w-0 text-xs text-muted-foreground">
          <IntakeHealthDetail health={health} />
        </span>
      </div>
      <InspectorFact
        label={i18nT("How data arrives")}
        value={i18nT(transportLabel(health.transport))}
      />
      {push ? (
        <InspectorFact
          label={i18nT("Gateway posts to")}
          value={
            <code className="break-all text-xs">
              {ingestUrl(endpoint.data.ingest_path)}
            </code>
          }
          hint={i18nT(
            "Token {value0}… (the full token is shown only when issued)",
            {
              value0: health.token_prefix,
            },
          )}
        />
      ) : (
        <InspectorFact
          label={i18nT("Broker connection")}
          value={health.connection_state}
        />
      )}
      <InspectorFact
        label={i18nT("Last message")}
        value={<LastMessageAge health={health} />}
      />
      <InspectorFact
        label={i18nT("Messages")}
        value={<IntakeCounters health={health} />}
      />
      {Object.keys(health.rejection_counts).length > 0 ? (
        <InspectorFact
          label={i18nT("Not stored, by reason")}
          value={<RejectionReasonList counts={health.rejection_counts} />}
        />
      ) : null}
      {rejections.data && rejections.data.length > 0 ? (
        <InspectorFact
          label={i18nT("Recent (24 hours)")}
          value={
            <ul className="max-h-40 space-y-1 overflow-y-auto pr-1 text-xs">
              {rejections.data.map((item, index) => (
                <li
                  key={`${item.received_at}-${index}`}
                  className="min-w-0 break-words"
                >
                  <time
                    dateTime={item.received_at}
                    title={formatDateTime(item.received_at)}
                    className="text-muted-foreground"
                  >
                    {formatRelativeTime(item.received_at)}
                  </time>{" "}
                  <span>{i18nT(rejectionReason(item.code))}</span>{" "}
                  <code className="break-all text-muted-foreground">
                    {item.topic}
                  </code>
                </li>
              ))}
            </ul>
          }
        />
      ) : null}
      {push && endpoint.data.can_issue_token ? (
        <div className="pt-1">
          <IssueGatewayToken
            connectorId={connectorId}
            connectorName={connectorName}
            onIssued={endpoint.reload}
          />
        </div>
      ) : null}
    </InspectorSection>
  );
}
