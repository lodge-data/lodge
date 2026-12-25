import { useEffect, useRef } from "react";
import { useI18n } from "@/lib/i18n";

interface GroupHeaderSelectAllProps {
  label: string;
  /** Number of assets in the group. */
  total: number;
  /** Number currently selected from this group. */
  selected: number;
  onToggle: () => void;
}

/** Native checkbox with imperative ``indeterminate`` for the group's
 * tri-state: empty, partial (indeterminate), full. React doesn't
 * support ``indeterminate`` as a prop, so we set it on the DOM node
 * after each render. */
export function GroupHeaderSelectAll({
  label,
  total,
  selected,
  onToggle,
}: GroupHeaderSelectAllProps) {
  const { t: i18nT } = useI18n();
  const ref = useRef<HTMLInputElement | null>(null);
  const allSelected = total > 0 && selected === total;
  const partial = selected > 0 && selected < total;

  useEffect(() => {
    if (ref.current) ref.current.indeterminate = partial;
  }, [partial]);

  return (
    <input
      ref={ref}
      type="checkbox"
      checked={allSelected}
      onChange={onToggle}
      onClick={(e) => e.stopPropagation()}
      aria-label={
        allSelected
          ? i18nT("Deselect all in {value0}", { value0: label })
          : i18nT("Select all {value0} in {value1}", {
              value0: total,
              value1: label,
            })
      }
      data-testid="group-select-all"
      className="text-primary border-border h-3.5 w-3.5 shrink-0 cursor-pointer rounded"
    />
  );
}
