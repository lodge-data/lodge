import { useState } from "react";
import {
  IconCheck,
  IconChevronDown,
  IconChevronUp,
  IconLoader2,
  IconX,
  IconAlertCircle,
} from "@tabler/icons-react";
import { IconAction } from "@/components/ui/icon-action";
import { Button } from "@/components/ui/button";
import { LightweightTooltip } from "@/components/ui/lightweight-tooltip";
import { useI18n } from "@/lib/i18n";
import type { CreateActivity } from "./createActivity";

export function LibraryCreateTray({
  items,
  onDismiss,
}: {
  items: CreateActivity[];
  onDismiss: () => void;
}) {
  const { t: i18nT } = useI18n();
  const [collapsed, setCollapsed] = useState(false);
  const pending = items.filter((item) => item.state === "creating").length;
  const failed = items.filter((item) => item.state === "failed").length;
  const summary = pending
    ? i18nT(
        "{count, plural, one {Creating # item…} other {Creating # items…}}",
        { count: pending },
      )
    : failed
      ? i18nT("{count, plural, one {# item failed} other {# items failed}}", {
          count: failed,
        })
      : i18nT("{count, plural, one {# item created} other {# items created}}", {
          count: items.length,
        });
  return (
    <section
      aria-label={i18nT("Create activity")}
      data-library-create-tray
      className="w-[min(356px,calc(100vw-32px))] overflow-hidden rounded-lg border bg-popover text-popover-foreground shadow-xl"
    >
      <div className="flex h-11 items-center gap-2 bg-zinc-800 px-3 text-white">
        <span
          role="status"
          aria-live="polite"
          className="min-w-0 flex-1 text-sm font-medium"
        >
          {summary}
        </span>
        <IconAction
          size="compact"
          label={
            collapsed ? i18nT("Expand activity") : i18nT("Minimize activity")
          }
          className="text-white hover:bg-white/15 hover:text-white"
          aria-expanded={!collapsed}
          onClick={() => setCollapsed(!collapsed)}
        >
          {collapsed ? (
            <IconChevronUp size={16} />
          ) : (
            <IconChevronDown size={16} />
          )}
        </IconAction>
        {!pending && (
          <IconAction
            size="compact"
            label={i18nT("Close activity")}
            className="text-white hover:bg-white/15 hover:text-white"
            onClick={onDismiss}
          >
            <IconX size={16} />
          </IconAction>
        )}
      </div>
      {!collapsed && (
        <ul className="max-h-64 overflow-y-auto divide-y">
          {items.map((item) => (
            <li key={item.id} className="px-3 py-2.5">
              <div className="flex min-w-0 items-center gap-2.5">
                {item.state === "creating" ? (
                  <IconLoader2
                    aria-hidden
                    className="size-4 shrink-0 animate-spin text-primary"
                  />
                ) : item.state === "failed" ? (
                  <IconAlertCircle
                    aria-hidden
                    className="size-4 shrink-0 text-destructive"
                  />
                ) : (
                  <IconCheck
                    aria-hidden
                    className="size-4 shrink-0 text-emerald-600"
                  />
                )}
                <div className="min-w-0 flex-1">
                  <LightweightTooltip label={item.name}>
                    <p className="truncate text-sm">{item.name}</p>
                  </LightweightTooltip>
                  <p className="text-xs text-muted-foreground">
                    {item.state === "creating"
                      ? i18nT("Creating…")
                      : item.state === "failed"
                        ? i18nT("Could not create it.")
                        : i18nT("Created")}
                  </p>
                </div>
                {item.open && (
                  <Button variant="ghost" size="sm" onClick={item.open}>
                    {i18nT("Open")}
                  </Button>
                )}
              </div>
              {item.error && (
                <p
                  role="alert"
                  className="mt-1 max-h-24 overflow-y-auto whitespace-pre-wrap break-words text-xs text-destructive"
                >
                  {item.error}
                </p>
              )}
            </li>
          ))}
        </ul>
      )}
    </section>
  );
}
