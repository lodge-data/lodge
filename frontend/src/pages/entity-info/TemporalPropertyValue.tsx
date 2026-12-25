import { useCallback, useState } from "react";
import {
  IconChevronDown,
  IconChevronRight,
  IconPencil,
} from "@tabler/icons-react";

import { apiFetch } from "@/api/client";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import {
  Dialog,
  DialogContent,
  DialogHeader,
  DialogTitle,
  DialogDescription,
} from "@/components/ui/dialog";
import { LightweightTooltip } from "@/components/ui/lightweight-tooltip";
import { PropertiesList } from "@/modules/asset-info/PropertiesList";
import { defineSourceText, useI18n } from "@/lib/i18n";

import { isRecordedStart } from "./propertySchema";
import {
  announceSavedEdit,
  refusedEditMessage,
  sourceWritebackOutcomes,
} from "./sourceWritebackFeedback";
import { ValueFlag } from "./ValueFlag";
import type { DatedHistories } from "./useDatedHistories";
import { LockedFieldEdit } from "./LockedFieldEdit";

/** A dated instant as a UTC calendar day: the server renders instants in
 *  its own zone, and a midnight-UTC start must not read as the day before. */
function day(value: string | null): string | null {
  if (!value) return null;
  const parsed = Date.parse(value);
  return Number.isNaN(parsed)
    ? value.slice(0, 10)
    : new Date(parsed).toISOString().slice(0, 10);
}

/**
 * A time-varying property on the profile: its current value, the dated history
 * behind it, and a flag with a fix when the value stored has no dates at all.
 */
export function TemporalPropertyValue({
  entityId,
  property,
  storedValue,
  histories,
  onSaved,
}: {
  entityId: string;
  property: string;
  storedValue: unknown;
  histories: DatedHistories;
  onSaved: () => void | Promise<void>;
}) {
  const { t: i18nT } = useI18n();
  const [open, setOpen] = useState(false);
  const [fixing, setFixing] = useState(false);

  const saved = useCallback(async () => {
    setFixing(false);
    await onSaved();
  }, [onSaved]);

  if (histories.status === "loading" || histories.status === "idle") {
    return (
      <span
        className="block h-4 w-32 animate-pulse rounded bg-muted"
        aria-label={i18nT("Loading dated values")}
        data-testid="temporal-value-loading"
      />
    );
  }
  if (histories.status === "error") {
    return (
      <div className="space-y-1">
        <PropertiesList value={storedValue} />
        <p className="text-caption text-destructive">{histories.message}</p>
      </div>
    );
  }

  const points = histories.histories[property] ?? [];
  const hasStored =
    storedValue !== null && storedValue !== undefined && storedValue !== "";
  if (points.length === 0) {
    return (
      <div className="min-w-0 space-y-1" data-testid="temporal-value">
        {hasStored ? (
          <div className="flex min-w-0 flex-wrap items-center gap-1.5">
            <PropertiesList value={storedValue} />
            <ValueFlag
              label={i18nT("undated")}
              tip={i18nT(
                "This value changes over time but has no date range. Add the date it began so its history is kept.",
              )}
              testId="temporal-value-undated"
            />
            {!fixing ? (
              <Button
                variant="outline"
                size="sm"
                className="h-6 px-2 text-caption"
                onClick={() => setFixing(true)}
              >
                {i18nT("Add dates")}
              </Button>
            ) : null}
          </div>
        ) : (
          <span className="text-xs text-muted-foreground">
            {i18nT("No dated values yet")}
          </span>
        )}
        {fixing ? (
          <DatedValueForm
            entityId={entityId}
            property={property}
            initialValue={storedValue}
            onCancel={() => setFixing(false)}
            onSaved={saved}
          />
        ) : null}
      </div>
    );
  }

  const current = histories.current[property] ?? null;
  const ordered = [...points].sort((a, b) =>
    (b.valid_from ?? b.timestamp).localeCompare(a.valid_from ?? a.timestamp),
  );
  return (
    <div className="min-w-0 space-y-1" data-testid="temporal-value">
      <div className="flex min-w-0 flex-wrap items-center gap-1.5">
        {current ? (
          <>
            <PropertiesList value={current.value} />
            <span className="text-caption text-muted-foreground">
              {isRecordedStart(points, current.at)
                ? i18nT("since {date}", { date: day(current.at) ?? "" })
                : i18nT("as of {date}", { date: day(current.at) ?? "" })}
            </span>
          </>
        ) : (
          <span className="text-xs text-muted-foreground">
            {i18nT("No value holds today")}
          </span>
        )}
        <button
          type="button"
          aria-expanded={open}
          data-testid="temporal-value-history-toggle"
          onClick={() => setOpen((value) => !value)}
          className="inline-flex items-center gap-0.5 text-caption text-muted-foreground hover:text-foreground"
        >
          {open ? (
            <IconChevronDown className="h-3 w-3" aria-hidden="true" />
          ) : (
            <IconChevronRight className="h-3 w-3" aria-hidden="true" />
          )}
          {i18nT("History ({count})", { count: points.length })}
        </button>
      </div>
      {open ? (
        <ol
          className="max-h-48 space-y-0.5 overflow-y-auto border-l border-border pl-2"
          data-testid="temporal-value-history"
        >
          {ordered.map((point, index) => (
            <li
              key={`${point.valid_from ?? point.timestamp}-${index}`}
              className="flex min-w-0 flex-wrap items-baseline gap-x-3 text-xs"
            >
              <span className="min-w-0 break-words">
                <PropertiesList value={point.value} />
              </span>
              <span className="whitespace-nowrap text-caption text-muted-foreground">
                {point.valid_from
                  ? i18nT("{from} to {to}", {
                      from: day(point.valid_from) ?? "",
                      to: day(point.valid_to) ?? i18nT("now"),
                    })
                  : i18nT("Observed {date}; validity dates unknown", {
                      date: day(point.timestamp) ?? "",
                    })}
              </span>
            </li>
          ))}
          {!histories.complete ? (
            <li className="text-caption text-muted-foreground">
              {i18nT(
                "More dated values exist. Open the Timeline tab for all of them.",
              )}
            </li>
          ) : null}
        </ol>
      ) : null}
    </div>
  );
}

/** Append a dated value through the same form used to repair an undated value. */
export function TemporalPropertyEditor({
  entityId,
  property,
  initialValue,
  onSaved,
  lockedReason,
}: {
  entityId: string;
  property: string;
  initialValue: unknown;
  onSaved: () => void | Promise<void>;
  /** Why the property's source cannot take an edit: shown read-only with this reason. */
  lockedReason?: string;
}) {
  const { t: i18nT } = useI18n();
  const [open, setOpen] = useState(false);
  if (lockedReason)
    return <LockedFieldEdit label={property} reason={lockedReason} />;
  return (
    <>
      <LightweightTooltip label={defineSourceText("Add dated value")}>
        <Button
          type="button"
          variant="ghost"
          size="icon-sm"
          aria-label={i18nT("Add dated value for {property}", { property })}
          onClick={() => setOpen(true)}
        >
          <IconPencil className="size-3.5" aria-hidden />
        </Button>
      </LightweightTooltip>
      <Dialog open={open} onOpenChange={setOpen}>
        {open ? (
          <DialogContent className="sm:max-w-2xl">
            <DialogHeader>
              <DialogTitle>
                {i18nT("Update {property}", { property })}
              </DialogTitle>
              <DialogDescription>
                {i18nT(
                  "Enter the dates this value holds. Earlier values stay in its history.",
                )}
              </DialogDescription>
            </DialogHeader>
            <DatedValueForm
              entityId={entityId}
              property={property}
              initialValue={initialValue}
              onCancel={() => setOpen(false)}
              onSaved={async () => {
                await onSaved();
                setOpen(false);
              }}
            />
          </DialogContent>
        ) : null}
      </Dialog>
    </>
  );
}

function DatedValueForm({
  entityId,
  property,
  initialValue,
  onCancel,
  onSaved,
}: {
  entityId: string;
  property: string;
  initialValue: unknown;
  onCancel: () => void;
  onSaved: () => void | Promise<void>;
}) {
  const { t: i18nT } = useI18n();
  const [value, setValue] = useState(
    typeof initialValue === "string"
      ? initialValue
      : JSON.stringify(initialValue ?? ""),
  );
  const [validFrom, setValidFrom] = useState("");
  const [validTo, setValidTo] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const submit = async () => {
    setBusy(true);
    setError(null);
    try {
      const response = await apiFetch<unknown>(
        `/ontology/entities/${entityId}/profile`,
        {
          method: "PATCH",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({
            properties: {
              [property]: {
                value:
                  typeof initialValue === "string" ? value : parseLoose(value),
                valid_from: validFrom,
                ...(validTo ? { valid_to: validTo } : {}),
              },
            },
          }),
        },
      );
      await onSaved();
      const outcomes = sourceWritebackOutcomes(response);
      if (outcomes.length > 0) {
        announceSavedEdit(defineSourceText("Dated value saved."), outcomes);
      }
    } catch (caught) {
      setError(
        refusedEditMessage(caught) ??
          (caught instanceof Error ? caught.message : String(caught)),
      );
    } finally {
      setBusy(false);
    }
  };

  return (
    <form
      className="grid gap-1.5 rounded-md border border-border p-2 sm:grid-cols-[minmax(0,1fr)_8.5rem_8.5rem]"
      data-testid="temporal-value-fix"
      onSubmit={(event) => {
        event.preventDefault();
        void submit();
      }}
    >
      <Input
        aria-label={i18nT("Value")}
        className="h-7 text-xs"
        value={value}
        onChange={(event) => setValue(event.target.value)}
      />
      <Input
        type="date"
        required
        aria-label={i18nT("Valid from")}
        className="h-7 text-xs"
        value={validFrom}
        onChange={(event) => setValidFrom(event.target.value)}
      />
      <Input
        type="date"
        aria-label={i18nT("Valid to, optional")}
        className="h-7 text-xs"
        value={validTo}
        onChange={(event) => setValidTo(event.target.value)}
      />
      <div className="flex items-center gap-1.5 sm:col-span-3">
        <Button
          type="submit"
          size="sm"
          className="h-6 px-2 text-caption"
          disabled={busy || !validFrom}
        >
          {i18nT("Save dated value")}
        </Button>
        <Button
          type="button"
          variant="ghost"
          size="sm"
          className="h-6 px-2 text-caption"
          onClick={onCancel}
        >
          {i18nT("Cancel")}
        </Button>
        {error ? (
          <span role="alert" className="min-w-0 text-caption text-destructive">
            {error}
          </span>
        ) : null}
      </div>
    </form>
  );
}

function parseLoose(text: string): unknown {
  try {
    return JSON.parse(text);
  } catch {
    return text;
  }
}
