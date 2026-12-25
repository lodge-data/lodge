import { IconArrowsDiff, IconX } from "@tabler/icons-react";

import { Button } from "@/components/ui/button";
import {
  Tooltip,
  TooltipContent,
  TooltipTrigger,
} from "@/components/ui/tooltip";
import { defineSourceText, useI18n } from "@/lib/i18n";

export function SpatialComparisonControl({
  active,
  disabled,
  onToggle,
}: {
  active: boolean;
  disabled: boolean;
  onToggle: () => void;
}) {
  const { t: i18nT } = useI18n();
  const label = active ? defineSourceText("Clear spatial comparison") : defineSourceText("Pin comparison baseline");
  return (
    <Tooltip>
      <TooltipTrigger asChild>
        <Button
          size="icon"
          variant={active ? "default" : "secondary"}
          className="size-8 shrink-0"
          aria-label={label}
          onClick={onToggle}
          disabled={disabled}
        >
          {active ? (
            <IconX className="size-4" />
          ) : (
            <IconArrowsDiff className="size-4" />
          )}
        </Button>
      </TooltipTrigger>
      <TooltipContent side="bottom">
        {active ? label : i18nT("Pin this time, then scrub to compare")}
      </TooltipContent>
    </Tooltip>
  );
}
