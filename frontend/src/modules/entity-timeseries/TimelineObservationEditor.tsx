import { IconPencil } from "@tabler/icons-react";
import { type FormEvent, useState } from "react";

import { apiFetch } from "@/api/client";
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
import { LightweightTooltip } from "@/components/ui/lightweight-tooltip";
import { defineSourceText, useI18n } from "@/lib/i18n";
import { showErrorToast, showSuccessToast } from "@/lib/toastBus";

type TimelineValueType = "number" | "string" | "boolean" | "datetime";

export function TimelineObservationEditor({
  entityId,
  projectId,
  propertyName,
  valueType,
  currentValue,
  effectiveEpochSeconds,
  onSaved,
}: {
  entityId: string;
  projectId: string;
  propertyName: string;
  valueType: string | undefined;
  currentValue: unknown;
  effectiveEpochSeconds: number;
  onSaved: () => void | Promise<void>;
}) {
  const { t: i18nT } = useI18n();
  const [open, setOpen] = useState(false);
  const [value, setValue] = useState<unknown>(currentValue ?? "");
  const [observedAt, setObservedAt] = useState(() =>
    localDateTime(effectiveEpochSeconds),
  );
  const [evidence, setEvidence] = useState("");
  const [saving, setSaving] = useState(false);
  const normalizedType = normalizeValueType(valueType, currentValue);

  async function save(event: FormEvent) {
    event.preventDefault();
    const cleanEvidence = evidence.trim();
    if (!cleanEvidence) {
      showErrorToast("Evidence or a correction reason is required");
      return;
    }
    let normalizedValue: unknown = value;
    if (normalizedType === "number") {
      normalizedValue = Number(value);
      if (!Number.isFinite(normalizedValue)) {
        showErrorToast("Enter a valid number");
        return;
      }
    } else if (normalizedType === "boolean") {
      normalizedValue = value === true || value === "true";
    } else if (normalizedType === "datetime") {
      const parsed = new Date(String(value));
      if (Number.isNaN(parsed.getTime())) {
        showErrorToast("Enter a valid date and time");
        return;
      }
      normalizedValue = parsed.toISOString();
    } else {
      normalizedValue = String(value);
    }

    setSaving(true);
    try {
      await apiFetch(
        `/ontology/entities/${entityId}/timeseries/${encodeURIComponent(propertyName)}/observations`,
        {
          method: "POST",
          body: JSON.stringify({
            project_id: projectId,
            observations: [
              {
                observed_at: new Date(observedAt).toISOString(),
                value: normalizedValue,
                value_type: normalizedType,
                evidence: cleanEvidence,
                idempotency_key: crypto.randomUUID(),
              },
            ],
          }),
        },
      );
      await onSaved();
      showSuccessToast("Timeline observation recorded");
      setOpen(false);
      setEvidence("");
    } catch (error) {
      showErrorToast(
        error instanceof Error ? error.message : "Could not record observation",
      );
    } finally {
      setSaving(false);
    }
  }

  const trigger = (
    <Button
      type="button"
      variant="ghost"
      size="icon-sm"
      aria-label={i18nT("Record a corrected {value0} value", {
        value0: propertyName.replace(/_/g, " "),
      })}
      onClick={() => {
        setValue(currentValue ?? "");
        setObservedAt(localDateTime(effectiveEpochSeconds));
        setOpen(true);
      }}
    >
      <IconPencil className="size-3.5" aria-hidden />
    </Button>
  );

  return (
    <>
      <LightweightTooltip label={defineSourceText("Record corrected value")}>
        {trigger}
      </LightweightTooltip>
      <Dialog open={open} onOpenChange={setOpen}>
        {open ? (
          <DialogContent className="sm:max-w-lg">
            <form onSubmit={save}>
              <DialogHeader>
                <DialogTitle>{i18nT("Record corrected value")}</DialogTitle>
                <DialogDescription>
                  {i18nT(
                    "Timeline history is append-only. Lodge will preserve the prior observation and attribute this correction to you.",
                  )}
                </DialogDescription>
              </DialogHeader>
              <div className="mt-4 grid gap-3">
                <label className="grid gap-1 text-xs font-medium">
                  {i18nT("Value")}
                  <TimelineValueInput
                    value={value}
                    valueType={normalizedType}
                    onChange={setValue}
                  />
                </label>
                <label className="grid gap-1 text-xs font-medium">
                  {i18nT("Observed at")}
                  <Input
                    type="datetime-local"
                    value={observedAt}
                    onChange={(event) => setObservedAt(event.target.value)}
                    required
                  />
                </label>
                <label className="grid gap-1 text-xs font-medium">
                  {i18nT("Evidence or correction reason")}
                  <textarea
                    value={evidence}
                    onChange={(event) => setEvidence(event.target.value)}
                    required
                    maxLength={4000}
                    rows={3}
                    className="w-full resize-y rounded border border-input bg-background px-3 py-2 text-sm focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring"
                  />
                </label>
              </div>
              <DialogFooter className="mt-6">
                <Button
                  type="button"
                  variant="ghost"
                  size="sm"
                  disabled={saving}
                  onClick={() => setOpen(false)}
                >
                  {i18nT("Cancel")}
                </Button>
                <Button type="submit" size="sm" disabled={saving}>
                  {saving ? i18nT("Saving...") : i18nT("Record")}
                </Button>
              </DialogFooter>
            </form>
          </DialogContent>
        ) : null}
      </Dialog>
    </>
  );
}

function TimelineValueInput({
  value,
  valueType,
  onChange,
}: {
  value: unknown;
  valueType: TimelineValueType;
  onChange: (value: unknown) => void;
}) {
  const { t: i18nT } = useI18n();
  if (valueType === "boolean") {
    return (
      <select
        value={String(value)}
        onChange={(event) => onChange(event.target.value === "true")}
        className="h-9 rounded border border-border bg-background px-2 text-sm"
      >
        <option value="true">{i18nT("True")}</option>
        <option value="false">{i18nT("False")}</option>
      </select>
    );
  }
  return (
    <Input
      type={valueType === "number" ? "number" : "text"}
      step={valueType === "number" ? "any" : undefined}
      value={value == null ? "" : String(value)}
      onChange={(event) => onChange(event.target.value)}
      required
    />
  );
}

function normalizeValueType(
  declared: string | undefined,
  value: unknown,
): TimelineValueType {
  if (
    declared === "number" ||
    declared === "string" ||
    declared === "boolean" ||
    declared === "datetime"
  ) {
    return declared;
  }
  if (typeof value === "number") return "number";
  if (typeof value === "boolean") return "boolean";
  return "string";
}

function localDateTime(epochSeconds: number): string {
  const date = new Date(epochSeconds * 1000);
  const offsetMilliseconds = date.getTimezoneOffset() * 60_000;
  return new Date(date.getTime() - offsetMilliseconds)
    .toISOString()
    .slice(0, 16);
}
