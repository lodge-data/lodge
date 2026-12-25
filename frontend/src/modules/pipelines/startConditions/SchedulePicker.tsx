import { Field } from "@/components/ui/field";
import { Input } from "@/components/ui/input";
import { cn } from "@/lib/utils";
import { defineText, useI18n, type LocalizedText } from "@/lib/i18n";

import {
  describeSchedule,
  draftCron,
  fromTimeInput,
  intervalMinutes,
  parseCron,
  timezoneOptions,
  toTimeInput,
  WEEKDAYS,
  type FriendlySchedule,
  type IntervalUnit,
  type RepeatChoice,
  type ScheduleDraft,
} from "./scheduleModel";
import { describeInterval } from "./startConditionCopy";

const REPEAT_OPTIONS: Array<{ value: RepeatChoice; label: LocalizedText }> = [
  { value: "interval", label: defineText("Every few hours") },
  { value: "daily", label: defineText("Every day") },
  { value: "weekdays", label: defineText("Weekdays") },
  { value: "weekly", label: defineText("Once a week") },
  { value: "monthly", label: defineText("Once a month") },
  { value: "custom", label: defineText("Custom") },
];

export function SchedulePicker({
  draft,
  onChange,
  intervalOnly = false,
}: {
  draft: ScheduleDraft;
  onChange: (next: ScheduleDraft) => void;
  /** A connection's pull schedule can only repeat at an interval. */
  intervalOnly?: boolean;
}) {
  const { t: i18nT } = useI18n();
  const patch = (next: Partial<ScheduleDraft>) => onChange({ ...draft, ...next });
  const patchSchedule = (next: Partial<FriendlySchedule>) =>
    patch({ schedule: { ...draft.schedule, ...next } });
  const cron = draftCron(draft);
  const minutes = intervalMinutes(draft);
  const summary =
    draft.repeat === "interval"
      ? describeInterval(minutes, i18nT)
      : cron
        ? describeSchedule(cron, i18nT)
        : i18nT("Enter a cron expression");

  return (
    <div className="space-y-4">
      {intervalOnly ? null : (
        <div
          role="radiogroup"
          aria-label={i18nT("How often")}
          className="grid grid-cols-3 gap-1.5"
        >
          {REPEAT_OPTIONS.map((option) => {
            const checked = draft.repeat === option.value;
            return (
              <label
                key={option.value}
                className={cn(
                  "cursor-pointer rounded-md border px-2 py-1.5 text-center text-label font-medium transition-colors has-[:focus-visible]:ring-2 has-[:focus-visible]:ring-ring",
                  checked
                    ? "selection-glass text-foreground"
                    : "border-border text-muted-foreground hover:text-foreground",
                )}
              >
                <input
                  type="radio"
                  name="schedule-repeat"
                  checked={checked}
                  onChange={() => patch(repeatPatch(draft, option.value, cron))}
                  className="sr-only"
                />
                {i18nT(option.label)}
              </label>
            );
          })}
        </div>
      )}

      {draft.repeat === "interval" ? (
        <FieldGroup label={i18nT("Every")}>
          <div className="flex items-center gap-2">
            <Input
              type="number"
              min={1}
              step={1}
              value={draft.intervalAmount}
              onChange={(event) => patch({ intervalAmount: event.target.value })}
              className="w-24"
              aria-label={i18nT("How many")}
            />
            <select
              value={draft.intervalUnit}
              onChange={(event) =>
                patch({ intervalUnit: event.target.value as IntervalUnit })
              }
              className="h-9 rounded-md border border-input bg-background px-3 text-sm"
              aria-label={i18nT("Unit")}
            >
              <option value="minutes">{i18nT("minutes")}</option>
              <option value="hours">{i18nT("hours")}</option>
              <option value="days">{i18nT("days")}</option>
            </select>
          </div>
        </FieldGroup>
      ) : null}

      {draft.repeat === "weekly" ? (
        <FieldGroup label={i18nT("On")}>
          <div className="flex flex-wrap gap-1.5">
            {WEEKDAYS.map((day) => (
              <button
                key={day.value}
                type="button"
                aria-pressed={draft.schedule.weekday === day.value}
                onClick={() => patchSchedule({ weekday: day.value })}
                className={cn(
                  "rounded-full border px-3 py-1 text-label font-medium transition-colors",
                  draft.schedule.weekday === day.value
                    ? "border-primary bg-primary text-primary-foreground"
                    : "border-border text-muted-foreground hover:text-foreground",
                )}
              >
                {i18nT(day.short)}
              </button>
            ))}
          </div>
        </FieldGroup>
      ) : null}

      {draft.repeat === "monthly" ? (
        <Field label={i18nT("Day of the month")}>
          <Input
            type="number"
            min={1}
            max={31}
            value={draft.schedule.monthday}
            onChange={(event) =>
              patchSchedule({
                monthday: Math.min(31, Math.max(1, Number(event.target.value) || 1)),
              })
            }
            className="w-24"
          />
        </Field>
      ) : null}

      {draft.repeat === "custom" ? (
        <Field label={i18nT("Cron expression")} help={i18nT("minute hour day-of-month month day-of-week")}>
          <Input
            value={draft.cronText}
            onChange={(event) => patch({ cronText: event.target.value })}
            placeholder="0 9 * * 1"
            spellCheck={false}
            className="font-mono"
          />
        </Field>
      ) : null}

      {draft.repeat !== "interval" ? (
        <div className="grid gap-4 sm:grid-cols-[auto_minmax(0,1fr)]">
          {draft.repeat === "custom" ? null : (
            <Field label={i18nT("At")}>
              <Input
                type="time"
                value={toTimeInput(draft.schedule.hour, draft.schedule.minute)}
                onChange={(event) => {
                  const parsed = fromTimeInput(event.target.value);
                  if (parsed) patchSchedule(parsed);
                }}
                className="w-32"
              />
            </Field>
          )}
          <Field label={i18nT("Time zone")}>
            <select
              value={draft.timezone}
              onChange={(event) => patch({ timezone: event.target.value })}
              className="h-9 w-full rounded-md border border-input bg-background px-3 text-sm"
            >
              {timezoneOptions(draft.timezone).map((option) => (
                <option key={option.value} value={option.value}>
                  {i18nT(option.label)}
                </option>
              ))}
            </select>
          </Field>
        </div>
      ) : null}

      <p className="rounded-md bg-muted/40 px-3 py-2 text-label">
        {summary}
        {draft.repeat !== "interval" ? (
          <span className="text-muted-foreground"> ({draft.timezone})</span>
        ) : null}
      </p>
    </div>
  );
}

function FieldGroup({
  label,
  children,
}: {
  label: string;
  children: React.ReactNode;
}) {
  return (
    <div role="group" aria-label={label} className="space-y-1.5">
      <div className="text-label font-medium">{label}</div>
      {children}
    </div>
  );
}

/** Switching between calendar repeats keeps the chosen time; custom keeps the cron. */
function repeatPatch(
  draft: ScheduleDraft,
  repeat: RepeatChoice,
  cron: string | null,
): Partial<ScheduleDraft> {
  if (repeat === "custom" && draft.repeat !== "custom") {
    return { repeat, cronText: cron ?? draft.cronText };
  }
  const parsed = draft.repeat === "custom" ? parseCron(draft.cronText) : null;
  return parsed ? { repeat, schedule: parsed } : { repeat };
}
