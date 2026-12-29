/**
 * The Apps page's filters and view controls. A control shows only when it can
 * change something: no organization filter for apps of one organization, no
 * status filter when every app has the same one.
 */

import { IconChevronDown, IconLayoutGrid, IconLayoutList } from "@tabler/icons-react";
import { Button } from "@/components/ui/button";
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuRadioGroup,
  DropdownMenuRadioItem,
  DropdownMenuTrigger,
} from "@/components/ui/dropdown-menu";
import { SegmentedControl } from "@/components/ui/segmented-control";
import { useI18n } from "@/lib/i18n";
import { cn } from "@/lib/utils";
import type { AppsPageApp } from "@/modules/apps-page/appsPageData";
import {
  isFiltering,
  organizationChoices,
  projectChoices,
  type AppsFilter,
  type AppsGrouping,
  type AppsLayout,
  type AppsOrder,
  type AppsPreferences,
  type AppsStatus,
} from "@/modules/apps-page/appsPageView";

const EVERY = "";

interface Option {
  value: string;
  label: string;
  count?: number;
}

/** A pill naming what is chosen, which opens the choices. */
function Choice({
  label,
  value,
  options,
  onChange,
  active = false,
}: {
  /** What is being chosen, such as "Project". */
  label: string;
  value: string;
  options: Option[];
  onChange: (value: string) => void;
  /** Drawn as a filter that is narrowing the list. */
  active?: boolean;
}) {
  const chosen = options.find((option) => option.value === value)?.label ?? label;
  return (
    <DropdownMenu>
      <DropdownMenuTrigger asChild>
        <button
          type="button"
          aria-label={`${label}: ${chosen}`}
          className={cn(
            "flex h-8 min-w-0 max-w-56 items-center gap-1 rounded-full px-3 text-meta transition-colors focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring",
            active
              ? "bg-surface-active font-medium text-primary"
              : "text-muted-foreground hover:bg-surface-hover hover:text-foreground",
          )}
        >
          <span className="truncate">{chosen}</span>
          <IconChevronDown className="size-3.5 shrink-0" aria-hidden="true" />
        </button>
      </DropdownMenuTrigger>
      <DropdownMenuContent align="start" className="max-h-96 min-w-48 max-w-80">
        <DropdownMenuRadioGroup value={value} onValueChange={onChange}>
          {options.map((option) => (
            <DropdownMenuRadioItem key={option.value} value={option.value}>
              <span className="min-w-0 flex-1 break-words">{option.label}</span>
              {option.count !== undefined ? (
                <span className="ml-3 text-label tabular-nums text-muted-foreground">
                  {option.count}
                </span>
              ) : null}
            </DropdownMenuRadioItem>
          ))}
        </DropdownMenuRadioGroup>
      </DropdownMenuContent>
    </DropdownMenu>
  );
}

export function AppsPageToolbar({
  apps,
  shown,
  filter,
  onFilter,
  grouping,
  preferences,
  onPreferences,
  onClear,
}: {
  /** Every app, before filtering. */
  apps: AppsPageApp[];
  /** How many the filters leave. */
  shown: number;
  filter: AppsFilter;
  onFilter: (change: Partial<AppsFilter>) => void;
  /** The grouping in effect, chosen or by default. */
  grouping: AppsGrouping;
  preferences: AppsPreferences;
  onPreferences: (change: Partial<AppsPreferences>) => void;
  onClear: () => void;
}) {
  const { t: i18nT } = useI18n();
  const organizations = organizationChoices(apps);
  const projects = projectChoices(apps, filter.organization);
  const published = apps.filter((app) => app.published === true).length;
  const unpublished = apps.filter((app) => app.published === false).length;
  const manyProjects = projectChoices(apps, null).length > 1;
  const groupings: Option[] = [
    { value: "none", label: i18nT("No grouping") },
    ...(organizations.length > 1
      ? [{ value: "organization", label: i18nT("Group by organization") }]
      : []),
    ...(manyProjects ? [{ value: "project", label: i18nT("Group by project") }] : []),
  ];
  return (
    <div
      role="toolbar"
      aria-label={i18nT("Filter and arrange apps")}
      className="flex shrink-0 flex-wrap items-center gap-x-1 gap-y-1 px-3 py-2 sm:px-5"
    >
      {organizations.length > 1 ? (
        <Choice
          label={i18nT("Organization")}
          value={filter.organization ?? EVERY}
          active={filter.organization !== null}
          options={[
            { value: EVERY, label: i18nT("All organizations") },
            ...organizations.map(({ value, name, count }) => ({ value, label: name, count })),
          ]}
          onChange={(value) => onFilter({ organization: value || null, project: null })}
        />
      ) : null}
      {manyProjects ? (
        <Choice
          label={i18nT("Project")}
          value={filter.project ?? EVERY}
          active={filter.project !== null}
          options={[
            { value: EVERY, label: i18nT("All projects") },
            ...projects.map(({ value, name, count }) => ({ value, label: name, count })),
          ]}
          onChange={(value) => onFilter({ project: value || null })}
        />
      ) : null}
      {published > 0 && unpublished > 0 ? (
        <Choice
          label={i18nT("Status")}
          value={filter.status ?? EVERY}
          active={filter.status !== null}
          options={[
            { value: EVERY, label: i18nT("Any status") },
            { value: "published", label: i18nT("Published"), count: published },
            { value: "unpublished", label: i18nT("Not published"), count: unpublished },
          ]}
          onChange={(value) => onFilter({ status: (value || null) as AppsStatus | null })}
        />
      ) : null}
      {isFiltering(filter) ? (
        <Button size="sm" variant="ghost" onClick={onClear}>
          {i18nT("Clear")}
        </Button>
      ) : null}
      <div className="flex min-w-0 items-center gap-x-1 max-sm:w-full sm:ml-auto">
        <span className="px-2 text-label tabular-nums text-muted-foreground max-sm:sr-only" role="status">
          {i18nT("{count, plural, one {# app} other {# apps}}", { count: shown })}
        </span>
        {groupings.length > 1 ? (
          <Choice
            label={i18nT("Grouping")}
            value={grouping}
            options={groupings}
            onChange={(value) => onPreferences({ grouping: value as AppsGrouping })}
          />
        ) : null}
        {apps.some((app) => app.updatedAt !== null) ? (
          <Choice
            label={i18nT("Order")}
            value={preferences.order}
            options={[
              { value: "name", label: i18nT("Sort by name") },
              { value: "updated", label: i18nT("Recently updated") },
            ]}
            onChange={(value) => onPreferences({ order: value as AppsOrder })}
          />
        ) : null}
        <SegmentedControl<AppsLayout>
          label={i18nT("Layout")}
          value={preferences.layout}
          options={[
            { value: "grid", label: i18nT("Grid"), icon: IconLayoutGrid },
            { value: "list", label: i18nT("List"), icon: IconLayoutList },
          ]}
          onChange={(layout) => onPreferences({ layout })}
          className="h-8 max-sm:ml-auto"
        />
      </div>
    </div>
  );
}
