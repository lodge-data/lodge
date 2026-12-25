import { useMemo } from "react";
import {
  IconArrowRight,
  IconCheck,
  IconLock,
  IconLockOpen,
} from "@tabler/icons-react";

import { Button } from "@/components/ui/button";
import { ShowMore } from "@/components/ui/show-more";
import { formatDateTime } from "@/lib/format";
import { defineSourceText as i18nT } from "@/lib/i18n";
import type { AcceptItem, CheckResult } from "./checksApi";
import { causeBlocks } from "./driftCauses";
import { firstSeen, type DriftGroup } from "./driftGroups";
import { CauseBlockView } from "./DriftCause";
import { PersonaChip } from "./personaCheckParts";
import type { KindOf } from "./personaCheckText";

/** "lost 5 athletes", "gained 1 athlete", with the direction's icon and color. */
function Move({
  opens,
  count,
  kind,
}: {
  opens: boolean;
  count: number;
  kind: string;
}) {
  const Icon = opens ? IconLockOpen : IconLock;
  return (
    <span
      className={
        opens
          ? "inline-flex items-center gap-1 text-amber-700 dark:text-amber-400"
          : "inline-flex items-center gap-1 text-destructive"
      }
    >
      <Icon size={16} aria-hidden />
      {opens
        ? i18nT("gained {count} {kind}", { count, kind })
        : i18nT("lost {count} {kind}", { count, kind })}
    </span>
  );
}

/**
 * Personas whose access moved the same way: who, what they lost or gained,
 * then one block per recorded cause with the records it moved.
 */
function DriftChange({
  change,
  result,
  kindOf,
  accept,
  acting,
}: {
  change: DriftGroup;
  result: CheckResult;
  kindOf: KindOf;
  accept: ((items: AcceptItem[]) => void) | null;
  acting: boolean;
}) {
  const seen = firstSeen(change.items);
  const blocks = useMemo(() => causeBlocks(change), [change]);
  return (
    <li className="flex flex-col gap-3 px-4 py-3">
      <div className="flex items-start justify-between gap-3">
        <div className="flex min-w-0 flex-col gap-1.5">
          <div className="flex flex-wrap items-center gap-x-2 gap-y-1 text-sm font-medium">
            <ul aria-label={i18nT("Personas")} className="flex flex-wrap gap-1">
              {change.items.map((item) => (
                <li key={item.persona_id} className="min-w-0">
                  <PersonaChip label={item.persona} />
                </li>
              ))}
            </ul>
            <IconArrowRight
              size={16}
              aria-hidden
              className="text-muted-foreground"
            />
            {change.lost.length > 0 ? (
              <Move
                opens={false}
                count={change.lost.length}
                kind={kindOf(change.group, change.lost.length)}
              />
            ) : null}
            {change.gained.length > 0 ? (
              <Move
                opens
                count={change.gained.length}
                kind={kindOf(change.group, change.gained.length)}
              />
            ) : null}
          </div>
          {seen ? (
            <p className="text-label text-muted-foreground">
              {i18nT("First seen {when}.", { when: formatDateTime(seen) })}
            </p>
          ) : null}
        </div>
        {accept ? (
          <Button
            size="xs"
            variant="outline"
            className="shrink-0"
            disabled={acting}
            title={i18nT("Mark this change as expected")}
            onClick={() =>
              accept(
                change.items.map((item) => ({
                  persona_id: item.persona_id,
                  group: item.group,
                })),
              )
            }
          >
            <IconCheck size={14} />
            {i18nT("Accept")}
          </Button>
        ) : null}
      </div>
      <ShowMore
        items={blocks}
        limit={4}
        render={(shown) => (
          <div className="flex flex-col gap-2">
            {shown.map((block) => (
              <CauseBlockView
                key={block.key}
                block={block}
                items={change.items}
                result={result}
                singular={kindOf(change.group, 1)}
                plural={kindOf(change.group, 2)}
                counted={blocks.length > 1}
              />
            ))}
          </div>
        )}
      />
    </li>
  );
}

export function DriftList({
  changes,
  result,
  kindOf,
  accept,
  acting,
}: {
  changes: DriftGroup[];
  result: CheckResult;
  kindOf: KindOf;
  accept: ((items: AcceptItem[]) => void) | null;
  acting: boolean;
}) {
  if (changes.length === 0) return null;
  return (
    <ul className="flex flex-col divide-y divide-border/60">
      {changes.map((change) => (
        <DriftChange
          key={change.key}
          change={change}
          result={result}
          kindOf={kindOf}
          accept={accept}
          acting={acting}
        />
      ))}
    </ul>
  );
}
