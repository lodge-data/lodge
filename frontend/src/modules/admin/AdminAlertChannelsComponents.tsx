/* eslint-disable react-refresh/only-export-components */
import { IconLoader2 } from "@tabler/icons-react";

import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog";
import { Input } from "@/components/ui/input";
import {
  Tooltip,
  TooltipContent,
  TooltipTrigger,
} from "@/components/ui/tooltip";
import { formatRelativeAge } from "@/lib/format";
import { cn } from "@/lib/utils";
import { AdminMetricTile } from "./adminUxControls";
import { AuthHeaderInput, SecretInput } from "./adminFormControls";
import type {
  AlertChannel,
  AlertDelivery,
  Draft,
  Severity,
} from "./AdminAlertChannels";
import { defineSourceText, useI18n, getActiveLocale } from "@/lib/i18n";

const SEVERITIES: Severity[] = ["info", "warning", "critical"];

export function deliveryOk(delivery: AlertDelivery | null): boolean {
  if (!delivery?.sent_at || delivery.status_code === null) return false;
  return delivery.status_code >= 200 && delivery.status_code < 300;
}

export function ChannelCell({ channel }: { channel: AlertChannel }) {
  const { t: i18nT } = useI18n();
  const host = safeHost(channel.url);
  return (
    <div className="min-w-0">
      <div className="flex items-center gap-2">
        <span className="truncate font-medium">{channel.name}</span>
        <Badge variant={channel.enabled ? "secondary" : "outline"}>
          {channel.enabled ? i18nT("enabled") : i18nT("disabled")}
        </Badge>
        {channel.has_auth_token && (
          <Badge variant="outline">{i18nT("auth")}</Badge>
        )}
      </div>
      <div className="mt-1 truncate text-muted-foreground">{host}</div>
      {channel.description && (
        <div className="mt-1 truncate text-muted-foreground">
          {channel.description}
        </div>
      )}
    </div>
  );
}

export function DeliveryCell({ channel }: { channel: AlertChannel }) {
  const { t: i18nT } = useI18n();
  const delivery = channel.last_delivery;
  if (!delivery) {
    return (
      <span className="text-muted-foreground">{i18nT("Not tested yet")}</span>
    );
  }
  const ok = deliveryOk(delivery);
  return (
    <div className="min-w-0">
      <div
        className={cn(
          "font-medium",
          ok ? "text-emerald-700" : "text-destructive",
        )}
      >
        {ok ? i18nT("Delivered") : i18nT("Failed")}
      </div>
      <div className="truncate text-muted-foreground">
        {delivery.status_code ?? i18nT("network")} ·{" "}
        {formatRelativeAge(delivery.created_at)}
      </div>
      {delivery.error && (
        <div className="truncate text-destructive">{delivery.error}</div>
      )}
    </div>
  );
}

export function SeverityBadge({ severity }: { severity: Severity }) {
  const label =
    severity === "info"
      ? defineSourceText("all alerts")
      : severity === "warning"
        ? defineSourceText("warnings +")
        : defineSourceText("critical only");
  return <Badge variant="outline">{label}</Badge>;
}

export function ChannelDialog({
  draft,
  saving,
  onChange,
  onClose,
  onSubmit,
}: {
  draft: Draft | null;
  saving: boolean;
  onChange: (draft: Draft | null) => void;
  onClose: () => void;
  onSubmit: (e: React.FormEvent) => void;
}) {
  const { t: i18nT } = useI18n();
  return (
    <Dialog open={draft !== null} onOpenChange={(open) => !open && onClose()}>
      <DialogContent>
        <DialogHeader>
          <DialogTitle>
            {draft?.id
              ? i18nT("Edit alert channel")
              : i18nT("New alert channel")}
          </DialogTitle>
          <DialogDescription>
            {i18nT(
              "Route operational alerts to PagerDuty, Slack, Opsgenie, or any HTTPS webhook.",
            )}
          </DialogDescription>
        </DialogHeader>
        {draft && (
          <form
            id="alert-channel-form"
            className="flex flex-col gap-3"
            onSubmit={onSubmit}
          >
            <LabeledInput
              label={defineSourceText("Name")}
              value={draft.name}
              onChange={(name) => onChange({ ...draft, name })}
            />
            <LabeledInput
              label={defineSourceText("Webhook URL")}
              value={draft.url}
              onChange={(url) => onChange({ ...draft, url })}
            />
            <label className="flex flex-col gap-1 text-xs font-medium">
              {i18nT("Minimum severity")}
              <select
                value={draft.minSeverity}
                onChange={(e) =>
                  onChange({
                    ...draft,
                    minSeverity: e.target.value as Severity,
                  })
                }
                className="rounded border bg-background px-2 py-1.5 text-sm"
              >
                {SEVERITIES.map((severity) => (
                  <option key={severity} value={severity}>
                    {severity}
                  </option>
                ))}
              </select>
            </label>
            <SecretInput
              id="alert-channel-token"
              label={draft.id ? defineSourceText("New auth token") : defineSourceText("Auth token")}
              value={draft.authToken}
              onChange={(authToken) => onChange({ ...draft, authToken })}
              placeholder={
                draft.id
                  ? i18nT("Leave blank to keep current token")
                  : i18nT("Optional")
              }
            />
            <AuthHeaderInput
              id="alert-channel-header"
              value={draft.authHeaderName}
              onChange={(authHeaderName) =>
                onChange({ ...draft, authHeaderName })
              }
            />
            <LabeledInput
              label={defineSourceText("Description")}
              value={draft.description}
              onChange={(description) => onChange({ ...draft, description })}
              required={false}
            />
          </form>
        )}
        <DialogFooter>
          <Button variant="outline" onClick={onClose}>
            {i18nT("Cancel")}
          </Button>
          <Button type="submit" form="alert-channel-form" disabled={saving}>
            {saving && <IconLoader2 size={14} className="mr-1 animate-spin" />}{" "}
            {i18nT("{value0} Save", { value0: " " })}
          </Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  );
}

export function Metric({
  label,
  value,
  tone,
}: {
  label: string;
  value: number;
  tone?: "bad";
}) {
  return (
    <AdminMetricTile
      label={label}
      value={value.toLocaleString(getActiveLocale())}
      tone={tone === "bad" && value > 0 ? "bad" : "neutral"}
    />
  );
}

export function RowAction({
  label,
  children,
}: {
  label: string;
  children: React.ReactNode;
}) {
  return (
    <Tooltip>
      <TooltipTrigger asChild>{children}</TooltipTrigger>
      <TooltipContent side="bottom" sideOffset={4}>
        {label}
      </TooltipContent>
    </Tooltip>
  );
}

export const ActionTooltip = RowAction;

export function draftFromChannel(channel: AlertChannel): Draft {
  return {
    id: channel.id,
    name: channel.name,
    url: channel.url,
    description: channel.description ?? "",
    minSeverity: channel.min_severity,
    authToken: "",
    authHeaderName: channel.auth_header_name ?? "Authorization",
  };
}

export function sortValue(channel: AlertChannel, key: string): string {
  if (key === "status") {
    if (!channel.enabled) return "3-disabled";
    if (!channel.last_delivery) return "2-not-tested";
    return deliveryOk(channel.last_delivery) ? "0-ok" : "1-failed";
  }
  if (key === "severity") return channel.min_severity;
  return channel.name.toLowerCase();
}

function LabeledInput({
  label,
  value,
  onChange,
  required = true,
}: {
  label: string;
  value: string;
  onChange: (value: string) => void;
  required?: boolean;
}) {
  return (
    <label className="flex flex-col gap-1 text-xs font-medium">
      {label}
      <Input
        value={value}
        onChange={(e) => onChange(e.target.value)}
        required={required}
      />
    </label>
  );
}

function safeHost(url: string): string {
  try {
    const parsed = new URL(url);
    return parsed.host;
  } catch {
    return url;
  }
}
