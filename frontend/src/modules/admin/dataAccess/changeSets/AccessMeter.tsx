import { cn } from "@/lib/utils";
import { defineSourceText as i18nT } from "@/lib/i18n";
import type { PersonGroupChange } from "./api";
import { meterParts, type MeterParts, type Part } from "./meterParts";

// Up to this many records, each record is its own cell, so the reader can count them.
const CELL_LIMIT = 40;

const ORDER: Part[] = ["kept", "gained", "lost", "unseen"];

const CELL: Record<Part, string> = {
  kept: "bg-foreground/60",
  gained: "bg-primary",
  lost: "border border-destructive/60 bg-destructive/20",
  unseen: "bg-muted",
};

const BAR: Record<Part, string> = {
  kept: "bg-foreground/60",
  gained: "bg-primary",
  lost: "bg-destructive/45",
  unseen: "",
};

/**
 * One person's view of one kind of record, before and after a change. Few
 * records draw as one cell each; many draw as a bar in proportion.
 */
export function AccessMeter({
  counts,
  label,
}: {
  counts: PersonGroupChange;
  label: string;
}) {
  const parts = meterParts(counts);
  if (counts.total <= CELL_LIMIT)
    return (
      <div role="img" aria-label={label} className="flex w-full gap-1">
        {ORDER.flatMap((part) =>
          Array.from({ length: parts[part] }, (_, index) => (
            <span
              key={`${part}:${index}`}
              data-part={part}
              className={cn("h-4 min-w-0 flex-1 rounded-sm", CELL[part])}
            />
          )),
        )}
      </div>
    );
  return (
    <div
      role="img"
      aria-label={label}
      className="flex h-2.5 w-full overflow-hidden rounded-full bg-muted"
    >
      {ORDER.filter((part) => part !== "unseen" && parts[part] > 0).map(
        (part) => (
          <span
            key={part}
            data-part={part}
            className={BAR[part]}
            style={{ width: `${(parts[part] / counts.total) * 100}%` }}
          />
        ),
      )}
    </div>
  );
}

/** "Keeps 4 · Loses 4", each with the swatch the meter draws it in. */
export function MeterLegend({ parts }: { parts: MeterParts }) {
  const items = [
    {
      part: "kept" as const,
      text: i18nT("Keeps {count}", { count: parts.kept }),
    },
    {
      part: "gained" as const,
      text: i18nT("Gains {count}", { count: parts.gained }),
    },
    {
      part: "lost" as const,
      text: i18nT("Loses {count}", { count: parts.lost }),
    },
  ].filter((item) => parts[item.part] > 0);
  if (items.length === 0) return null;
  return (
    <div className="flex flex-wrap items-center gap-x-3 gap-y-1 text-caption text-muted-foreground">
      {items.map((item) => (
        <span key={item.part} className="inline-flex items-center gap-1.5">
          <span
            aria-hidden
            className={cn("size-2 rounded-[2px]", CELL[item.part])}
          />
          {item.text}
        </span>
      ))}
    </div>
  );
}
