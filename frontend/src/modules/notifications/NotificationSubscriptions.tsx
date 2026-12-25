import {
  IconBellOff,
  IconBellRinging,
  IconLoader2,
  IconPlus,
  IconRefresh,
  IconTrash,
} from "@tabler/icons-react";
import { Fragment, useCallback, useEffect, useMemo, useState } from "react";
import { toast } from "sonner";
import { apiFetch } from "@/api/client";
import {
  AssetPickerInput,
  type AssetPickerValue,
} from "@/components/shared/AssetPickerInput";
import { Button } from "@/components/ui/button";
import { LightweightTooltip } from "@/components/ui/lightweight-tooltip";
import { NotificationSubscriptionEditor } from "./NotificationSubscriptionEditor";
import { NotificationEventFilters } from "./NotificationEventFilters";
import { useConfirm } from "@/providers/ConfirmProvider";
import {
  createSubscription,
  deleteSubscription,
  listSubscriptions,
  listNotificationEventTypes,
  type NotificationEventType,
  pauseSubscription,
  resumeSubscription,
  type DeliveryChannel,
  type NotificationSubscription,
} from "./subscriptionsApi";
import { defineSourceText, useI18n, defineText } from "@/lib/i18n";

import type { LocalizedText } from "@/lib/i18n";

interface ProjectLite {
  id: string;
  name: string;
}

interface Props {
  /** When set, component manages the given user's subscriptions via
   * the admin surface. When null/undefined, manages the caller's own. */
  targetUserId?: string | null;
  /** Label used in empty/help copy. "You" for self, a name for admin mode. */
  subjectLabel?: string;
}

const DELIVERY_OPTIONS: { value: DeliveryChannel; label: LocalizedText }[] = [
  { value: "in_app", label: defineText("In-app (bell icon)") },
  { value: "email", label: defineText("Email digest") },
  {
    value: "slack",
    label: defineText("Slack direct message (project's Slack app)"),
  },
];

export function NotificationSubscriptions({ targetUserId = null }: Props) {
  const { t: i18nT } = useI18n();
  const confirm = useConfirm();
  const [subs, setSubs] = useState<NotificationSubscription[]>([]);
  const [projects, setProjects] = useState<ProjectLite[]>([]);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [formProjectId, setFormProjectId] = useState<string>("");
  const [formDelivery, setFormDelivery] = useState<DeliveryChannel>("in_app");
  const [formAsset, setFormAsset] = useState<AssetPickerValue | null>(null);
  const [creating, setCreating] = useState(false);
  const [events, setEvents] = useState<NotificationEventType[]>([]);
  const [formPatterns, setFormPatterns] = useState<Record<string, unknown>>({});
  const [editing, setEditing] = useState<NotificationSubscription | null>(null);

  const load = useCallback(async () => {
    setLoading(true);
    setError(null);
    try {
      const [subRows, projectRows, eventTypes] = await Promise.all([
        listSubscriptions(targetUserId),
        apiFetch<ProjectLite[]>("/projects"),
        listNotificationEventTypes(),
      ]);
      setEvents(eventTypes);
      setSubs(subRows);
      setProjects(projectRows);
      setFormProjectId((current) => current || projectRows[0]?.id || "");
    } catch (err) {
      setError(
        err instanceof Error ? err.message : defineSourceText("Failed to load"),
      );
    } finally {
      setLoading(false);
    }
  }, [targetUserId]);

  useEffect(() => {
    load();
  }, [load]);

  const projectNameById = useMemo(
    () => new Map(projects.map((p) => [p.id, p.name])),
    [projects],
  );

  const submit = async () => {
    if (!formProjectId) {
      toast.error(i18nT("Pick a project"));
      return;
    }
    const existing = subs.find(
      (sub) =>
        sub.project_id === formProjectId &&
        sub.delivery === formDelivery &&
        sub.asset_kind === (formAsset?.kind ?? null) &&
        sub.asset_id === (formAsset?.id ?? null),
    );
    if (existing) {
      setEditing(existing);
      toast.info(i18nT("Already subscribed. Change activity here and save."));
      return;
    }
    setCreating(true);
    try {
      await createSubscription(
        {
          project_id: formProjectId,
          delivery: formDelivery,
          verb_patterns: formPatterns,
          asset_kind: formAsset?.kind ?? null,
          asset_id: formAsset?.id ?? null,
        },
        targetUserId,
      );
      toast.success(i18nT("Subscription added"));
      setFormAsset(null);
      setFormPatterns({});
      await load();
    } catch (err) {
      toast.error(err instanceof Error ? err.message : i18nT("Create failed"));
    } finally {
      setCreating(false);
    }
  };

  const togglePause = async (sub: NotificationSubscription) => {
    try {
      if (sub.paused_at) {
        await resumeSubscription(sub.id, targetUserId);
        toast.success(i18nT("Resumed"));
      } else {
        await pauseSubscription(sub.id, targetUserId);
        toast.success(i18nT("Paused"));
      }
      await load();
    } catch (err) {
      toast.error(err instanceof Error ? err.message : i18nT("Update failed"));
    }
  };

  const remove = async (sub: NotificationSubscription) => {
    if (
      !(await confirm({
        title: i18nT("Remove subscription?"),
        description: i18nT(
          "You'll stop receiving notifications for this scope until a new subscription is created.",
        ),
      }))
    ) {
      return;
    }
    try {
      await deleteSubscription(sub.id, targetUserId);
      toast.success(i18nT("Removed"));
      await load();
    } catch (err) {
      toast.error(err instanceof Error ? err.message : i18nT("Remove failed"));
    }
  };

  return (
    <div className="space-y-4">
      {error && (
        <div className="border-destructive/30 bg-destructive/10 text-destructive rounded border px-3 py-2 text-xs">
          {error}
        </div>
      )}

      <details className="border-border bg-muted/20 rounded border p-3">
        <summary className="cursor-pointer text-xs font-semibold">
          {i18nT("Add project subscription")}
        </summary>
        <div className="grid grid-cols-1 gap-2 sm:grid-cols-2">
          <LabeledSelect
            label={defineSourceText("Project")}
            value={formProjectId}
            onChange={setFormProjectId}
            options={projects.map((p) => ({ value: p.id, label: p.name }))}
            testId="sub-project"
          />
          <LabeledSelect
            label={defineSourceText("Delivery channel")}
            value={formDelivery}
            onChange={(v) => setFormDelivery(v as DeliveryChannel)}
            options={DELIVERY_OPTIONS.map((o) => ({
              value: o.value,
              label: o.label,
            }))}
            testId="sub-delivery"
          />
        </div>
        <div className="mt-2">
          <label className="text-muted-foreground text-caption">
            {i18nT("Specific asset (optional)")}
          </label>
          <div className="mt-0.5">
            <AssetPickerInput
              value={formAsset}
              onChange={setFormAsset}
              placeholder={i18nT("Leave empty for project-wide")}
              testId="sub-asset"
            />
          </div>
        </div>
        <details className="mt-3 rounded border border-border p-2">
          <summary className="cursor-pointer text-xs font-medium">
            {i18nT("Choose notification activity")}
          </summary>
          <div className="mt-3">
            <NotificationEventFilters
              value={formPatterns}
              onChange={setFormPatterns}
              events={events}
              disabled={creating || events.length === 0}
            />
          </div>
        </details>
        <div className="mt-3 flex justify-end">
          <Button
            size="sm"
            onClick={submit}
            disabled={creating || !formProjectId || events.length === 0}
            data-testid="sub-submit"
          >
            {creating ? (
              <IconLoader2 className="mr-1 h-3.5 w-3.5 animate-spin" />
            ) : (
              <IconPlus className="mr-1 h-3.5 w-3.5" />
            )}{" "}
            {i18nT("{value0} Subscribe", { value0: " " })}
          </Button>
        </div>
      </details>

      <section>
        <div className="mb-2 flex items-center justify-between">
          <h2 className="text-xs font-semibold uppercase tracking-wide text-muted-foreground">
            {i18nT(
              "{count, plural, one {# subscription} other {# subscriptions}}",
              {
                count: subs.length,
              },
            )}
          </h2>
          <button
            onClick={load}
            disabled={loading}
            className="border-border hover:bg-surface-hover flex items-center gap-1 rounded border px-2 py-0.5 text-caption disabled:opacity-50"
          >
            <IconRefresh size={11} className={loading ? "animate-spin" : ""} />
            {i18nT("Refresh")}
          </button>
        </div>
        {subs.length === 0 ? (
          <div className="border-border text-muted-foreground rounded border border-dashed p-6 text-center text-xs">
            {loading
              ? i18nT("Loading…")
              : i18nT(
                  "No subscriptions yet. Add one above to start receiving notifications.",
                )}
          </div>
        ) : (
          <div className="border-border overflow-hidden rounded border">
            <table className="w-full text-xs">
              <thead className="bg-muted/30">
                <tr>
                  <th className="px-3 py-2 text-left font-semibold text-muted-foreground">
                    {i18nT("Scope")}
                  </th>
                  <th className="px-3 py-2 text-left font-semibold text-muted-foreground">
                    {i18nT("Delivery")}
                  </th>
                  <th className="px-3 py-2 text-left font-semibold text-muted-foreground">
                    {i18nT("Status")}
                  </th>
                  <th className="w-20 px-3 py-2"></th>
                </tr>
              </thead>
              <tbody>
                {subs.map((s) => (
                  <Fragment key={s.id}>
                    <tr
                      key={s.id}
                      className="border-t border-border hover:bg-surface-hover"
                      data-testid={`sub-row-${s.id}`}
                    >
                      <td className="px-3 py-2">
                        <div className="text-foreground font-medium">
                          {projectNameById.get(s.project_id) ??
                            i18nT("Project {value0}", {
                              value0: s.project_id.slice(0, 8),
                            })}
                        </div>
                        {s.asset_kind && s.asset_id ? (
                          <div className="text-muted-foreground text-caption font-mono">
                            {s.asset_kind}/{s.asset_id.slice(0, 8)}…
                          </div>
                        ) : (
                          <div className="text-muted-foreground text-caption">
                            {i18nT("Whole project")}
                          </div>
                        )}
                      </td>
                      <td className="px-3 py-2 font-mono text-caption">
                        {s.delivery}
                      </td>
                      <td className="px-3 py-2">
                        {s.paused_at ? (
                          <span className="rounded bg-muted px-1.5 py-0.5 text-caption uppercase text-muted-foreground">
                            {i18nT("paused")}
                          </span>
                        ) : (
                          <span className="rounded bg-emerald-500/10 px-1.5 py-0.5 text-caption uppercase text-emerald-500">
                            {i18nT("active")}
                          </span>
                        )}
                      </td>
                      <td className="px-3 py-2 text-right">
                        <div className="flex justify-end gap-1">
                          <button
                            onClick={() =>
                              setEditing(editing?.id === s.id ? null : s)
                            }
                            className="rounded px-2 py-1 font-medium hover:bg-surface-hover focus-visible:outline focus-visible:outline-ring"
                          >
                            {i18nT("Edit")}
                          </button>
                          <LightweightTooltip
                            label={
                              s.paused_at ? i18nT("Resume") : i18nT("Pause")
                            }
                          >
                            <button
                              onClick={() => togglePause(s)}
                              className="rounded p-1 text-muted-foreground hover:bg-surface-hover hover:text-foreground"
                              aria-label={
                                s.paused_at ? i18nT("Resume") : i18nT("Pause")
                              }
                            >
                              {s.paused_at ? (
                                <IconBellRinging size={14} />
                              ) : (
                                <IconBellOff size={14} />
                              )}
                            </button>
                          </LightweightTooltip>
                          <LightweightTooltip label={i18nT("Remove")}>
                            <button
                              onClick={() => remove(s)}
                              className="rounded p-1 text-muted-foreground hover:bg-surface-hover hover:text-destructive"
                              aria-label={i18nT("Remove")}
                            >
                              <IconTrash size={14} />
                            </button>
                          </LightweightTooltip>
                        </div>
                      </td>
                    </tr>
                    {editing?.id === s.id && (
                      <tr>
                        <td colSpan={4}>
                          <NotificationSubscriptionEditor
                            key={`${targetUserId ?? "self"}:${editing.id}`}
                            subscription={editing}
                            projectName={
                              projectNameById.get(editing.project_id) ??
                              editing.project_id
                            }
                            targetUserId={targetUserId}
                            events={events}
                            onClose={() => setEditing(null)}
                            onSaved={(updated) =>
                              setSubs((current) =>
                                current.map((sub) =>
                                  sub.id === updated.id ? updated : sub,
                                ),
                              )
                            }
                          />
                        </td>
                      </tr>
                    )}
                  </Fragment>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </section>
    </div>
  );
}

function LabeledSelect({
  label,
  value,
  onChange,
  options,
  testId,
}: {
  label: LocalizedText;
  value: string;
  onChange: (v: string) => void;
  options: { value: string; label: LocalizedText }[];
  testId?: string;
}) {
  const { t: i18nT } = useI18n();
  return (
    <label className="block">
      <span className="text-muted-foreground text-caption">
        {i18nT(label)}
      </span>
      <select
        value={value}
        onChange={(e) => onChange(e.target.value)}
        data-testid={testId}
        className="border-border bg-background mt-0.5 w-full rounded border px-2 py-1 text-xs"
      >
        {options.length === 0 && (
          <option value="">{i18nT("— none available —")}</option>
        )}
        {options.map((o) => (
          <option key={o.value} value={o.value}>
            {i18nT(o.label)}
          </option>
        ))}
      </select>
    </label>
  );
}
