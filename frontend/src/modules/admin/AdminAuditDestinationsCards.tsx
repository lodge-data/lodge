import {
  IconAlertTriangle,
  IconCircleCheck,
  IconClock,
  IconEdit,
  IconPlayerPause,
  IconPlayerPlay,
  IconSend,
  IconTrash,
} from "@tabler/icons-react";
import type { ReactNode } from "react";
import { Button } from "@/components/ui/button";
import {
  type AuditDestination,
  destinationKindLabel,
  formatDate,
  scopeLabel,
  statusHealth,
} from "./AdminAuditDestinationsComponents";
import { AdminMetricTile } from "./adminUxControls";
import { ActionTooltip } from "./UserManagementComponents";
import { defineSourceText, useI18n } from "@/lib/i18n";

export function AuditStreamingSummary({
  destinations,
}: {
  destinations: AuditDestination[];
}) {
  const { t: i18nT } = useI18n();
  const enabled = destinations.filter(
    (destination) => destination.enabled,
  ).length;
  const failing = destinations.filter(
    (destination) => destination.last_delivery_status === "failure",
  ).length;
  const healthy = destinations.filter(
    (destination) =>
      destination.enabled && destination.last_delivery_status === "success",
  ).length;
  const answer =
    destinations.length === 0
      ? "Audit streaming is not configured"
      : failing > 0
        ? "Audit streaming needs attention"
        : enabled === 0
          ? "Audit streaming is paused"
          : "Audit streaming is configured";

  return (
    <div className="grid gap-3 border-b border-border bg-muted/20 p-3 md:grid-cols-[minmax(0,1fr)_auto]">
      <div>
        <div className="text-xs font-semibold text-muted-foreground">
          {i18nT("Operational answer")}
        </div>
        <div className="mt-1 text-xl font-semibold text-foreground">
          {answer}
        </div>
        <p className="mt-1 max-w-3xl text-sm text-muted-foreground">
          {i18nT(
            "Stream immutable Lodge audit events to your SIEM or security intake. Delivery is best-effort after the audit row is written, so failures here do not weaken the audit log itself.",
          )}
        </p>
      </div>
      <div className="grid min-w-72 grid-cols-3 gap-2">
        <SummaryTile label={defineSourceText("Enabled")} value={enabled} />
        <SummaryTile
          label={defineSourceText("Delivering")}
          value={healthy}
          tone="good"
        />
        <SummaryTile
          label={defineSourceText("Failing")}
          value={failing}
          tone={failing ? "bad" : undefined}
        />
      </div>
    </div>
  );
}

function SummaryTile({
  label,
  value,
}: {
  label: string;
  value: number;
  tone?: "good" | "bad";
}) {
  return <AdminMetricTile label={label} value={value} />;
}

export function DestinationCard({
  destination,
  testing,
  onEdit,
  onTest,
  onToggle,
  onDelete,
  canManage,
}: {
  destination: AuditDestination;
  testing: boolean;
  /** Whether the caller may test, edit, pause, or delete this destination. */
  canManage: boolean;
  onEdit: (destination: AuditDestination) => void;
  onTest: (destination: AuditDestination) => void;
  onToggle: (destination: AuditDestination) => void;
  onDelete: (destination: AuditDestination) => void;
}) {
  const { t: i18nT } = useI18n();
  return (
    <article className="rounded border border-border bg-background p-3">
      <div className="flex flex-wrap items-start justify-between gap-3">
        <div className="min-w-0">
          <div className="flex flex-wrap items-center gap-2">
            <h2 className="truncate text-sm font-semibold text-foreground">
              {destination.name}
            </h2>
            <HealthBadge destination={destination} />
            <span className="rounded bg-muted px-1.5 py-0.5 text-caption text-muted-foreground">
              {destinationKindLabel(destination.kind)}
            </span>
          </div>
          <div className="mt-1 truncate font-mono text-xs text-muted-foreground">
            {destination.url}
          </div>
        </div>
        {canManage && (
          <div className="flex items-center gap-1">
            <CardAction
              label={defineSourceText("Send test payload")}
              onClick={() => onTest(destination)}
              disabled={testing}
            >
              <IconSend className="h-4 w-4" />
            </CardAction>
            <CardAction
              label={defineSourceText("Edit destination")}
              onClick={() => onEdit(destination)}
            >
              <IconEdit className="h-4 w-4" />
            </CardAction>
            <CardAction
              label={
                destination.enabled
                  ? defineSourceText("Pause delivery")
                  : defineSourceText("Resume delivery")
              }
              onClick={() => onToggle(destination)}
            >
              {destination.enabled ? (
                <IconPlayerPause className="h-4 w-4" />
              ) : (
                <IconPlayerPlay className="h-4 w-4" />
              )}
            </CardAction>
            <CardAction
              label={defineSourceText("Delete destination")}
              onClick={() => onDelete(destination)}
            >
              <IconTrash className="h-4 w-4" />
            </CardAction>
          </div>
        )}
      </div>
      <div className="mt-3 grid gap-2 text-xs md:grid-cols-4">
        <Fact label={i18nT("Scope")} value={scopeLabel(destination, i18nT)} />
        <Fact
          label={defineSourceText("Last delivery")}
          value={formatDate(destination.last_delivery_at)}
        />
        <Fact
          label={defineSourceText("Auth")}
          value={
            destination.auth_header_set
              ? (destination.auth_header_name ?? defineSourceText("Configured"))
              : defineSourceText("No auth header")
          }
        />
        <Fact
          label={defineSourceText("Signing secret")}
          value={destination.hmac_secret_hint || defineSourceText("Stored")}
          mono
        />
      </div>
      {destination.last_error ? (
        <div className="mt-3 rounded border border-rose-500/30 bg-rose-500/10 px-3 py-2 text-xs text-rose-700 dark:text-rose-300">
          {destination.last_error}
        </div>
      ) : null}
    </article>
  );
}

function CardAction({
  label,
  onClick,
  disabled,
  children,
}: {
  label: string;
  onClick: () => void;
  disabled?: boolean;
  children: ReactNode;
}) {
  return (
    <ActionTooltip label={label}>
      <Button
        size="icon"
        variant="ghost"
        onClick={onClick}
        disabled={disabled}
        aria-label={label}
      >
        {children}
      </Button>
    </ActionTooltip>
  );
}

function HealthBadge({ destination }: { destination: AuditDestination }) {
  const health = statusHealth(destination);
  const config = {
    healthy: {
      icon: IconCircleCheck,
      text: destination.last_delivery_http_code
        ? defineSourceText("Delivering · HTTP {value0}", {
            value0: destination.last_delivery_http_code,
          })
        : defineSourceText("Delivering"),
      className: "text-emerald-600",
    },
    attention: {
      icon: IconAlertTriangle,
      text: defineSourceText("Delivery failing"),
      className: "text-rose-600",
    },
    waiting: {
      icon: IconClock,
      text: defineSourceText("Waiting for first event"),
      className: "text-muted-foreground",
    },
    paused: {
      icon: IconPlayerPause,
      text: defineSourceText("Paused"),
      className: "text-muted-foreground",
    },
  }[health];
  const Icon = config.icon;
  return (
    <span
      className={`inline-flex items-center gap-1 rounded bg-muted px-1.5 py-0.5 text-caption ${config.className}`}
    >
      <Icon className="h-3 w-3" />
      {config.text}
    </span>
  );
}

function Fact({
  label,
  value,
  mono,
}: {
  label: string;
  value: string;
  mono?: boolean;
}) {
  return (
    <div className="min-w-0 rounded border border-border bg-muted/20 px-2 py-1.5">
      <div className="text-caption uppercase tracking-wide text-muted-foreground">
        {label}
      </div>
      <div className={`truncate text-foreground ${mono ? "font-mono" : ""}`}>
        {value}
      </div>
    </div>
  );
}
