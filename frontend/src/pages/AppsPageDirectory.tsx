/** The Apps page for a signed-in person: their apps, and finding one among them. */

import { useCallback, useEffect, useMemo, useRef, useState, type KeyboardEvent } from "react";
import { SearchField } from "@/components/ui/search-field";
import { useI18n } from "@/lib/i18n";
import {
  prepareGuestApp,
  starApp,
  type AppsPageApp,
  type AppsPageSection,
  type Keep,
} from "@/modules/apps-page/appsPageData";
import {
  filterApps,
  groupApps,
  NO_FILTER,
  organizationChoices,
  readFilter,
  readPreferences,
  savePreferences,
  sortApps,
  writeFilter,
  type AppsFilter,
  type AppsPreferences,
} from "@/modules/apps-page/appsPageView";
import { AppsPageApps } from "./AppsPageApps";
import { AppsPageHeader } from "./AppsPageHeader";
import { AppsPageToolbar } from "./AppsPageToolbar";

const TYPING = "input, textarea, select, [contenteditable], [role=menu]";

export function AppsPageDirectory({
  sections,
  platform,
  brandLogo,
  env,
  onSignOut,
}: {
  sections: AppsPageSection[];
  platform: boolean;
  brandLogo: string | null;
  env: Keep;
  onSignOut: () => void;
}) {
  const { t: i18nT } = useI18n();
  const [filter, setFilter] = useState<AppsFilter>(() => readFilter(window.location.search));
  const [preferences, setPreferences] = useState<AppsPreferences>(() =>
    readPreferences(() => env.keep),
  );
  // Stars changed on this page, by app key, over what the directory answered.
  const [stars, setStars] = useState<Record<string, boolean>>({});
  const [starFailed, setStarFailed] = useState(false);
  const [opening, setOpening] = useState<string | null>(null);
  const [openFailed, setOpenFailed] = useState<string | null>(null);
  const search = useRef<HTMLInputElement>(null);

  const apps = useMemo(
    () =>
      sections
        .flatMap((section) => section.apps)
        .map((app) => (app.key in stars ? { ...app, starred: stars[app.key] } : app)),
    [sections, stars],
  );
  const manyOrganizations = useMemo(() => organizationChoices(apps).length > 1, [apps]);
  const grouping =
    preferences.grouping === "organization" && !manyOrganizations
      ? "none"
      : (preferences.grouping ?? (manyOrganizations ? "organization" : "none"));
  const groups = useMemo(
    () =>
      groupApps(sortApps(filterApps(apps, filter), preferences.order, filter.query), grouping),
    [apps, filter, grouping, preferences.order],
  );
  const shown = groups.reduce((total, group) => total + group.apps.length, 0);

  useEffect(() => {
    const { pathname, search: current, hash } = window.location;
    const written = writeFilter(current, filter);
    if (written !== current) {
      window.history.replaceState(window.history.state, "", `${pathname}${written}${hash}`);
    }
  }, [filter]);

  useEffect(() => {
    // Coming back with the browser's Back button can show this page as it was left.
    const settle = () => setOpening(null);
    const focusSearch = (event: globalThis.KeyboardEvent) => {
      if (event.key !== "/" || event.metaKey || event.ctrlKey || event.altKey) return;
      if (event.target instanceof Element && event.target.closest(TYPING)) return;
      if (!search.current) return;
      event.preventDefault();
      search.current.focus();
    };
    window.addEventListener("pageshow", settle);
    window.addEventListener("keydown", focusSearch);
    return () => {
      window.removeEventListener("pageshow", settle);
      window.removeEventListener("keydown", focusSearch);
    };
  }, []);

  const changeFilter = (change: Partial<AppsFilter>) =>
    setFilter((known) => ({ ...known, ...change }));
  const clear = () => setFilter(NO_FILTER);
  const changePreferences = (change: Partial<AppsPreferences>) => {
    const next = { ...preferences, ...change };
    setPreferences(next);
    savePreferences(() => env.keep, next);
  };

  const open = useCallback(
    async (app: AppsPageApp) => {
      setOpenFailed(null);
      setOpening(app.key);
      if (app.guest && !(await prepareGuestApp(app.guest, env))) {
        setOpening(null);
        setOpenFailed(app.key);
        return;
      }
      window.location.assign(app.href);
    },
    [env],
  );

  const star = async (app: AppsPageApp) => {
    if (app.id === null || app.projectId === null || app.starred === null) return;
    const starred = !app.starred;
    setStarFailed(false);
    setStars((known) => ({ ...known, [app.key]: starred }));
    try {
      await starApp(app.projectId, app.id, starred);
    } catch {
      setStars((known) => ({ ...known, [app.key]: !starred }));
      setStarFailed(true);
    }
  };

  const onSearchKey = (event: KeyboardEvent) => {
    if (event.nativeEvent.isComposing) return;
    if (event.key === "Escape") changeFilter({ query: "" });
    if (event.key === "Enter" && filter.query.trim() && groups.length > 0) {
      void open(groups[0].apps[0]);
    }
  };

  return (
    <div className="flex h-dvh w-full flex-col bg-background text-foreground">
      <AppsPageHeader
        brandLogo={brandLogo}
        organization={sections[0]?.organization ?? null}
        person={sections[0]?.person ?? null}
        platform={platform}
        onSignOut={onSignOut}
      >
        {apps.length > 1 ? (
          <SearchField
            ref={search}
            label={i18nT("Search apps")}
            placeholder={i18nT("Search apps")}
            value={filter.query}
            onValueChange={(query) => changeFilter({ query })}
            onKeyDown={onSearchKey}
            density="compact"
            className="[&_input]:h-9 [&_input]:text-body"
          />
        ) : null}
      </AppsPageHeader>
      <main className="min-h-0 flex-1 overflow-y-auto">
        <div className="mx-auto w-full max-w-[88rem]">
          {apps.length > 1 ? (
            <AppsPageToolbar
              apps={apps}
              shown={shown}
              filter={filter}
              onFilter={changeFilter}
              grouping={grouping}
              preferences={preferences}
              onPreferences={changePreferences}
              onClear={clear}
            />
          ) : null}
          <div className="px-4 pb-10 pt-3 sm:px-6">
            {starFailed ? (
              <p className="mb-3 text-label text-destructive" role="alert">
                {i18nT("The star could not be saved. Try again.")}
              </p>
            ) : null}
            {apps.length === 0 ? (
              <p className="rounded-lg border border-dashed border-border px-4 py-8 text-center text-sm text-muted-foreground">
                {sections.every((section) => section.kind === "guest")
                  ? i18nT("No apps have been shared with you yet.")
                  : i18nT("No apps yet. Apps you can open will appear here.")}
              </p>
            ) : (
              <AppsPageApps
                groups={groups}
                grouping={grouping}
                layout={preferences.layout}
                showOrganizations={manyOrganizations && filter.organization === null}
                opening={opening}
                openFailed={openFailed}
                onOpen={(app) => void open(app)}
                onStar={(app) => void star(app)}
                onClear={clear}
              />
            )}
          </div>
        </div>
      </main>
    </div>
  );
}
