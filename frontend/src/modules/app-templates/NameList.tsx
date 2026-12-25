import { useState } from "react";

import { useI18n } from "@/lib/i18n";

/** Names shown inline before "+N more", which expands the full list in place. */
const SHOWN_NAMES = 4;

export function NameList({ lead, names }: { lead: string; names: string[] }) {
  const { t: i18nT } = useI18n();
  const [expanded, setExpanded] = useState(false);
  const rest = names.length - SHOWN_NAMES;
  const shown = expanded || rest <= 0 ? names : names.slice(0, SHOWN_NAMES);
  return (
    <span className="min-w-0">
      {lead} {shown.join(", ")}
      {rest > 0 ? (
        <>
          {" "}
          <button
            type="button"
            aria-expanded={expanded}
            onClick={() => setExpanded((open) => !open)}
            className="rounded-sm underline decoration-dotted underline-offset-2 hover:text-foreground focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring"
          >
            {expanded
              ? i18nT("Show fewer")
              : i18nT("+{value0} more", { value0: rest })}
          </button>
        </>
      ) : null}
    </span>
  );
}
