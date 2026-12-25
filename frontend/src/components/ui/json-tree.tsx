import { useState } from "react";
import { IconChevronRight } from "@tabler/icons-react";

import { cn } from "@/lib/utils";
import { useI18n } from "@/lib/i18n";
import type { JsonValue } from "@/lib/jsonContainer";

/** Levels open when the tree first renders. */
const OPEN_DEPTH = 2;
/** Children an open node renders before offering the rest. */
const PAGE = 100;

function Leaf({ value }: { value: JsonValue }) {
  if (value === null)
    return <span className="text-muted-foreground">null</span>;
  if (typeof value === "string")
    return (
      <span className="whitespace-pre-wrap break-words text-foreground">
        "{value}"
      </span>
    );
  return <span className="text-primary">{String(value)}</span>;
}

function Children({
  value,
  depth,
}: {
  value: JsonValue[] | { [key: string]: JsonValue };
  depth: number;
}) {
  const { t } = useI18n();
  const [shown, setShown] = useState(PAGE);
  const entries = Array.isArray(value)
    ? value.map((item, index) => [String(index), item] as const)
    : Object.entries(value);
  const hidden = entries.length - shown;
  return (
    <>
      {entries.slice(0, shown).map(([key, item]) => (
        <Node key={key} name={key} value={item} depth={depth + 1} />
      ))}
      {hidden > 0 && (
        <button
          type="button"
          className="py-0.5 pl-5 text-primary underline-offset-2 hover:underline"
          onClick={() => setShown((count) => count + PAGE)}
        >
          {t("Show {count, plural, one {# more} other {# more}}", {
            count: Math.min(hidden, PAGE),
          })}
          {hidden > PAGE &&
            ` ${t("of {count, plural, one {# left} other {# left}}", { count: hidden })}`}
        </button>
      )}
    </>
  );
}

function Node({
  name,
  value,
  depth,
}: {
  name: string | null;
  value: JsonValue;
  depth: number;
}) {
  const { t } = useI18n();
  const [open, setOpen] = useState(depth < OPEN_DEPTH);
  const label =
    name === null ? null : (
      <span className="text-muted-foreground">{name}: </span>
    );
  if (value === null || typeof value !== "object") {
    return (
      <div className="py-0.5 pl-5">
        {label}
        <Leaf value={value} />
      </div>
    );
  }
  const isArray = Array.isArray(value);
  const [opening, closing] = isArray ? ["[", "]"] : ["{", "}"];
  const count = isArray ? value.length : Object.keys(value).length;
  return (
    <div>
      <button
        type="button"
        aria-expanded={open}
        className="flex w-full items-center gap-1 rounded py-0.5 text-left hover:bg-surface-hover focus-visible:outline-2 focus-visible:outline-ring"
        onClick={() => setOpen((current) => !current)}
      >
        <IconChevronRight
          aria-hidden
          className={cn(
            "size-3.5 shrink-0 transition-transform",
            open && "rotate-90",
          )}
        />
        {label}
        <span className="text-muted-foreground">
          {opening}
          {!open &&
            ` ${
              isArray
                ? t("{count, plural, one {# item} other {# items}}", { count })
                : t("{count, plural, one {# field} other {# fields}}", {
                    count,
                  })
            } ${closing}`}
        </span>
      </button>
      {open && (
        <div className="ml-1.5 border-l border-border pl-2">
          <Children value={value} depth={depth} />
          <div className="pl-5 text-muted-foreground">{closing}</div>
        </div>
      )}
    </div>
  );
}

/** A collapsible view of a JSON object or array; the first levels start open. */
export function JsonTree({
  value,
}: {
  value: JsonValue[] | { [key: string]: JsonValue };
}) {
  return (
    <div
      className="font-mono text-caption leading-snug"
      data-testid="json-tree"
    >
      <Node name={null} value={value} depth={0} />
    </div>
  );
}
