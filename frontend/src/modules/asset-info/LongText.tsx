import { useState } from "react";

import { useI18n } from "@/lib/i18n";

/** Text longer than this shows a preview and a Show all toggle. */
export const LONG_TEXT_LIMIT = 400;
const PREVIEW_LENGTH = 240;

/**
 * A text value that stays readable when it is very long, such as a route
 * geometry stored as thousands of coordinates. Short text renders as is; long
 * text shows its start and a toggle that reveals the whole value.
 */
export function LongText({ text }: { text: string }) {
  const { t: i18nT, formatNumber } = useI18n();
  const [open, setOpen] = useState(false);
  if (text.length <= LONG_TEXT_LIMIT) {
    return <span className="whitespace-pre-wrap">{text}</span>;
  }
  return (
    <span className="min-w-0">
      <span
        className={open ? "whitespace-pre-wrap break-all" : "break-all"}
        data-testid="long-text-value"
      >
        {open ? text : `${text.slice(0, PREVIEW_LENGTH)}…`}
      </span>{" "}
      <button
        type="button"
        className="text-xs font-medium text-primary hover:underline"
        aria-expanded={open}
        onClick={() => setOpen((value) => !value)}
      >
        {open
          ? i18nT("Show less")
          : i18nT("Show all {count} characters", { count: formatNumber(text.length) })}
      </button>
    </span>
  );
}
