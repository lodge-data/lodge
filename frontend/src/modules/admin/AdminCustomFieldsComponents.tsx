/* eslint-disable react-refresh/only-export-components */
import { IconTrash, IconX } from "@tabler/icons-react";
import { useState } from "react";
import { Button } from "@/components/ui/button";
import { CompactIconButton } from "@/components/ui/compact-icon-button";
import { Input } from "@/components/ui/input";
import { formatNumber, formatRelativeAge } from "@/lib/format";
import { assetKindLabel } from "@/modules/admin/adminAssetKinds";
import type { CustomFieldSchema } from "@/modules/custom-fields/api";
import { AdminMetricTile } from "./adminUxControls";
import { defineSourceText, useI18n } from "@/lib/i18n";

export function FieldRow({
  row,
  onDelete,
}: {
  row: CustomFieldSchema;
  onDelete: () => void;
}) {
  const { t: i18nT, rich: i18nRich } = useI18n();
  return (
    <div
      className="grid grid-cols-[minmax(0,1fr)_auto] gap-2 rounded border border-border bg-background px-2 py-2 lg:grid-cols-[minmax(0,1fr)_9rem_8rem_8rem_auto]"
      data-testid={`admin-cf-row-${row.field_name}`}
    >
      <div className="min-w-0">
        <div className="flex flex-wrap items-center gap-1.5">
          <span className="font-medium text-foreground">
            {humanizeFieldName(row.field_name)}
          </span>
          <span className="rounded border border-border bg-muted px-1.5 py-0.5 font-mono text-caption text-muted-foreground">
            {row.field_name}
          </span>
          {row.required && (
            <span className="rounded border border-amber-300 bg-amber-50 px-1.5 py-0.5 text-caption font-medium text-amber-700 dark:border-amber-500/50 dark:bg-amber-500/10 dark:text-amber-300">
              {i18nT("Required")}
            </span>
          )}
        </div>
        <div className="mt-1 text-xs text-muted-foreground">
          {i18nRich("Shown on {value0} asset profiles.", {
            value0: assetKindLabel(row.asset_kind),
          })}
        </div>
      </div>
      <FieldMeta label={defineSourceText("Type")} value={typeLabel(row.field_type)} />
      <FieldMeta label={defineSourceText("Order")} value={String(row.display_order)} />
      <div className="hidden min-w-0 text-xs lg:block">
        <div className="text-muted-foreground">{i18nT("Options")}</div>
        <OptionSummary options={row.options ?? []} />
      </div>
      <div className="flex items-center justify-end">
        <CompactIconButton
          label={defineSourceText("Remove field from asset profiles")}
          onClick={onDelete}
        >
          <IconTrash className="h-4 w-4" />
        </CompactIconButton>
      </div>
      <div className="col-span-full text-caption text-muted-foreground lg:hidden">
        {i18nT("Options:")}
        <OptionSummary options={row.options ?? []} inline />
      </div>
      <div className="col-span-full text-caption text-muted-foreground">
        {i18nT("Updated {value0}", {
          value0: formatRelativeAge(row.updated_at),
        })}
      </div>
    </div>
  );
}

function FieldMeta({ label, value }: { label: string; value: string }) {
  return (
    <div className="hidden text-xs lg:block">
      <div className="text-muted-foreground">{label}</div>
      <div className="text-foreground">{value}</div>
    </div>
  );
}

export function SummaryTile({
  label,
  value,
}: {
  label: string;
  value: number;
  tone: "good" | "warn" | "neutral";
}) {
  return <AdminMetricTile label={label} value={formatNumber(value)} />;
}

export function OptionSummary({
  options,
  inline,
}: {
  options: string[];
  inline?: boolean;
}) {
  const { t: i18nT } = useI18n();
  if (options.length === 0) {
    return <span className="text-muted-foreground">{i18nT("None")}</span>;
  }
  const shown = options.slice(0, inline ? 3 : 4);
  return (
    <span className="inline-flex max-w-full flex-wrap gap-1 align-middle">
      {shown.map((option) => (
        <span
          key={option}
          className="rounded border border-border bg-muted px-1.5 py-0.5 text-caption"
        >
          {option}
        </span>
      ))}
      {options.length > shown.length && (
        <span className="rounded border border-border bg-muted px-1.5 py-0.5 text-caption text-muted-foreground">
          +{options.length - shown.length}
        </span>
      )}
    </span>
  );
}

export function OptionListEditor({
  value,
  onChange,
  ...rest
}: {
  value: string[];
  onChange: (value: string[]) => void;
} & Omit<React.HTMLAttributes<HTMLDivElement>, "onChange">) {
  const { t: i18nT } = useI18n();
  const [draft, setDraft] = useState("");

  function addOption(raw: string) {
    const next = raw.trim();
    if (!next) return;
    if (!value.includes(next)) onChange([...value, next]);
    setDraft("");
  }

  return (
    <div className="space-y-2" {...rest}>
      {value.length > 0 ? (
        <div className="flex flex-wrap gap-1">
          {value.map((option) => (
            <span
              key={option}
              className="inline-flex items-center gap-1 rounded border border-border bg-muted px-1.5 py-0.5 text-xs"
            >
              {option}
              <button
                type="button"
                className="rounded text-muted-foreground hover:text-destructive"
                onClick={() =>
                  onChange(value.filter((item) => item !== option))
                }
                aria-label={i18nT("Remove option {value0}", { value0: option })}
              >
                <IconX className="h-3 w-3" />
              </button>
            </span>
          ))}
        </div>
      ) : (
        <div className="rounded border border-dashed border-border px-3 py-3 text-center text-xs text-muted-foreground">
          {i18nT("No options added.")}
        </div>
      )}
      <div className="flex gap-2">
        <Input
          value={draft}
          onChange={(event) => setDraft(event.target.value)}
          onKeyDown={(event) => {
            if (event.key === "Enter" || event.key === ",") {
              event.preventDefault();
              addOption(draft);
            }
          }}
          placeholder={i18nT("Add option")}
          data-testid="admin-cf-option-input"
        />
        <Button
          type="button"
          variant="outline"
          onClick={() => addOption(draft)}
          disabled={!draft.trim()}
        >
          {i18nT("Add")}
        </Button>
      </div>
    </div>
  );
}

export function Labeled({
  label,
  children,
  className,
}: {
  label: string;
  children: React.ReactNode;
  className?: string;
}) {
  return (
    <div className={`flex flex-col gap-1 ${className ?? ""}`}>
      <label className="text-xs font-medium text-foreground">{label}</label>
      {children}
    </div>
  );
}

export function typeLabel(type: string): string {
  if (type === "text") return defineSourceText("Text");
  if (type === "number") return defineSourceText("Number");
  if (type === "boolean") return defineSourceText("Yes/no");
  if (type === "select") return defineSourceText("Select list");
  return type;
}

export function humanizeFieldName(name: string): string {
  return name
    .split("_")
    .filter(Boolean)
    .map((part) => part.charAt(0).toUpperCase() + part.slice(1))
    .join(" ");
}
