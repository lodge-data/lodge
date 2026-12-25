import {
  IconChevronRight,
  IconKey,
  IconLoader2,
  IconPlayerPause,
  IconPlayerPlay,
  IconPlus,
  IconRefresh,
  IconSend,
  IconTrash,
  IconWebhook,
} from "@tabler/icons-react";
import { useCallback, useEffect, useMemo, useState } from "react";
import { useAdminCan } from "@/hooks/useAdminAccess";
import { toast } from "sonner";
import { apiFetch } from "@/api/client";
import { Button } from "@/components/ui/button";
import { Separator } from "@/components/ui/separator";
import { useConfirm } from "@/providers/ConfirmProvider";
import type { TokenOption } from "./adminFormControls";
import {
  CreateWebhookDialog,
  DeliveryPanel,
  EmptyState,
  HealthBadge,
  IconButton,
  RotatedSecretDialog,
  SummaryTile,
  deliveryHealth,
  errorMessage,
  eventLabel,
  type Delivery,
  type Subscription,
} from "./AdminWebhooksComponents";
import { defineSourceText, useI18n, defineText } from "@/lib/i18n";

interface WebhookEventTypesResponse {
  event_types: TokenOption[];
  pattern_suggestions: TokenOption[];
}

interface TestDeliveryResponse {
  status_code: number | null;
  error: string | null;
  signature: string;
}

export function AdminWebhooks() {
  // Creating or re-enabling a subscription chooses where every project's
  // events go, which the backend keeps administrator-only.
  const actorIsAdmin = useAdminCan().administrator;
  const { t: i18nT, rich: i18nRich } = useI18n();
  const confirm = useConfirm();
  const [subs, setSubs] = useState<Subscription[]>([]);
  const [deliveries, setDeliveries] = useState<Record<string, Delivery[]>>({});
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [expanded, setExpanded] = useState<string | null>(null);
  const [loadingDeliveries, setLoadingDeliveries] = useState<string | null>(
    null,
  );
  const [createOpen, setCreateOpen] = useState(false);
  const [newName, setNewName] = useState("");
  const [newUrl, setNewUrl] = useState("");
  const [newSecret, setNewSecret] = useState("");
  const [newPatterns, setNewPatterns] = useState<string[]>(["asset.*"]);
  const [eventOptions, setEventOptions] = useState<TokenOption[]>([]);
  const [creating, setCreating] = useState(false);
  const [busySub, setBusySub] = useState<string | null>(null);
  const [testingSub, setTestingSub] = useState<string | null>(null);
  const [rotatedSecret, setRotatedSecret] = useState<{
    name: string;
    secret: string;
  } | null>(null);

  const summary = useMemo(() => {
    const enabled = subs.filter((sub) => sub.enabled).length;
    const failing = subs.filter((sub) => sub.enabled && sub.last_error).length;
    const delivered = subs.filter((sub) => sub.last_delivered_at).length;
    return {
      total: subs.length,
      enabled,
      failing,
      waiting: Math.max(0, enabled - failing - delivered),
    };
  }, [subs]);

  const load = useCallback(async () => {
    setLoading(true);
    setError(null);
    try {
      setSubs(await apiFetch<Subscription[]>("/webhook-subscriptions"));
    } catch (err) {
      setError(errorMessage(err, "Failed to load webhooks"));
    } finally {
      setLoading(false);
    }
  }, []);

  const loadDeliveries = useCallback(async (subId: string) => {
    setLoadingDeliveries(subId);
    try {
      const rows = await apiFetch<Delivery[]>(
        `/webhook-subscriptions/${subId}/deliveries`,
      );
      setDeliveries((prev) => ({ ...prev, [subId]: rows }));
    } catch (err) {
      toast.error(errorMessage(err, "Failed to load delivery history"));
    } finally {
      setLoadingDeliveries(null);
    }
  }, []);

  useEffect(() => {
    load();
  }, [load]);

  useEffect(() => {
    let cancelled = false;
    async function loadEventTypes() {
      try {
        const data = await apiFetch<WebhookEventTypesResponse>(
          "/webhook-subscriptions/event-types",
        );
        if (!cancelled) {
          setEventOptions([...data.pattern_suggestions, ...data.event_types]);
        }
      } catch (err) {
        if (!cancelled) toast.error(errorMessage(err, "Failed to load events"));
      }
    }
    loadEventTypes();
    return () => {
      cancelled = true;
    };
  }, []);

  const toggleExpand = useCallback(
    (subId: string) => {
      if (expanded === subId) {
        setExpanded(null);
        return;
      }
      setExpanded(subId);
      loadDeliveries(subId);
    },
    [expanded, loadDeliveries],
  );

  const handleCreate = useCallback(async () => {
    const name = newName.trim();
    const url = newUrl.trim();
    const patterns = newPatterns
      .map((pattern) => pattern.trim())
      .filter(Boolean);
    if (!name || !url || !newSecret || patterns.length === 0) {
      toast.error(
        i18nT("Name, URL, signing secret, and at least one event are required"),
      );
      return;
    }
    if (newSecret.length < 16) {
      toast.error(i18nT("Signing secret must be at least 16 characters"));
      return;
    }
    setCreating(true);
    try {
      await apiFetch("/webhook-subscriptions", {
        method: "POST",
        body: JSON.stringify({
          name,
          url,
          secret: newSecret,
          event_patterns: patterns,
          enabled: true,
        }),
      });
      setCreateOpen(false);
      setNewName("");
      setNewUrl("");
      setNewSecret("");
      setNewPatterns(["asset.*"]);
      toast.success(i18nT("Webhook registered"));
      load();
    } catch (err) {
      toast.error(errorMessage(err, "Create failed"));
    } finally {
      setCreating(false);
    }
  }, [i18nT, load, newName, newPatterns, newSecret, newUrl]);

  const handleToggleEnabled = useCallback(
    async (sub: Subscription) => {
      setBusySub(sub.id);
      try {
        await apiFetch(`/webhook-subscriptions/${sub.id}`, {
          method: "PATCH",
          body: JSON.stringify({ enabled: !sub.enabled }),
        });
        toast.success(
          !sub.enabled ? i18nT("Webhook resumed") : i18nT("Webhook paused"),
        );
        load();
      } catch (err) {
        toast.error(errorMessage(err, "Update failed"));
      } finally {
        setBusySub(null);
      }
    },
    [i18nT, load],
  );

  const handleTest = useCallback(
    async (sub: Subscription) => {
      setTestingSub(sub.id);
      try {
        const result = await apiFetch<TestDeliveryResponse>(
          `/webhook-subscriptions/${sub.id}/test`,
          { method: "POST" },
        );
        if (
          result.status_code &&
          result.status_code >= 200 &&
          result.status_code < 300
        ) {
          toast.success(
            i18nT("Receiver accepted the test ({value0})", {
              value0: result.status_code,
            }),
          );
        } else {
          toast.warning(
            i18nT("Receiver replied with {value0}", {
              value0: result.status_code ?? i18nT("no HTTP response"),
            }),
          );
        }
      } catch (err) {
        toast.error(errorMessage(err, "Test delivery failed"));
      } finally {
        setTestingSub(null);
      }
    },
    [i18nT],
  );

  const handleRotateSecret = useCallback(
    async (sub: Subscription) => {
      setBusySub(sub.id);
      try {
        const result = await apiFetch<{ secret: string }>(
          `/webhook-subscriptions/${sub.id}/rotate-secret`,
          { method: "POST" },
        );
        setRotatedSecret({ name: sub.name, secret: result.secret });
        toast.success(i18nT("Signing secret rotated"));
      } catch (err) {
        toast.error(errorMessage(err, "Secret rotation failed"));
      } finally {
        setBusySub(null);
      }
    },
    [i18nT],
  );

  const handleDelete = useCallback(
    async (sub: Subscription) => {
      const ok = await confirm({
        title: i18nT("Delete this webhook?"),
        description: defineText(
          "{value0} will stop receiving event deliveries. Existing delivery history is preserved.",
          { value0: sub.name },
        ),
        confirmLabel: i18nT("Delete"),
      });
      if (!ok) return;
      try {
        await apiFetch(`/webhook-subscriptions/${sub.id}`, {
          method: "DELETE",
        });
        if (expanded === sub.id) setExpanded(null);
        toast.success(i18nT("Webhook deleted"));
        load();
      } catch (err) {
        toast.error(errorMessage(err, "Delete failed"));
      }
    },
    [confirm, expanded, i18nT, load],
  );

  const handleRetry = useCallback(
    async (delivery: Delivery) => {
      try {
        await apiFetch(`/webhook-deliveries/${delivery.id}/retry`, {
          method: "POST",
        });
        toast.success(i18nT("Retry queued"));
        if (delivery.subscription_id) loadDeliveries(delivery.subscription_id);
      } catch (err) {
        toast.error(errorMessage(err, "Retry failed"));
      }
    },
    [i18nT, loadDeliveries],
  );

  return (
    <div className="flex h-full flex-col">
      <div className="flex items-center justify-between px-2 py-2">
        <div className="flex items-center gap-3">
          <IconWebhook className="h-5 w-5 text-muted-foreground" />
          <div>
            <h1 className="text-base font-semibold text-foreground">
              {i18nT("Event Webhooks")}
            </h1>
            <p className="text-xs text-muted-foreground">
              {i18nT("External receivers subscribed to Lodge product events.")}
            </p>
          </div>
        </div>
        <div className="flex items-center gap-2">
          <IconButton
            label={defineSourceText("Refresh webhooks")}
            onClick={load}
            disabled={loading}
            icon={
              <IconRefresh
                className={loading ? "h-4 w-4 animate-spin" : "h-4 w-4"}
              />
            }
          />
          {actorIsAdmin && (
            <Button
              size="sm"
              onClick={() => setCreateOpen(true)}
              data-testid="create-webhook"
            >
              <IconPlus className="mr-1 h-3.5 w-3.5" />
              {i18nT("New webhook")}
            </Button>
          )}
        </div>
      </div>
      <Separator />

      {error && (
        <div className="m-3 rounded border border-destructive/30 bg-destructive/10 px-3 py-2 text-xs text-destructive">
          {error}
        </div>
      )}

      <div className="flex-1 overflow-y-auto p-3">
        <div className="mb-3 grid gap-2 sm:grid-cols-4">
          <SummaryTile
            label={defineSourceText("Receivers")}
            value={summary.total}
          />
          <SummaryTile
            label={defineSourceText("Sending now")}
            value={summary.enabled}
            tone="good"
          />
          <SummaryTile
            label={defineSourceText("Need attention")}
            value={summary.failing}
            tone={summary.failing ? "bad" : "good"}
          />
          <SummaryTile
            label={defineSourceText("Waiting for events")}
            value={summary.waiting}
          />
        </div>

        {loading && subs.length === 0 ? (
          <EmptyState text={defineSourceText("Loading webhook receivers...")} />
        ) : null}
        {!loading && subs.length === 0 && !error ? (
          <EmptyState
            text={defineSourceText(
              "No event webhooks yet. Register a receiver to send Lodge events to another system.",
            )}
          />
        ) : null}

        <ul className="space-y-2" data-testid="webhook-list">
          {subs.map((sub) => {
            const open = expanded === sub.id;
            const health = deliveryHealth(sub);
            return (
              <li
                key={sub.id}
                className="rounded border border-border bg-background"
                data-testid={`webhook-row-${sub.id}`}
              >
                <div className="grid gap-2 p-3 lg:grid-cols-[1fr_auto]">
                  <button
                    className="flex min-w-0 items-start gap-3 text-left"
                    onClick={() => toggleExpand(sub.id)}
                    data-testid={`webhook-toggle-${sub.id}`}
                  >
                    <IconChevronRight
                      className={`mt-1 h-4 w-4 shrink-0 text-muted-foreground transition ${open ? "rotate-90" : ""}`}
                    />
                    <div className="min-w-0">
                      <div className="flex flex-wrap items-center gap-2">
                        <span className="font-medium text-foreground">
                          {sub.name}
                        </span>
                        <HealthBadge health={health} />
                      </div>
                      <div className="mt-1 truncate text-xs text-muted-foreground">
                        {i18nRich("Sends {value0} to <tag0>{value1}</tag0>", {
                          value0: eventLabel(sub.event_patterns),
                          value1: sub.url,
                          tag0: (chunks) => (
                            <span className="font-mono">{chunks}</span>
                          ),
                        })}
                      </div>
                      <div className="mt-2 flex flex-wrap gap-1">
                        {sub.event_patterns.slice(0, 4).map((pattern) => (
                          <span
                            key={pattern}
                            className="rounded bg-muted px-1.5 py-0.5 text-caption text-muted-foreground"
                          >
                            {pattern}
                          </span>
                        ))}
                        {sub.event_patterns.length > 4 ? (
                          <span className="text-caption text-muted-foreground">
                            {i18nRich("+ {value0} more", {
                              value0: sub.event_patterns.length - 4,
                            })}
                          </span>
                        ) : null}
                      </div>
                    </div>
                  </button>
                  <div className="flex items-center justify-end gap-1">
                    <Button
                      size="sm"
                      variant="outline"
                      onClick={() => handleTest(sub)}
                      disabled={testingSub === sub.id}
                    >
                      {testingSub === sub.id ? (
                        <IconLoader2 className="mr-1 h-3.5 w-3.5 animate-spin" />
                      ) : (
                        <IconSend className="mr-1 h-3.5 w-3.5" />
                      )}{" "}
                      {i18nT("{value0} Test", { value0: " " })}
                    </Button>
                    {actorIsAdmin && (
                      <IconButton
                        label={
                          sub.enabled
                            ? defineSourceText("Pause deliveries")
                            : defineSourceText("Resume deliveries")
                        }
                        onClick={() => handleToggleEnabled(sub)}
                        disabled={busySub === sub.id}
                        icon={
                          sub.enabled ? (
                            <IconPlayerPause className="h-4 w-4" />
                          ) : (
                            <IconPlayerPlay className="h-4 w-4" />
                          )
                        }
                      />
                    )}
                    <IconButton
                      label={defineSourceText("Rotate signing secret")}
                      onClick={() => handleRotateSecret(sub)}
                      disabled={busySub === sub.id}
                      icon={<IconKey className="h-4 w-4" />}
                    />
                    <IconButton
                      label={defineSourceText("Delete webhook")}
                      onClick={() => handleDelete(sub)}
                      icon={<IconTrash className="h-4 w-4" />}
                    />
                  </div>
                </div>
                {open ? (
                  <DeliveryPanel
                    deliveries={deliveries[sub.id] ?? []}
                    loading={loadingDeliveries === sub.id}
                    onRetry={handleRetry}
                  />
                ) : null}
              </li>
            );
          })}
        </ul>
      </div>

      <CreateWebhookDialog
        open={createOpen}
        onOpenChange={setCreateOpen}
        creating={creating}
        name={newName}
        url={newUrl}
        secret={newSecret}
        patterns={newPatterns}
        eventOptions={eventOptions}
        onNameChange={setNewName}
        onUrlChange={setNewUrl}
        onSecretChange={setNewSecret}
        onPatternsChange={setNewPatterns}
        onCreate={handleCreate}
      />
      <RotatedSecretDialog
        rotatedSecret={rotatedSecret}
        onClose={() => setRotatedSecret(null)}
      />
    </div>
  );
}
