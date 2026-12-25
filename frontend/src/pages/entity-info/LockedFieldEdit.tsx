import { IconPencilOff } from "@tabler/icons-react";

import { Button } from "@/components/ui/button";
import { LightweightTooltip } from "@/components/ui/lightweight-tooltip";
import { useI18n } from "@/lib/i18n";

/**
 * The edit action of a field Lodge cannot change: its source cannot take the
 * edit, so saving would be refused. Shown in place of the pencil, focusable so
 * keyboard users reach the reason too.
 */
export function LockedFieldEdit({
  label,
  reason,
  className,
}: {
  label: string;
  reason: string;
  className?: string;
}) {
  const { t: i18nT } = useI18n();
  return (
    <LightweightTooltip label={reason}>
      <Button
        type="button"
        variant="ghost"
        size="icon-sm"
        className={className}
        aria-disabled="true"
        aria-label={i18nT("{value0} is read-only: {value1}", {
          value0: label,
          value1: reason,
        })}
        onClick={(event) => event.preventDefault()}
      >
        <IconPencilOff className="size-3.5 text-muted-foreground" aria-hidden />
      </Button>
    </LightweightTooltip>
  );
}
