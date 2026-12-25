import { IconAlertTriangle } from "@tabler/icons-react";

import { ShowMore } from "@/components/ui/show-more";
import { defineSourceText as i18nT } from "@/lib/i18n";
import type { CheckResult, Violation } from "./checksApi";
import { CheckRecordChip } from "./CheckRecordName";
import { ToneDisc } from "./personaCheckParts";
import { expectText, type KindOf } from "./personaCheckText";

/** Broken expectations: who opens more or fewer records of a kind than they should, and which. */
export function ViolationList({
  items,
  result,
  kindOf,
}: {
  items: Violation[];
  result: CheckResult;
  kindOf: KindOf;
}) {
  if (items.length === 0) return null;
  return (
    <ul className="flex flex-col divide-y divide-border/60">
      {items.map((item) => (
        <li
          key={`${item.persona_id}:${item.group}`}
          className="flex gap-3 px-4 py-3"
        >
          <ToneDisc tone="danger">
            <IconAlertTriangle size={16} />
          </ToneDisc>
          <div className="flex min-w-0 flex-1 flex-col gap-1.5">
            <p className="text-body font-medium">
              {i18nT(
                "{persona} opens {count} of {total} {kind}. Expected: {expected}.",
                {
                  persona: item.persona,
                  count: item.count,
                  total: item.total,
                  kind: kindOf(item.group, item.total),
                  expected: expectText(item),
                },
              )}
            </p>
            <ShowMore
              items={item.records}
              render={(shown) => (
                <div className="flex flex-wrap gap-1">
                  {shown.map((id) => (
                    <CheckRecordChip
                      key={id}
                      id={id}
                      result={result}
                      singular={kindOf(item.group, 1)}
                    />
                  ))}
                </div>
              )}
            />
          </div>
        </li>
      ))}
    </ul>
  );
}
