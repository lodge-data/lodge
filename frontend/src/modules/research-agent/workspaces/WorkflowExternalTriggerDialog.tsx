import {
  IconCopy,
  IconLoader2,
  IconPlayerPlay,
  IconRefresh,
} from "@tabler/icons-react";
import { useEffect, useState, type ReactNode } from "react";
import { toast } from "sonner";

import { Button } from "@/components/ui/button";
import { CompactIconButton } from "@/components/ui/compact-icon-button";
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog";
import {
  getExternalTriggerStatus,
  listExternalTriggerDeliveries,
  rotateExternalTriggerSecret,
  testExternalTrigger,
  type ExternalTriggerDelivery,
  type ExternalTriggerProvision,
  type ExternalTriggerStatus,
  type ManagedPipelineTriggerRead,
} from "@/modules/pipelines/api";
import { defineSourceText, useI18n } from "@/lib/i18n";

export function WorkflowExternalTriggerDialog({
  trigger,
  open,
  onOpenChange,
  onTestStarted,
}: {
  trigger: ManagedPipelineTriggerRead;
  open: boolean;
  onOpenChange: (open: boolean) => void;
  onTestStarted: (runId: string) => void;
}) {
  const { t: i18nT, rich: i18nRich } = useI18n();
  const [status, setStatus] = useState<ExternalTriggerStatus | null>(null);
  const [provision, setProvision] = useState<ExternalTriggerProvision | null>(
    null,
  );
  const [deliveries, setDeliveries] = useState<ExternalTriggerDelivery[]>([]);
  const [loading, setLoading] = useState(false);

  useEffect(() => {
    if (!open) return;
    const timer = window.setTimeout(() => {
      setLoading(true);
      Promise.all([
        getExternalTriggerStatus(trigger.id),
        listExternalTriggerDeliveries(trigger.id),
      ])
        .then(([nextStatus, nextDeliveries]) => {
          setStatus(nextStatus);
          setDeliveries(nextDeliveries);
        })
        .catch((error: unknown) =>
          toast.error(
            error instanceof Error
              ? error.message
              : i18nT("Failed to load external trigger"),
          ),
        )
        .finally(() => setLoading(false));
    }, 0);
    return () => window.clearTimeout(timer);
  }, [i18nT, open, trigger.id]);

  async function rotate() {
    setLoading(true);
    try {
      const next = await rotateExternalTriggerSecret(trigger.id);
      setProvision(next);
      setStatus(next);
      toast.success(
        status?.provisioned
          ? i18nT("Signing secret rotated")
          : i18nT("External trigger provisioned"),
      );
    } catch (error) {
      toast.error(
        error instanceof Error
          ? error.message
          : i18nT("Failed to provision trigger"),
      );
    } finally {
      setLoading(false);
    }
  }

  async function test() {
    setLoading(true);
    try {
      const result = await testExternalTrigger(trigger.id);
      onTestStarted(result.run_id);
      toast.success(i18nT("Branch event accepted"));
    } catch (error) {
      toast.error(
        error instanceof Error
          ? error.message
          : i18nT("External trigger test failed"),
      );
    } finally {
      setLoading(false);
    }
  }

  const endpointPath =
    status?.endpoint_path ?? `/api/external-triggers/${trigger.id}/events`;
  const endpoint =
    typeof window === "undefined"
      ? endpointPath
      : `${window.location.origin}${endpointPath}`;
  const payloadFields = externalPayloadFields(trigger.config.payload_schema);

  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent className="max-w-xl">
        <DialogHeader>
          <DialogTitle>{trigger.display_name}</DialogTitle>
          <DialogDescription>
            {i18nT(
              "Signed external events start this pipeline. Secrets are shown only when created or rotated.",
            )}
          </DialogDescription>
        </DialogHeader>
        <div className="space-y-3 text-xs">
          <CopyRow label={defineSourceText("Endpoint")} value={endpoint} />
          <div className="rounded border border-border p-2">
            <div className="font-medium">
              {i18nT("HMAC-SHA256 request contract")}
            </div>
            <div className="mt-1 text-muted-foreground">
              {i18nRich(
                "Sign <tag0>{value0}</tag0> and send it as <tag1>{value1}</tag1> with <tag2>{value2}</tag2> and <tag3>{value3}</tag3>.",
                {
                  // Protocol literals: the receiver matches these bytes
                  // exactly, so they are never translated.
                  value0: "timestamp.event-id.raw-body",
                  tag0: protocolCode,
                  value1: "X-Lodge-Signature: v1=<hex>",
                  tag1: protocolCode,
                  value2: "X-Lodge-Timestamp",
                  tag2: protocolCode,
                  value3: "X-Lodge-Event-Id",
                  tag3: protocolCode,
                },
              )}
            </div>
          </div>
          <div>
            <div className="mb-1 font-medium">
              {i18nT("Expected event fields")}
            </div>
            <div className="rounded border border-border">
              {payloadFields.map((field) => (
                <div
                  key={field.name}
                  className="grid grid-cols-[1fr_auto_auto] gap-2 border-b border-border px-2 py-1.5 last:border-b-0"
                >
                  <span>{field.name}</span>
                  <span className="text-muted-foreground">{field.type}</span>
                  <span className="text-muted-foreground">
                    {field.required ? i18nT("Required") : i18nT("Optional")}
                  </span>
                </div>
              ))}
            </div>
          </div>
          {provision ? (
            <div className="rounded border border-amber-500/40 bg-amber-500/10 p-2">
              <div className="font-medium">{i18nT("Copy this secret now")}</div>
              <CopyRow
                label={defineSourceText("Signing secret")}
                value={provision.secret}
              />
              <div className="text-muted-foreground">
                {i18nT("It will not be shown again.")}
              </div>
            </div>
          ) : (
            <div className="text-muted-foreground">
              {status?.provisioned
                ? i18nT("Provisioned · secret ending {value0}", {
                    value0: status.secret_hint,
                  })
                : i18nT("Not provisioned. This webhook cannot fire yet.")}
            </div>
          )}
          <div className="flex gap-2">
            <Button
              size="sm"
              className="h-7"
              onClick={() => void rotate()}
              disabled={loading}
            >
              {loading ? (
                <IconLoader2 className="h-3.5 w-3.5 animate-spin" />
              ) : (
                <IconRefresh className="h-3.5 w-3.5" />
              )}
              {status?.provisioned
                ? i18nT("Rotate secret")
                : i18nT("Provision")}
            </Button>
            <Button
              size="sm"
              variant="outline"
              className="h-7"
              onClick={() => void test()}
              disabled={loading}
            >
              <IconPlayerPlay className="h-3.5 w-3.5" />{" "}
              {i18nRich("Test sample event")}
            </Button>
          </div>
          <div>
            <div className="mb-1 font-medium">
              {i18nT("Recent accepted events")}
            </div>
            <div className="max-h-40 overflow-y-auto rounded border border-border">
              {deliveries.length ? (
                deliveries.map((delivery) => (
                  <div
                    key={delivery.id}
                    className="grid grid-cols-[1fr_auto] gap-2 border-b border-border px-2 py-1.5 last:border-b-0"
                  >
                    <span className="break-all">{delivery.event_id}</span>
                    <span className="text-muted-foreground">
                      {delivery.status}
                    </span>
                  </div>
                ))
              ) : (
                <div className="px-2 py-3 text-muted-foreground">
                  {i18nT("No external events received.")}
                </div>
              )}
            </div>
          </div>
        </div>
      </DialogContent>
    </Dialog>
  );
}

function protocolCode(chunks: ReactNode) {
  return <code className="break-all">{chunks}</code>;
}

function externalPayloadFields(value: unknown): Array<{
  name: string;
  type: string;
  required: boolean;
}> {
  if (value === null || typeof value !== "object" || Array.isArray(value))
    return [];
  const schema = value as Record<string, unknown>;
  const properties =
    schema.properties !== null &&
    typeof schema.properties === "object" &&
    !Array.isArray(schema.properties)
      ? (schema.properties as Record<string, unknown>)
      : {};
  const required = new Set(
    Array.isArray(schema.required)
      ? schema.required.map((item) => String(item))
      : [],
  );
  return Object.entries(properties).map(([name, definition]) => {
    const type =
      definition !== null &&
      typeof definition === "object" &&
      !Array.isArray(definition)
        ? String((definition as Record<string, unknown>).type || "value")
        : "value";
    return { name, type, required: required.has(name) };
  });
}

function CopyRow({ label, value }: { label: string; value: string }) {
  const { t: i18nT } = useI18n();
  return (
    <div className="flex min-w-0 items-start gap-2 rounded border border-border bg-muted/20 px-2 py-1.5">
      <span className="shrink-0 py-0.5 text-muted-foreground">{label}</span>
      <code className="min-w-0 flex-1 select-all break-all py-0.5">
        {value}
      </code>
      <CompactIconButton
        label={defineSourceText("Copy {value0}", { value0: label })}
        className="h-6 w-6"
        onClick={() =>
          void navigator.clipboard
            .writeText(value)
            .then(() =>
              toast.success(i18nT("{value0} copied", { value0: label })),
            )
        }
      >
        <IconCopy className="h-3.5 w-3.5" />
      </CompactIconButton>
    </div>
  );
}
