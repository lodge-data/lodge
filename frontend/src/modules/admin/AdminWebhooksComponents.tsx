/* eslint-disable react-refresh/only-export-components */
import {
  IconAlertTriangle,
  IconCircleCheck,
  IconCircleX,
  IconClock,
  IconLoader2,
  IconPlayerPause,
  IconSend,
} from "@tabler/icons-react";
import type { ReactNode } from "react";
import { ApiRequestError } from "@/api/client";
import { Button } from "@/components/ui/button";
import {
  Dialog,
  DialogClose,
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
import {
  SecretInput,
  TokenListInput,
  type TokenOption,
} from "./adminFormControls";
import { AdminMetricTile } from "./adminUxControls";
import { defineSourceText, useI18n, getActiveLocale } from "@/lib/i18n";

export interface Subscription {
  id: string;
  user_id: string;
  project_id: string | null;
  name: string;
  url: string;
  event_patterns: string[];
  enabled: boolean;
  last_delivered_at: string | null;
  last_error: string | null;
  created_at: string;
  updated_at: string;
}

export interface Delivery {
  id: string;
  subscription_id: string | null;
  event_id: string | null;
  url: string;
  attempt_count: number;
  last_status_code: number | null;
  last_error: string | null;
  sent_at: string | null;
  created_at: string;
  updated_at: string;
  status: "sent" | "failed" | "pending" | "poisoned";
}

export type DeliveryHealth = "healthy" | "attention" | "waiting" | "paused";

export function DeliveryPanel({
  deliveries,
  loading,
  onRetry,
}: {
  deliveries: Delivery[];
  loading: boolean;
  onRetry: (delivery: Delivery) => void;
}) {
  const { t: i18nT, rich: i18nRich } = useI18n();
  return (
    <div
      className="border-t border-border bg-muted/10 p-3"
      data-testid="webhook-deliveries"
    >
      {loading ? (
        <div className="text-xs text-muted-foreground">
          {i18nT("Loading delivery history...")}
        </div>
      ) : null}
      {!loading && deliveries.length === 0 ? (
        <div className="text-xs text-muted-foreground">
          {i18nT(
            "No event deliveries yet. Use Test to confirm the receiver now; real events appear here after the dispatcher sends them.",
          )}
        </div>
      ) : null}
      {deliveries.length ? (
        <div className="overflow-x-auto">
          <table className="w-full text-xs">
            <thead>
              <tr className="border-b border-border text-left text-caption uppercase text-muted-foreground">
                <th className="py-1 pr-3 font-medium">{i18nT("Result")}</th>
                <th className="py-1 pr-3 font-medium">{i18nT("Receiver")}</th>
                <th className="py-1 pr-3 font-medium">{i18nT("Attempts")}</th>
                <th className="py-1 pr-3 font-medium">{i18nT("When")}</th>
                <th className="py-1 text-right font-medium" />
              </tr>
            </thead>
            <tbody>
              {deliveries.map((delivery) => (
                <tr
                  key={delivery.id}
                  className="border-b border-border last:border-0"
                >
                  <td className="py-1.5 pr-3">
                    <StatusBadge delivery={delivery} />
                  </td>
                  <td className="max-w-[34ch] py-1.5 pr-3 text-muted-foreground">
                    <div className="truncate">{receiverMessage(delivery)}</div>
                  </td>
                  <td className="py-1.5 pr-3">{delivery.attempt_count}</td>
                  <td className="py-1.5 pr-3 text-muted-foreground">
                    {formatDateTime(delivery.sent_at ?? delivery.updated_at)}
                  </td>
                  <td className="py-1.5 text-right">
                    {delivery.status !== "sent" ? (
                      <Button
                        size="sm"
                        variant="ghost"
                        onClick={() => onRetry(delivery)}
                      >
                        <IconSend className="mr-1 h-3 w-3" />
                        {i18nRich("Retry")}
                      </Button>
                    ) : null}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      ) : null}
    </div>
  );
}

export function CreateWebhookDialog(props: {
  open: boolean;
  onOpenChange: (open: boolean) => void;
  creating: boolean;
  name: string;
  url: string;
  secret: string;
  patterns: string[];
  eventOptions: TokenOption[];
  onNameChange: (value: string) => void;
  onUrlChange: (value: string) => void;
  onSecretChange: (value: string) => void;
  onPatternsChange: (value: string[]) => void;
  onCreate: () => void;
}) {
  const { t: i18nT } = useI18n();
  return (
    <Dialog open={props.open} onOpenChange={props.onOpenChange}>
      <DialogContent data-testid="create-webhook-dialog">
        <DialogHeader>
          <DialogTitle>{i18nT("Register event receiver")}</DialogTitle>
          <DialogDescription>
            {i18nT(
              "Send signed Lodge events to an external automation or integration endpoint.",
            )}
          </DialogDescription>
        </DialogHeader>
        <div className="space-y-2">
          <label className="text-xs text-muted-foreground">
            {i18nT("Receiver name")}
          </label>
          <Input
            value={props.name}
            onChange={(event) => props.onNameChange(event.target.value)}
            placeholder={i18nT("Zapier intake")}
            data-testid="webhook-name"
          />
          <label className="text-xs text-muted-foreground">
            {i18nT("Receiver URL")}
          </label>
          <Input
            value={props.url}
            onChange={(event) => props.onUrlChange(event.target.value)}
            placeholder="https://hooks.example.com/lodge"
            data-testid="webhook-url"
          />
          <SecretInput
            id="webhook-secret"
            label={defineSourceText("Signing secret")}
            value={props.secret}
            onChange={props.onSecretChange}
            minLength={16}
            placeholder={i18nT("Generate or paste the receiver secret")}
            data-testid="webhook-secret"
          />
          <TokenListInput
            id="webhook-patterns"
            label={defineSourceText("Events to send")}
            value={props.patterns}
            onChange={props.onPatternsChange}
            options={props.eventOptions}
            placeholder={i18nT("asset.*, project.created, webhook.test")}
            data-testid="webhook-patterns"
          />
        </div>
        <DialogFooter>
          <DialogClose asChild>
            <Button variant="outline" disabled={props.creating}>
              {i18nT("Cancel")}
            </Button>
          </DialogClose>
          <Button
            onClick={props.onCreate}
            disabled={props.creating}
            data-testid="webhook-create-confirm"
          >
            {props.creating ? (
              <IconLoader2 className="mr-1 h-3.5 w-3.5 animate-spin" />
            ) : null}{" "}
            {i18nT("{value0} Register", { value0: " " })}
          </Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  );
}

export function RotatedSecretDialog({
  rotatedSecret,
  onClose,
}: {
  rotatedSecret: { name: string; secret: string } | null;
  onClose: () => void;
}) {
  const { t: i18nT } = useI18n();
  return (
    <Dialog
      open={rotatedSecret !== null}
      onOpenChange={(open) => !open && onClose()}
    >
      <DialogContent>
        <DialogHeader>
          <DialogTitle>{i18nT("Signing secret rotated")}</DialogTitle>
          <DialogDescription>
            {i18nT(
              "Update the receiver before sending new deliveries for {value0} {value1}.",
              { value0: " ", value1: rotatedSecret?.name },
            )}
          </DialogDescription>
        </DialogHeader>
        {rotatedSecret ? (
          <SecretInput
            id="rotated-webhook-secret"
            label={defineSourceText("New signing secret")}
            value={rotatedSecret.secret}
            onChange={() => undefined}
            showGenerate={false}
            readOnly
          />
        ) : null}
        <DialogFooter>
          <DialogClose asChild>
            <Button>{i18nT("Done")}</Button>
          </DialogClose>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  );
}

export function SummaryTile({
  label,
  value,
}: {
  label: string;
  value: number;
  tone?: "good" | "bad";
}) {
  return <AdminMetricTile label={label} value={value} />;
}

export function EmptyState({ text }: { text: string }) {
  return (
    <div className="rounded border border-dashed border-border py-10 text-center text-sm text-muted-foreground">
      {text}
    </div>
  );
}

export function HealthBadge({ health }: { health: DeliveryHealth }) {
  const config = {
    healthy: {
      icon: IconCircleCheck,
      text: defineSourceText("Delivering"),
      className: "text-emerald-600",
    },
    attention: {
      icon: IconAlertTriangle,
      text: defineSourceText("Needs attention"),
      className: "text-rose-600",
    },
    waiting: {
      icon: IconClock,
      text: defineSourceText("Waiting for events"),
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

export function IconButton({
  label,
  icon,
  onClick,
  disabled,
}: {
  label: string;
  icon: ReactNode;
  onClick: () => void;
  disabled?: boolean;
}) {
  return (
    <Tooltip>
      <TooltipTrigger asChild>
        <Button
          size="icon"
          variant="ghost"
          aria-label={label}
          onClick={onClick}
          disabled={disabled}
        >
          {icon}
        </Button>
      </TooltipTrigger>
      <TooltipContent side="bottom" sideOffset={4}>
        {label}
      </TooltipContent>
    </Tooltip>
  );
}

export function deliveryHealth(sub: Subscription): DeliveryHealth {
  if (!sub.enabled) return "paused";
  if (sub.last_error) return "attention";
  if (sub.last_delivered_at) return "healthy";
  return "waiting";
}

export function eventLabel(patterns: string[]) {
  if (patterns.length === 1) return patterns[0];
  return defineSourceText("{value0} event filters", { value0: patterns.length });
}

export function errorMessage(err: unknown, fallback: string) {
  return err instanceof ApiRequestError
    ? err.message
    : err instanceof Error
      ? err.message
      : fallback;
}

function StatusBadge({ delivery }: { delivery: Delivery }) {
  const { t: i18nT, rich: i18nRich } = useI18n();
  if (delivery.status === "sent") {
    return (
      <span className="inline-flex items-center gap-1 text-emerald-600">
        <IconCircleCheck className="h-3 w-3" />
        {i18nRich("Accepted {value0}", {
          value0: delivery.last_status_code ?? "",
        })}
      </span>
    );
  }
  if (delivery.status === "pending") {
    return (
      <span className="inline-flex items-center gap-1 text-muted-foreground">
        <IconClock className="h-3 w-3" />
        {i18nRich("Queued")}
      </span>
    );
  }
  return (
    <span className="inline-flex items-center gap-1 text-rose-600">
      <IconCircleX className="h-3 w-3" />
      {delivery.status === "poisoned"
        ? i18nT("Stopped after retries")
        : i18nT("Rejected")}
    </span>
  );
}

function receiverMessage(delivery: Delivery) {
  if (delivery.last_error) return delivery.last_error;
  if (delivery.last_status_code) return defineSourceText("HTTP {value0}", { value0: delivery.last_status_code });
  return delivery.status === "pending"
    ? defineSourceText("Waiting for dispatcher")
    : defineSourceText("No receiver response");
}

function formatDateTime(value: string | null) {
  return value ? new Date(value).toLocaleString(getActiveLocale()) : "-";
}
