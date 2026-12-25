import { useState } from "react";
import { useI18n } from "@/lib/i18n";
import { ListButton } from "./ListButton";

/** How many rows a list shows before "Show more" reveals the next set. */
const LIST_STEP = 25;

/** A list shown a step at a time, so nothing is cut off: every "more"
 *  reveals the next step. */
export function useStepped<T>(items: readonly T[]) {
  const { t } = useI18n();
  const [shown, setShown] = useState(LIST_STEP);
  return {
    visible: items.slice(0, shown),
    more:
      shown < items.length ? (
        <ListButton onClick={() => setShown(shown + LIST_STEP)}>
          {t("Show {value0} more", { value0: Math.min(LIST_STEP, items.length - shown) })}
        </ListButton>
      ) : null,
  };
}
