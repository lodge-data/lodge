import { IconChevronDown } from "@tabler/icons-react";

import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuLabel,
  DropdownMenuRadioGroup,
  DropdownMenuRadioItem,
  DropdownMenuSeparator,
  DropdownMenuTrigger,
} from "@/components/ui/dropdown-menu";
import { Skeleton } from "@/components/ui/skeleton";
import { formatNumber, useI18n } from "@/lib/i18n";
import {
  pendingCount,
  rankResolutionTypes,
  runState,
  type ResolutionTypeActivity,
  type ResolutionTypeOption,
} from "./resolutionTypeActivity";
import { compactCount } from "./uiHelpers";

const RUN_STATE_LABEL: Record<string, string> = {
  running: "Running",
  cancelling: "Cancelling",
  queued: "Queued",
  pending: "Queued",
};

function ActivityMarks({
  activity,
  name,
}: {
  activity: ResolutionTypeActivity;
  name: string;
}) {
  const { locale } = useI18n();
  if (activity.status === "loading") {
    return <Skeleton className="h-3.5 w-7 shrink-0" />;
  }
  const pending = pendingCount(activity, name);
  const run = runState(activity, name);
  return (
    <>
      {run ? (
        <span className="shrink-0 text-[10px] font-medium text-primary">
          {RUN_STATE_LABEL[run] ?? run}
        </span>
      ) : null}
      {pending > 0 ? (
        <span
          className="shrink-0 rounded-sm bg-amber-500/15 px-1 text-[10px] tabular-nums text-amber-600 dark:text-amber-400"
          title={`${formatNumber(pending, locale)} need review`}
        >
          {compactCount(pending)}
        </span>
      ) : null}
    </>
  );
}

export function ResolutionTypePicker({
  options,
  value,
  activity,
  onChange,
}: {
  options: ResolutionTypeOption[];
  value: string;
  activity: ResolutionTypeActivity;
  onChange: (name: string) => void;
}) {
  const { busy, rest } = rankResolutionTypes(options, activity);
  const selected = options.find((option) => option.name === value);
  const label = selected?.label || value || "Choose object type";
  const renderItems = (group: ResolutionTypeOption[]) =>
    group.map((option) => (
      <DropdownMenuRadioItem
        key={option.name}
        value={option.name}
        className="items-start gap-2 text-xs"
      >
        <span className="min-w-0 flex-1 break-words">{option.label}</span>
        <ActivityMarks activity={activity} name={option.name} />
      </DropdownMenuRadioItem>
    ));

  return (
    <DropdownMenu>
      <DropdownMenuTrigger
        aria-label="Entity type to resolve"
        title={label}
        className="flex h-7 min-w-0 max-w-72 items-center gap-1.5 rounded border border-border bg-background px-2 text-xs font-medium outline-none focus-visible:ring-2 focus-visible:ring-ring"
      >
        <span className="min-w-0 truncate">{label}</span>
        <ActivityMarks activity={activity} name={value} />
        <IconChevronDown className="h-3.5 w-3.5 shrink-0 text-muted-foreground" />
      </DropdownMenuTrigger>
      <DropdownMenuContent align="start" className="w-72">
        <DropdownMenuRadioGroup value={value} onValueChange={onChange}>
          {activity.status === "error" ? (
            <p className="px-2 py-1 text-[11px] text-muted-foreground">
              Review counts unavailable: {activity.message}
            </p>
          ) : null}
          {busy.length ? (
            <>
              <DropdownMenuLabel className="text-[11px] text-muted-foreground">
                Pending review or running
              </DropdownMenuLabel>
              {renderItems(busy)}
              <DropdownMenuSeparator />
              <DropdownMenuLabel className="text-[11px] text-muted-foreground">
                Other types
              </DropdownMenuLabel>
            </>
          ) : null}
          {renderItems(rest)}
        </DropdownMenuRadioGroup>
      </DropdownMenuContent>
    </DropdownMenu>
  );
}
