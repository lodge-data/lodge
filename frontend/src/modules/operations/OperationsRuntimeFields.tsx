import type { ReactNode } from "react";
import { cn } from "@/lib/utils";
import { humanize } from "./operationsRuntimeFormat";
import { useI18n } from "@/lib/i18n";

export function InfoSection({
  title,
  children,
}: {
  title: string;
  children: ReactNode;
}) {
  return (
    <section className="min-w-0 border-b border-border bg-background">
      <div className="border-b border-border bg-muted/15 px-4 py-1.5 text-caption font-semibold text-muted-foreground">
        {title}
      </div>
      <div className="max-h-72 overflow-y-auto">{children}</div>
    </section>
  );
}

export function PropertyList({
  properties,
}: {
  properties: Record<string, unknown>;
}) {
  const { t: i18nT } = useI18n();
  const entries = Object.entries(properties).filter(
    ([key, value]) => value !== undefined && !isInternalIdentifier(key, value),
  );
  if (!entries.length) {
    return (
      <p className="px-4 py-3 text-xs text-muted-foreground">
        {i18nT("No visible fields on this object.")}
      </p>
    );
  }
  return (
    <div className="divide-y divide-border/70 text-xs">
      {entries.map(([key, value]) => (
        <div
          key={key}
          className="grid gap-2 px-4 py-2.5 sm:grid-cols-[12rem_minmax(0,1fr)]"
        >
          <div className="truncate font-medium text-muted-foreground">
            {humanize(key)}
          </div>
          <ValueView value={value} />
        </div>
      ))}
    </div>
  );
}

function ValueView({ value, depth = 0 }: { value: unknown; depth?: number }) {
  const { t: i18nT, rich: i18nRich } = useI18n();
  if (value === null || value === undefined || value === "") {
    return <span className="text-muted-foreground">{i18nT("Empty")}</span>;
  }
  if (
    typeof value === "string" ||
    typeof value === "number" ||
    typeof value === "boolean"
  ) {
    const rendered = String(value);
    const isLongIdentifier = rendered.length > 32 && !/\s/.test(rendered);
    return (
      <span
        className={cn(
          "min-w-0 text-foreground",
          isLongIdentifier
            ? "block truncate"
            : "whitespace-pre-wrap break-words",
        )}
        title={isLongIdentifier ? rendered : undefined}
      >
        {rendered}
      </span>
    );
  }
  if (Array.isArray(value)) {
    if (!value.length)
      return <span className="text-muted-foreground">{i18nT("No items")}</span>;
    return (
      <ol className="space-y-1">
        {value.map((item, index) => (
          <li
            key={index}
            className="grid grid-cols-[1.5rem_minmax(0,1fr)] gap-2"
          >
            <span className="text-muted-foreground">{index + 1}.</span>
            <ValueView value={item} depth={depth + 1} />
          </li>
        ))}
      </ol>
    );
  }
  if (typeof value === "object") {
    const entries = Object.entries(value as Record<string, unknown>).filter(
      ([key, child]) => !isInternalIdentifier(key, child),
    );
    if (!entries.length)
      return (
        <span className="text-muted-foreground">{i18nT("No fields")}</span>
      );
    if (depth > 1)
      return (
        <span className="text-muted-foreground">
          {i18nRich("{value0} fields", { value0: entries.length })}
        </span>
      );
    return (
      <dl className="grid gap-1">
        {entries.map(([key, child]) => (
          <div
            key={key}
            className="grid gap-1 sm:grid-cols-[8rem_minmax(0,1fr)]"
          >
            <dt className="truncate text-muted-foreground">{humanize(key)}</dt>
            <dd className="min-w-0">
              <ValueView value={child} depth={depth + 1} />
            </dd>
          </div>
        ))}
      </dl>
    );
  }
  return (
    <span className="text-muted-foreground">{i18nT("Unsupported value")}</span>
  );
}

const UUID_PATTERN =
  /^[0-9a-f]{8}-[0-9a-f]{4}-[1-5][0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$/i;
const INTERNAL_IDENTIFIER_KEYS = new Set([
  "row_key",
  "mapping_id",
  "datatable_id",
  "source_transaction_id",
]);

function isInternalIdentifier(key: string, value: unknown): boolean {
  const normalizedKey = key.trim().toLowerCase();
  return (
    INTERNAL_IDENTIFIER_KEYS.has(normalizedKey) ||
    normalizedKey === "id" ||
    normalizedKey.endsWith("_id") ||
    (typeof value === "string" && UUID_PATTERN.test(value))
  );
}

export function Fact({ label, value }: { label: string; value: string }) {
  return (
    <div className="min-w-28 border-r border-border px-3 py-2 last:border-r-0">
      <div className="text-caption font-medium text-muted-foreground">
        {label}
      </div>
      <div className="truncate text-sm text-foreground">{value}</div>
    </div>
  );
}

export function StatusPill({
  label,
  tone,
}: {
  label: string;
  tone: "muted" | "info" | "success" | "warn" | "danger";
}) {
  return (
    <span
      className={cn(
        "shrink-0 rounded border px-1.5 py-0.5 text-caption font-medium",
        tone === "info" &&
          "border-blue-500/40 bg-blue-500/10 text-blue-700 dark:text-blue-300",
        tone === "success" &&
          "border-emerald-500/40 bg-emerald-500/10 text-emerald-700 dark:text-emerald-300",
        tone === "warn" &&
          "border-amber-500/40 bg-amber-500/10 text-amber-700 dark:text-amber-300",
        tone === "danger" &&
          "border-red-500/40 bg-red-500/10 text-red-700 dark:text-red-300",
        tone === "muted" && "border-border text-muted-foreground",
      )}
    >
      {label}
    </span>
  );
}
