import { IconChevronDown, IconChevronUp } from "@tabler/icons-react";
import { useState, type ReactNode } from "react";

import { Button } from "@/components/ui/button";
import { defineSourceText as i18nT } from "@/lib/i18n";

/** The first few items, with a toggle for the rest. */
export function ShowMore<T>({
  items,
  render,
  limit = 10,
}: {
  items: T[];
  render: (shown: T[]) => ReactNode;
  /** How many show before the toggle. */
  limit?: number;
}) {
  const [open, setOpen] = useState(false);
  if (items.length === 0) return null;
  return (
    <>
      {render(open ? items : items.slice(0, limit))}
      {items.length > limit ? (
        <Button
          size="xs"
          variant="ghost"
          className="self-start"
          aria-expanded={open}
          onClick={() => setOpen(!open)}
        >
          {open ? <IconChevronUp size={14} /> : <IconChevronDown size={14} />}
          {open
            ? i18nT("Show fewer")
            : i18nT("+{count} more", { count: items.length - limit })}
        </Button>
      ) : null}
    </>
  );
}
