import { Fragment, type ReactNode } from "react";
import { cn } from "@/lib/utils";

import { LongText } from "./LongText";

/** Recursively renders a JSONB-style property bag as a readable
 * key/value list instead of a raw ``JSON.stringify`` dump.
 *
 * The entity ``properties`` column is a free-form blob (researchers
 * extract whatever fields their source material warrants), so this
 * has to handle arbitrary nesting. The rules:
 *
 * - Strings render with ``whitespace-pre-wrap`` so embedded newlines
 *   and definition lists keep their structure. Very long strings
 *   show a preview with a Show all toggle (``LongText``).
 * - Arrays of primitives render as comma-separated chips.
 * - Arrays of objects render as a numbered list, each object
 *   indented and recursively rendered.
 * - Nested objects render as an indented sub-list.
 * - ``null`` / ``undefined`` / empty string render as an em-dash
 *   so the field's presence is still visible.
 *
 * Keys are humanised (``key_property`` -> ``Key Property``,
 * ``chapterReference`` -> ``Chapter Reference``).
 */
export function PropertiesList({
  value,
  depth = 0,
  decorateValue,
}: {
  value: unknown;
  depth?: number;
  /** Optional per-key slot rendered after the top-level value (only
   * fires at ``depth=0``) — lets a caller annotate each materialized
   * property with extra inline content. The slot receives the raw
   * key (e.g. ``salary``), not the humanized one, so the decorator
   * can key off whatever index the caller built. Returning ``null``
   * renders nothing. */
  decorateValue?: (key: string) => ReactNode;
}) {
  if (value === null || value === undefined || value === "") {
    return <span className="text-muted-foreground">—</span>;
  }

  if (typeof value === "string") {
    return <LongText text={value} />;
  }

  if (typeof value === "number" || typeof value === "boolean") {
    return <span>{String(value)}</span>;
  }

  if (Array.isArray(value)) {
    if (value.length === 0) {
      return <span className="text-muted-foreground">—</span>;
    }
    const allPrimitive = value.every(
      (v) => v === null || typeof v !== "object",
    );
    if (allPrimitive) {
      return (
        <div className="flex flex-wrap gap-1.5">
          {value.map((v, i) => (
            <span
              key={i}
              className="bg-muted/60 text-foreground rounded px-2 py-0.5 text-xs"
            >
              {v === null ? "—" : String(v)}
            </span>
          ))}
        </div>
      );
    }
    return (
      <ol className="list-decimal space-y-2 pl-5">
        {value.map((v, i) => (
          <li key={i}>
            <PropertiesList value={v} depth={depth + 1} />
          </li>
        ))}
      </ol>
    );
  }

  if (typeof value === "object") {
    const entries = Object.entries(value as Record<string, unknown>);
    if (entries.length === 0) {
      return <span className="text-muted-foreground">—</span>;
    }
    return (
      <dl
        className={cn(
          "grid grid-cols-1 gap-x-3 gap-y-1.5 md:grid-cols-[160px_1fr]",
          depth > 0 && "border-border/60 mt-1 border-l pl-3",
        )}
      >
        {entries.map(([key, v]) => (
          <Fragment key={key}>
            <dt className="text-muted-foreground text-xs uppercase tracking-wide md:pt-0.5">
              {humanizeKey(key)}
            </dt>
            <dd className="text-sm">
              <PropertiesList value={v} depth={depth + 1} />
              {depth === 0 && decorateValue?.(key)}
            </dd>
          </Fragment>
        ))}
      </dl>
    );
  }

  return (<span>{String(value)}</span>) as ReactNode;
}

function humanizeKey(key: string): string {
  return key
    .replace(/_/g, " ")
    .replace(/([a-z])([A-Z])/g, "$1 $2")
    .replace(/\b\w/g, (c) => c.toUpperCase());
}
