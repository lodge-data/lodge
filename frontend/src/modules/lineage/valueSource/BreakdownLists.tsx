import { IconChevronRight } from "@tabler/icons-react";
import { useState } from "react";
import { useI18n } from "@/lib/i18n";
import { ListButton } from "./ListButton";
import { BREAKDOWN_PAGE } from "./useValueBreakdown";
import { amountText, groupName, groupShare } from "./breakdownText";
import type {
  BreakdownDimension,
  BreakdownRecord,
  BreakdownStep,
  ValueBreakdown,
} from "./valueBreakdownApi";

const ROW =
  "flex w-full items-center justify-between gap-2 px-3 py-1.5 text-left text-xs hover:bg-surface-hover focus-visible:bg-accent focus-visible:outline-none";

/** A group's share of its level, as a thin bar under its name. */
function ShareBar({ share }: { share: number }) {
  return (
    <span aria-hidden className="mt-1 block h-1 w-full overflow-hidden rounded-full bg-muted">
      <span className="block h-full rounded-full bg-primary/70" style={{ width: `${Math.round(share * 1000) / 10}%` }} />
    </span>
  );
}

/**
 * The ways the current level splits (status, linked record, month...), one
 * at a time, each group with its count, amount and share. Choosing a group
 * drills into it.
 */
export function BreakdownGroups({
  breakdown,
  onDrill,
}: {
  breakdown: ValueBreakdown;
  onDrill: (step: BreakdownStep) => void;
}) {
  const i18n = useI18n();
  const { t } = i18n;
  const { dimensions } = breakdown;
  const [chosen, setChosen] = useState<string | null>(dimensions[0]?.id ?? null);
  // A drill or a new answer can drop the chosen split: fall back to the first.
  const active: BreakdownDimension | undefined =
    dimensions.find((dimension) => dimension.id === chosen) ?? dimensions[0];
  if (!active) return null;
  const measure = breakdown.measure;
  return (
    <section aria-label={t("Groups")} className="border-b border-border py-1">
      {dimensions.length > 1 ? (
        <div role="group" aria-label={t("Group by")} className="flex flex-wrap gap-1 px-3 pb-1 pt-0.5">
          {dimensions.map((dimension) => (
            <button
              key={dimension.id}
              type="button"
              data-menu-item
              aria-pressed={dimension.id === active.id}
              onClick={() => setChosen(dimension.id)}
              className="rounded border border-border px-1.5 py-0.5 text-caption text-muted-foreground hover:bg-surface-hover focus-visible:bg-accent focus-visible:outline-none aria-pressed:border-primary aria-pressed:text-foreground"
            >
              {dimension.label}
            </button>
          ))}
        </div>
      ) : (
        <div className="px-3 pb-0.5 pt-0.5 text-caption text-muted-foreground">
          {t("By {dimension}", { dimension: active.label })}
        </div>
      )}
      <ul>
        {active.groups.map((group) => {
          const name = groupName(active, group, i18n);
          return (
            <li key={group.key}>
              <button
                type="button"
                data-menu-item
                className={`${ROW} items-start`}
                onClick={() => onDrill({ dimension: active.id, key: group.key, label: name })}
              >
                <span className="min-w-0 flex-1">
                  <span className="flex items-baseline justify-between gap-2">
                    <span className="min-w-0 truncate font-medium" title={name}>{name}</span>
                    <span className="shrink-0 tabular-nums text-muted-foreground">
                      {measure && group.total !== null
                        ? t("{amount} · {count, plural, one {# record} other {# records}}", {
                            amount: amountText(group.total, i18n),
                            count: group.count,
                          })
                        : t("{count, plural, one {# record} other {# records}}", { count: group.count })}
                    </span>
                  </span>
                  <ShareBar share={groupShare(group, breakdown)} />
                </span>
                <IconChevronRight size={12} aria-hidden className="mt-0.5 shrink-0 text-muted-foreground" />
              </button>
            </li>
          );
        })}
      </ul>
    </section>
  );
}

/** One page of records at this level, largest first; each opens its own menu. */
export function BreakdownRecordList({
  breakdown,
  items,
  onSelect,
  onMore,
  loadingMore,
}: {
  breakdown: ValueBreakdown;
  items: BreakdownRecord[];
  onSelect: (record: BreakdownRecord) => void;
  onMore: () => void;
  loadingMore: boolean;
}) {
  const i18n = useI18n();
  const { t } = i18n;
  const severalTypes = breakdown.types.length > 1;
  const remaining = breakdown.records.total - items.length;
  if (items.length === 0) {
    return <p className="px-3 py-2 text-caption text-muted-foreground">{t("No records match.")}</p>;
  }
  return (
    <>
      <ol>
        {items.map((record) => (
          <li key={record.id}>
            <button type="button" data-menu-item className={ROW} onClick={() => onSelect(record)}>
              <span className="min-w-0">
                <span className="block truncate font-medium" title={record.name ?? undefined}>
                  {record.name ?? record.type_label}
                </span>
                {severalTypes && record.name ? (
                  <span className="block truncate text-caption text-muted-foreground">{record.type_label}</span>
                ) : null}
              </span>
              <span className="flex shrink-0 items-center gap-1">
                {breakdown.measure ? (
                  <span className="tabular-nums text-muted-foreground">
                    {record.measure === null ? t("No value") : amountText(record.measure, i18n)}
                  </span>
                ) : null}
                <IconChevronRight size={12} aria-hidden className="text-muted-foreground" />
              </span>
            </button>
          </li>
        ))}
      </ol>
      {breakdown.records.has_more ? (
        <ListButton onClick={onMore} disabled={loadingMore}>
          {loadingMore
            ? t("Loading...")
            : t("Show {value0} more", { value0: Math.min(BREAKDOWN_PAGE, remaining) })}
        </ListButton>
      ) : null}
    </>
  );
}
