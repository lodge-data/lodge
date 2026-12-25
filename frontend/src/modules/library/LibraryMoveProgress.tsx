import { IconLoader2 } from "@tabler/icons-react";
import { useI18n } from "@/lib/i18n";

export function LibraryMoveProgress({ count }: { count: number }) {
  const { t: i18nT } = useI18n();
  if (!count) return null;
  return (
    <section
      aria-label={i18nT("Move progress")}
      // Floats over the list so the rows do not shift while items move.
      className="pointer-events-none absolute bottom-3 left-1/2 z-10 -translate-x-1/2 rounded-full border bg-background px-3 py-1.5 text-xs shadow-md"
    >
      <div role="status" className="flex min-w-0 items-center gap-2">
        <IconLoader2
          size={14}
          aria-hidden="true"
          className="shrink-0 animate-spin motion-reduce:animate-none text-muted-foreground"
        />
        <span>
          {count === 1
            ? i18nT("Moving 1 item…")
            : i18nT("Moving {count} items…", { count })}
        </span>
      </div>
    </section>
  );
}
