import { IconChevronLeft } from "@tabler/icons-react";
import { useI18n } from "@/lib/i18n";

/** The title bar of a value menu panel, with Back when there is somewhere to go. */
export function ValueMenuHeader({
  title,
  subtitle,
  onBack,
}: {
  title: string;
  subtitle?: string | null;
  onBack: (() => void) | null;
}) {
  const { t: i18nT } = useI18n();
  return (
    <div className="flex shrink-0 items-center gap-1 border-b border-border px-2 py-1.5">
      {onBack ? (
        <button
          type="button"
          onClick={onBack}
          aria-label={i18nT("Back")}
          className="rounded p-0.5 text-muted-foreground hover:bg-surface-hover hover:text-foreground"
        >
          <IconChevronLeft size={14} aria-hidden />
        </button>
      ) : null}
      <div className="min-w-0 px-1">
        <div className="break-words text-xs font-medium">{title}</div>
        {subtitle ? <div className="break-words text-caption text-muted-foreground">{subtitle}</div> : null}
      </div>
    </div>
  );
}
