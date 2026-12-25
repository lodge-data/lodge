import { IconCategory } from "@tabler/icons-react";
import { Button } from "@/components/ui/button";
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuTrigger,
} from "@/components/ui/dropdown-menu";
import {
  GROUP_BY_LABELS,
  GROUP_BY_VALUES,
  type GroupBy,
} from "@/modules/workspace/savedViews";
import { useI18n } from "@/lib/i18n";

export function GroupByMenu({
  value,
  onChange,
  open,
  onOpenChange,
}: {
  value: GroupBy;
  onChange: (next: GroupBy) => void;
  open?: boolean;
  onOpenChange?: (open: boolean) => void;
}) {
  const { t: i18nT } = useI18n();
  return (
    <DropdownMenu open={open} onOpenChange={onOpenChange}>
      <DropdownMenuTrigger asChild>
        <Button
          variant="outline"
          size="xs"
          className="gap-1 px-1.5"
          data-testid="workspace-groupby-trigger"
          aria-label={i18nT("Group by {value0}", {
            value0: i18nT(GROUP_BY_LABELS[value]),
          })}
          title={i18nT("Group by {value0}", { value0: i18nT(GROUP_BY_LABELS[value]) })}
        >
          <IconCategory className="h-3.5 w-3.5" />
          {i18nT(GROUP_BY_LABELS[value])}
        </Button>
      </DropdownMenuTrigger>
      <DropdownMenuContent align="end">
        {GROUP_BY_VALUES.map((option) => (
          <DropdownMenuItem
            key={option}
            onSelect={() => onChange(option)}
            data-testid={`workspace-groupby-option-${option}`}
            data-active={option === value ? "true" : undefined}
          >
            {i18nT(GROUP_BY_LABELS[option])}
          </DropdownMenuItem>
        ))}
      </DropdownMenuContent>
    </DropdownMenu>
  );
}
