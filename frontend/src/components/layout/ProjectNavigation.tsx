import { useLocation } from "react-router-dom";
import { IconRefresh } from "@tabler/icons-react";
import { useProjectEntitlements } from "@/hooks/useProjectEntitlements";
import { useProjectSetup } from "@/modules/setup/useProjectSetup";
import { useOpenProjectStudio } from "@/modules/ontology-studio/useOpenProjectStudio";
import { NavItem } from "@/components/ui/nav-item";
import { Pill } from "@/components/ui/pill";
import { Button } from "@/components/ui/button";
import { useI18n } from "@/lib/i18n";
import { PROJECT_NAVIGATION } from "./projectNavigationDestinations";
import { ShellTooltip } from "./ShellSplitLayout";


export function ProjectNavigation({
  projectId,
  collapsed,
}: {
  projectId: string;
  collapsed: boolean;
}) {
  const { t } = useI18n();
  const { search, pathname } = useLocation();
  const entitlements = useProjectEntitlements(projectId);
  const { setup } = useProjectSetup(entitlements.has("agent.use") ? projectId : null, true);
  const openStudio = useOpenProjectStudio(projectId);
  const current = new URLSearchParams(search);
  const accessWaiting = (setup?.unapproved_access_changes ?? 0) > 0;
  const setupNeedsAttention =
    setup !== null &&
    (!setup.complete || setup.pending_input_requests > 0 || accessWaiting);
  // Access nobody approved is the riskiest thing waiting, so it names the badge.
  const setupAction = accessWaiting
    ? t("Review access")
    : setup?.complete
      ? t("Review questions")
      : t("Finish setup");
  if (entitlements.error) {
    const retry = (
      <Button
        size={collapsed ? "icon" : "sm"}
        variant="ghost"
        aria-label={t("Retry project access")}
        onClick={entitlements.retry}
      >
        {collapsed ? <IconRefresh className="h-4 w-4" /> : t("Retry")}
      </Button>
    );
    return (
      <nav aria-label={t("Project navigation")} className="px-2 py-2">
        <p role="alert" className={collapsed ? "sr-only" : "max-h-24 overflow-y-auto break-words text-caption text-destructive"}>
          {entitlements.error.message}
        </p>
        {collapsed ? (
          <ShellTooltip label={entitlements.error.message}>{retry}</ShellTooltip>
        ) : retry}
      </nav>
    );
  }
  if (entitlements.loading) {
    return (
      <p role="status" className={collapsed ? "sr-only" : "px-2 py-2 text-caption text-muted-foreground"}>
        {t("Checking project access…")}
      </p>
    );
  }
  return (
    <nav
      aria-label={t("Project navigation")}
      data-tour="project-nav"
      className="@container/project-nav flex shrink-0 flex-col gap-0.5 px-2 py-2"
    >
      {PROJECT_NAVIGATION
        .filter((item) => !item.capability || entitlements.has(item.capability))
        .map((item) => {
          const attention = item.path === "setup" && setupNeedsAttention;
          const params = new URLSearchParams({
            page: `/projects/${projectId}/${item.path}`,
          });
          const conversation =
            pathname === `/projects/${projectId}/research`
              ? current.get("conversation")
              : null;
          if (conversation) params.set("conversation", conversation);
          else if (current.get("new") === "1") params.set("new", "1");
          if (current.get("agent") === "closed") params.set("agent", "closed");
          const label = t(item.label);
          const body = (
            <NavItem
              label={label}
              icon={item.Icon}
              collapsed={collapsed}
              density="compact"
              active={false}
              data-tour={`nav-${item.path}`}
              trailing={
                attention ? (
                  <Pill tone="warn">
                    <span className="hidden @[190px]/project-nav:inline">
                      {setupAction}
                    </span>
                    <span aria-hidden className="@[190px]/project-nav:hidden">
                      !
                    </span>
                  </Pill>
                ) : undefined
              }
              ariaLabel={
                attention ? `${label} · ${setupAction}` : label
              }
              {...("opensStudio" in item && item.opensStudio
                ? { onClick: () => void openStudio() }
                : { to: entitlements.has("agent.use")
                  ? `/projects/${projectId}/research?${params}`
                  : `/projects/${projectId}/${item.path}` })}
            />
          );
          return collapsed ? (
            <ShellTooltip
              key={item.path}
              label={label}
              side="right"
            >
              {body}
            </ShellTooltip>
          ) : (
            <div key={item.path}>{body}</div>
          );
        })}
    </nav>
  );
}
