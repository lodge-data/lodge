/** The signed-in person's apps, in the groups and layout they chose. */

import { useState } from "react";
import { IconSearchOff } from "@tabler/icons-react";
import { Button } from "@/components/ui/button";
import { EmptyState } from "@/components/ui/empty-state";
import { GroupLabel } from "@/components/ui/group-label";
import { useI18n } from "@/lib/i18n";
import type { AppsPageApp } from "@/modules/apps-page/appsPageData";
import {
  type AppsGroup,
  type AppsGrouping,
  type AppsLayout,
} from "@/modules/apps-page/appsPageView";
import { AppRow, AppTile } from "./AppsPageTile";

export function AppsPageApps({
  groups,
  grouping,
  layout,
  showOrganizations,
  opening,
  openFailed,
  onOpen,
  onStar,
  onClear,
}: {
  groups: AppsGroup[];
  grouping: AppsGrouping;
  layout: AppsLayout;
  /** The apps shown can be of several organizations, so each says which. */
  showOrganizations: boolean;
  /** Keys of the app being opened and of the one that could not be. */
  opening: string | null;
  openFailed: string | null;
  onOpen: (app: AppsPageApp) => void;
  onStar: (app: AppsPageApp) => void;
  onClear: () => void;
}) {
  const { t: i18nT } = useI18n();
  const [closed, setClosed] = useState<ReadonlySet<string>>(new Set());

  if (groups.length === 0) {
    return (
      <EmptyState
        icon={IconSearchOff}
        title={i18nT("No apps match")}
        action={
          <Button size="sm" variant="outline" onClick={onClear}>
            {i18nT("Clear search and filters")}
          </Button>
        }
      />
    );
  }

  const toggle = (key: string) =>
    setClosed((known) => {
      const next = new Set(known);
      if (!next.delete(key)) next.add(key);
      return next;
    });

  const labelOf = (group: AppsGroup): string => {
    if (group.kind === "starred") return i18nT("Starred");
    if (group.kind === "rest") return i18nT("Other apps");
    return group.name ?? i18nT("Other apps");
  };

  // One unnamed group is just the list: it needs no heading.
  const headed = groups.length > 1 || groups[0].kind !== "rest";
  const Item = layout === "grid" ? AppTile : AppRow;
  return (
    <div className="flex flex-col gap-6">
      {groups.map((group) => {
        const expanded = !closed.has(group.key);
        return (
          <section key={group.key} aria-label={headed ? labelOf(group) : i18nT("Your apps")}>
            {headed ? (
              <h2 className="mb-2">
                <GroupLabel
                  expanded={expanded}
                  onToggle={() => toggle(group.key)}
                  className="w-auto max-w-full px-1 text-meta"
                >
                  {labelOf(group)}
                  <span className="ml-1.5 font-normal tabular-nums">{group.apps.length}</span>
                </GroupLabel>
              </h2>
            ) : null}
            {expanded ? (
              <ul
                className={
                  layout === "grid"
                    ? "grid grid-cols-[repeat(auto-fill,minmax(min(100%,15rem),1fr))] gap-x-5 gap-y-6"
                    : "divide-y divide-border border-y border-border"
                }
              >
                {group.apps.map((app) => (
                  <Item
                    key={app.key}
                    app={app}
                    showOrganization={
                      showOrganizations &&
                      !(grouping === "organization" && group.kind !== "starred")
                    }
                    showPlace={!(grouping === "project" && group.kind !== "starred")}
                    opening={opening === app.key}
                    failed={openFailed === app.key}
                    onOpen={() => onOpen(app)}
                    onStar={() => onStar(app)}
                  />
                ))}
              </ul>
            ) : null}
          </section>
        );
      })}
    </div>
  );
}
