import { IconCalendar, IconLoader2 } from "@tabler/icons-react";
import { useCallback, useEffect, useState } from "react";
import { toast } from "sonner";

import { apiFetch } from "@/api/client";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";

import { buildCron, parseCron, WEEKDAYS } from "./helpers";
import type { BackupSchedule, CronMode } from "./types";
import { defineSourceText, useI18n } from "@/lib/i18n";

export function ScheduleSection({
  tenantId,
}: {
  tenantId: string | null | undefined;
}) {
  const { t: i18nT, rich: i18nRich } = useI18n();
  const headers: Record<string, string> = tenantId
    ? { "X-Tenant-Id": tenantId }
    : {};

  const [schedule, setSchedule] = useState<BackupSchedule | null>(null);
  const [editing, setEditing] = useState(false);
  const [cronMode, setCronMode] = useState<CronMode>("daily");
  const [cronHour, setCronHour] = useState("3");
  const [cronMinute, setCronMinute] = useState("0");
  const [cronWeekday, setCronWeekday] = useState("1");
  const [cronMonthday, setCronMonthday] = useState("1");
  const [customCron, setCustomCron] = useState("");
  const [retention, setRetention] = useState("");
  const [enabled, setEnabled] = useState(true);
  const [saving, setSaving] = useState(false);

  const loadSchedule = useCallback(async () => {
    try {
      const data = await apiFetch<BackupSchedule>("/admin/backups/schedule", {
        headers,
      });
      setSchedule(data);
    } catch {
      // Non-fatal — schedule section stays hidden if it can't load
    }
  }, [tenantId]); // eslint-disable-line react-hooks/exhaustive-deps

  useEffect(() => {
    void loadSchedule();
  }, [loadSchedule]);

  const startEdit = () => {
    const parsed = parseCron(schedule?.cron ?? "0 3 * * *");
    setCronMode(parsed.mode);
    setCronHour(parsed.hour);
    setCronMinute(parsed.minute);
    setCronWeekday(parsed.weekday);
    setCronMonthday(parsed.monthday);
    setCustomCron(parsed.custom);
    setRetention(String(schedule?.retention_count ?? 7));
    setEnabled(schedule?.enabled ?? true);
    setEditing(true);
  };

  const saveSchedule = async () => {
    const n = parseInt(retention, 10);
    const cron = buildCron(
      cronMode,
      cronHour,
      cronMinute,
      cronWeekday,
      cronMonthday,
      customCron,
    );
    if (!cron || isNaN(n) || n < 1) {
      toast.error(i18nT("Cron and retention count are required."));
      return;
    }
    const hour = Number(cronHour);
    const minute = Number(cronMinute);
    const monthday = Number(cronMonthday);
    if (
      cronMode !== "custom" &&
      (!Number.isInteger(hour) ||
        hour < 0 ||
        hour > 23 ||
        !Number.isInteger(minute) ||
        minute < 0 ||
        minute > 59 ||
        (cronMode === "monthly" &&
          (!Number.isInteger(monthday) || monthday < 1 || monthday > 28)))
    ) {
      toast.error(i18nT("Choose a valid UTC time."));
      return;
    }
    setSaving(true);
    try {
      const updated = await apiFetch<BackupSchedule>(
        "/admin/backups/schedule",
        {
          method: "PUT",
          headers,
          body: JSON.stringify({
            enabled,
            cron,
            retention_count: n,
          }),
        },
      );
      setSchedule(updated);
      setEditing(false);
      toast.success(
        tenantId
          ? i18nT("Per-tenant schedule saved")
          : i18nT("Global schedule saved"),
      );
    } catch (e: unknown) {
      toast.error(
        e instanceof Error ? e.message : i18nT("Failed to save schedule"),
      );
    } finally {
      setSaving(false);
    }
  };

  const scopeLabel = tenantId
    ? defineSourceText("Tenant schedule override")
    : defineSourceText("Global backup schedule");
  const scopeHint = tenantId
    ? defineSourceText("Overrides the global schedule for this tenant.")
    : defineSourceText("Default schedule for all tenants without an override.");

  return (
    <div className="border-b border-border bg-muted/10 px-4 py-3">
      <div className="flex items-start justify-between gap-4">
        <div>
          <div className="flex items-center gap-1.5 text-sm font-medium">
            <IconCalendar className="h-4 w-4 text-muted-foreground" />
            {scopeLabel}
          </div>
          <p className="mt-0.5 text-xs text-muted-foreground">{scopeHint}</p>
        </div>
        {!editing && (
          <Button size="sm" variant="outline" onClick={startEdit}>
            {i18nT("Edit")}
          </Button>
        )}
      </div>

      {editing ? (
        <div className="mt-3 grid grid-cols-1 gap-3 sm:grid-cols-3">
          <div className="space-y-1">
            <div className="text-xs font-medium text-muted-foreground">
              {i18nT("Frequency")}
            </div>
            <select
              value={cronMode}
              onChange={(event) => setCronMode(event.target.value as CronMode)}
              className="h-9 w-full rounded border border-border bg-background px-2 text-sm"
            >
              <option value="daily">{i18nT("Daily")}</option>
              <option value="weekly">{i18nT("Weekly")}</option>
              <option value="monthly">{i18nT("Monthly")}</option>
              <option value="custom">{i18nT("Custom cron")}</option>
            </select>
          </div>
          {cronMode !== "custom" ? (
            <>
              <div className="space-y-1">
                <div className="text-xs font-medium text-muted-foreground">
                  {i18nT("Time (UTC)")}
                </div>
                <div className="grid grid-cols-2 gap-2">
                  <Input
                    type="number"
                    min="0"
                    max="23"
                    value={cronHour}
                    onChange={(event) => setCronHour(event.target.value)}
                    aria-label={i18nT("Backup hour UTC")}
                  />
                  <Input
                    type="number"
                    min="0"
                    max="59"
                    value={cronMinute}
                    onChange={(event) => setCronMinute(event.target.value)}
                    aria-label={i18nT("Backup minute UTC")}
                  />
                </div>
              </div>
              {cronMode === "weekly" ? (
                <div className="space-y-1">
                  <div className="text-xs font-medium text-muted-foreground">
                    {i18nT("Day")}
                  </div>
                  <select
                    value={cronWeekday}
                    onChange={(event) => setCronWeekday(event.target.value)}
                    className="h-9 w-full rounded border border-border bg-background px-2 text-sm"
                  >
                    {WEEKDAYS.map(([value, label]) => (
                      <option key={value} value={value}>
                        {i18nT(label)}
                      </option>
                    ))}
                  </select>
                </div>
              ) : null}
              {cronMode === "monthly" ? (
                <div className="space-y-1">
                  <div className="text-xs font-medium text-muted-foreground">
                    {i18nT("Day of month")}
                  </div>
                  <Input
                    type="number"
                    min="1"
                    max="28"
                    value={cronMonthday}
                    onChange={(event) => setCronMonthday(event.target.value)}
                  />
                </div>
              ) : null}
            </>
          ) : (
            <div className="space-y-1 sm:col-span-2">
              <div className="text-xs font-medium text-muted-foreground">
                {i18nT("Cron expression (UTC)")}
              </div>
              <Input
                placeholder="0 3 * * *"
                value={customCron}
                onChange={(event) => setCustomCron(event.target.value)}
                className="font-mono text-xs"
              />
            </div>
          )}
          <div className="space-y-1">
            <div className="text-xs font-medium text-muted-foreground">
              {i18nT("Next cron")}
            </div>
            <code className="flex h-9 items-center rounded border border-border bg-muted px-2 font-mono text-xs">
              {buildCron(
                cronMode,
                cronHour,
                cronMinute,
                cronWeekday,
                cronMonthday,
                customCron,
              ) || "—"}
            </code>
          </div>
          <div className="space-y-1">
            <div className="text-xs font-medium text-muted-foreground">
              {i18nT("Keep N most recent")}
            </div>
            <Input
              type="number"
              min="1"
              max="1000"
              value={retention}
              onChange={(e) => setRetention(e.target.value)}
            />
          </div>
          <div className="space-y-1">
            <div className="text-xs font-medium text-muted-foreground">
              {i18nT("Enabled")}
            </div>
            <label className="flex h-9 cursor-pointer items-center gap-2 text-sm">
              <input
                type="checkbox"
                checked={enabled}
                onChange={(e) => setEnabled(e.target.checked)}
                className="h-4 w-4"
              />
              {i18nRich("Run scheduled backups")}
            </label>
          </div>
          <div className="col-span-full flex gap-2">
            <Button size="sm" onClick={saveSchedule} disabled={saving}>
              {saving && (
                <IconLoader2 className="mr-1 h-3.5 w-3.5 animate-spin" />
              )}{" "}
              {i18nRich("Save")}
            </Button>
            <Button
              size="sm"
              variant="outline"
              onClick={() => setEditing(false)}
              disabled={saving}
            >
              {i18nT("Cancel")}
            </Button>
          </div>
        </div>
      ) : schedule ? (
        <div className="mt-2 flex flex-wrap gap-4 text-xs text-muted-foreground">
          {i18nRich(
            "<tag1> Cron:<tag0>{value0}</tag0> </tag1> <tag2>Keep: {value1} backups</tag2> <tag3> {value2} </tag3>",
            {
              value0: schedule.cron,
              tag0: (chunks) => (
                <code className="rounded bg-muted px-1">{chunks}</code>
              ),
              tag1: (chunks) => <span>{chunks}</span>,
              value1: schedule.retention_count,
              tag2: (chunks) => <span>{chunks}</span>,
              value2: schedule.enabled ? i18nT("Enabled") : i18nT("Disabled"),
              tag3: (chunks) => (
                <span
                  className={
                    schedule.enabled
                      ? "text-emerald-600 dark:text-emerald-400"
                      : "text-amber-600 dark:text-amber-400"
                  }
                >
                  {chunks}
                </span>
              ),
            },
          )}
          {schedule.tenant_id && (
            <span className="text-blue-600 dark:text-blue-400">
              {i18nT("Tenant override")}
            </span>
          )}
        </div>
      ) : null}
    </div>
  );
}
