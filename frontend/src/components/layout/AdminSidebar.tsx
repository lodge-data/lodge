import {
  IconArrowLeft,
  IconLayoutSidebarLeftCollapse,
  IconLayoutSidebarLeftExpand,
} from "@tabler/icons-react";
import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { useLocation } from "react-router-dom";
import { Brand } from "@/components/Brand";
import { GroupLabel } from "@/components/ui/group-label";
import { IconAction } from "@/components/ui/icon-action";
import { NavItem } from "@/components/ui/nav-item";
import { WaitingCount } from "@/modules/viewAs/TabWithCount";
import { ACCESS_CONTROL_PATH } from "@/modules/viewAs/unapprovedChanges";
import { useUnapprovedCounts } from "@/modules/viewAs/useUnapprovedCounts";
import { SearchField } from "@/components/ui/search-field";
import { Separator } from "@/components/ui/separator";
import {
  Tooltip,
  TooltipContent,
  TooltipTrigger,
} from "@/components/ui/tooltip";
import { cn } from "@/lib/utils";
import { useAdminAccess } from "@/hooks/useAdminAccess";
import {
  ADMIN_DASHBOARD_ENTRY,
  adminNavGroupsFor,
  type AdminNavEntry,
  type AdminNavGroup,
} from "@/modules/admin/adminNav";
import { sourceText, useI18n } from "@/lib/i18n";

interface AdminSidebarProps {
  collapsed: boolean;
  onToggle: () => void;
}

const COLLAPSED_WIDTH_THRESHOLD = 100;

const COLLAPSED_GROUPS_STORAGE_KEY = "admin.sidebar.collapsedGroups";

function readCollapsedGroups(): Set<string> {
  if (typeof window === "undefined") return new Set();
  try {
    const raw = window.localStorage.getItem(COLLAPSED_GROUPS_STORAGE_KEY);
    if (!raw) return new Set();
    const parsed = JSON.parse(raw);
    if (!Array.isArray(parsed)) return new Set();
    return new Set(parsed.filter((v): v is string => typeof v === "string"));
  } catch {
    return new Set();
  }
}

function writeCollapsedGroups(groups: Set<string>) {
  if (typeof window === "undefined") return;
  try {
    window.localStorage.setItem(
      COLLAPSED_GROUPS_STORAGE_KEY,
      JSON.stringify([...groups]),
    );
  } catch {
    // localStorage write failures (private mode, quota) should not break nav.
  }
}

export function AdminSidebar({
  collapsed: collapsedProp,
  onToggle,
}: AdminSidebarProps) {
  const { t: i18nT, rich: i18nRich } = useI18n();
  const entryMatches = useCallback(
    (entry: AdminNavEntry, query: string): boolean => {
      if (!query) return true;
      const q = query.toLocaleLowerCase();
      return (
        i18nT(entry.label).toLocaleLowerCase().includes(q) ||
        i18nT(entry.description).toLocaleLowerCase().includes(q)
      );
    },
    [i18nT],
  );
  const asideRef = useRef<HTMLElement | null>(null);
  const [measuredCollapsed, setMeasuredCollapsed] = useState<boolean | null>(
    null,
  );
  useEffect(() => {
    const el = asideRef.current;
    if (!el || typeof ResizeObserver === "undefined") return;
    const update = () => {
      setMeasuredCollapsed(el.offsetWidth < COLLAPSED_WIDTH_THRESHOLD);
    };
    update();
    const ro = new ResizeObserver(update);
    ro.observe(el);
    return () => ro.disconnect();
  }, []);
  const collapsed = measuredCollapsed ?? collapsedProp;

  const [query, setQuery] = useState("");
  const [collapsedGroups, setCollapsedGroups] = useState<Set<string>>(() =>
    readCollapsedGroups(),
  );

  useEffect(() => {
    writeCollapsedGroups(collapsedGroups);
  }, [collapsedGroups]);

  const toggleGroup = (title: string) => {
    setCollapsedGroups((prev) => {
      const next = new Set(prev);
      if (next.has(title)) next.delete(title);
      else next.add(title);
      return next;
    });
  };

  // Filter groups by query. With a query active, suppress the persisted
  // collapse state so matches are always visible; the saved state is
  // restored when the query clears.
  const { access } = useAdminAccess();
  // A system administrator has no tenant of their own to count for.
  const unapproved = useUnapprovedCounts(null, !access.systemAdmin);
  const roleGroups = useMemo<AdminNavGroup[]>(
    () => adminNavGroupsFor(access),
    [access],
  );
  const filteredGroups = useMemo<AdminNavGroup[]>(() => {
    if (!query) return roleGroups;
    return roleGroups
      .map((g) => ({
        ...g,
        entries: g.entries.filter((e) => entryMatches(e, query)),
      }))
      .filter((g) => g.entries.length > 0);
  }, [entryMatches, query, roleGroups]);

  const dashboardMatches = entryMatches(ADMIN_DASHBOARD_ENTRY, query);
  const showSearchEmpty =
    query !== "" && filteredGroups.length === 0 && !dashboardMatches;

  return (
    <aside
      ref={asideRef}
      className="flex h-full w-full flex-col bg-sidebar text-sidebar-foreground"
    >
      <div
        className={cn(
          "flex h-12 items-center border-b border-border px-3",
          collapsed ? "justify-center" : "justify-between",
        )}
      >
        {!collapsed && (
          <div className="flex items-center gap-2">
            <Brand variant="icon" className="h-4 w-auto opacity-90" />
            <span className="text-sm font-semibold tracking-tight text-foreground">
              {i18nT("Admin")}
            </span>
          </div>
        )}
        <IconAction
          size="compact"
          onClick={onToggle}
          label={
            collapsed ? i18nT("Expand sidebar") : i18nT("Collapse sidebar")
          }
        >
          {collapsed ? (
            <IconLayoutSidebarLeftExpand className="h-4 w-4" />
          ) : (
            <IconLayoutSidebarLeftCollapse className="h-4 w-4" />
          )}
        </IconAction>
      </div>

      {!collapsed && (
        <div className="px-3 pb-2 pt-2">
          <SearchField
            density="compact"
            label={i18nT("Search admin pages")}
            placeholder={i18nT("Search admin…")}
            value={query}
            onValueChange={setQuery}
          />
        </div>
      )}

      <nav className="scrollbar-none flex flex-1 flex-col gap-0.5 overflow-y-auto px-2 py-2">
        {(query === "" || dashboardMatches) && (
          <AdminNavItem entry={ADMIN_DASHBOARD_ENTRY} collapsed={collapsed} />
        )}
        {filteredGroups.map((group, idx) => {
          const groupKey = sourceText(group.title);
          const isCollapsed = !query && collapsedGroups.has(groupKey);
          return (
            <div
              key={i18nT(group.title)}
              className={cn(
                "flex flex-col gap-0.5",
                idx === 0 ? "mt-2" : "mt-3",
              )}
            >
              {!collapsed &&
                (query ? (
                  <GroupLabel>{i18nT(group.title)}</GroupLabel>
                ) : (
                  <GroupLabel
                    expanded={!isCollapsed}
                    onToggle={() => toggleGroup(groupKey)}
                  >
                    {i18nT(group.title)}
                  </GroupLabel>
                ))}
              {!isCollapsed &&
                group.entries.map((entry) => (
                  <AdminNavItem
                    key={entry.path}
                    entry={entry}
                    collapsed={collapsed}
                    waiting={
                      entry.path === ACCESS_CONTROL_PATH ? unapproved.total : 0
                    }
                  />
                ))}
            </div>
          );
        })}
        {showSearchEmpty && !collapsed && (
          <p className="px-3 py-4 text-label text-muted-foreground">
            {i18nRich('No admin pages match " {value0} ".', { value0: query })}
          </p>
        )}
      </nav>

      <div className="mt-auto">
        <Separator />
        <div className="p-2">
          <NavItem
            to="/research"
            active={false}
            density="compact"
            icon={IconArrowLeft}
            label={i18nT("Back to workspace")}
            collapsed={collapsed}
          />
        </div>
      </div>
    </aside>
  );
}

function AdminNavItem({
  entry,
  collapsed,
  waiting = 0,
}: {
  entry: AdminNavEntry;
  collapsed: boolean;
  /** Things waiting on the person on this page, shown as a count. */
  waiting?: number;
}) {
  const { t: i18nT } = useI18n();
  const location = useLocation();
  const active =
    entry.path === "/admin"
      ? location.pathname === "/admin"
      : location.pathname.startsWith(entry.path);

  const link = (
    <NavItem
      to={entry.path}
      active={active}
      icon={entry.icon}
      label={i18nT(entry.label)}
      collapsed={collapsed}
      trailing={waiting > 0 ? <WaitingCount count={waiting} /> : undefined}
    />
  );

  if (collapsed) {
    return (
      <Tooltip delayDuration={0}>
        <TooltipTrigger asChild>{link}</TooltipTrigger>
        <TooltipContent side="right" sideOffset={8}>
          {i18nT(entry.label)}
        </TooltipContent>
      </Tooltip>
    );
  }
  return link;
}
