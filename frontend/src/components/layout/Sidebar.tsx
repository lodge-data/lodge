import { SidebarChatListSkeleton } from "@/components/layout/SidebarChatListSkeleton";
import { lazy, Suspense, useEffect, useRef, useState } from "react";
import { useLocation, useNavigate } from "react-router-dom";
import { Brand } from "@/components/Brand";
import { BrandedLogo } from "@/components/BrandedLogo";
import { cn } from "@/lib/utils";
import { useActiveProject } from "@/hooks/useActiveProject";
import { useProjectEntitlements } from "@/hooks/useProjectEntitlements";
import {
  ShellPanelLeftCollapseIcon,
  ShellPanelLeftExpandIcon,
  ShellHomeIcon,
  ShellPlusIcon,
} from "./ShellIcons";
import { IconAction } from "@/components/ui/icon-action";
import { NavItem } from "@/components/ui/nav-item";
import { ShellTooltip } from "./ShellSplitLayout";
import { defineSourceText, useI18n } from "@/lib/i18n";
import { ProjectNavigation } from "./ProjectNavigation";
import { SidebarPlanControl } from "./SidebarPlanControl";

const LazySidebarConversationPanel = lazy(() =>
  import("./SidebarConversationPanel").then((module) => ({
    default: module.SidebarConversationPanelWithProvider,
  })),
);

interface SidebarProps {
  collapsed: boolean;
  onToggle: () => void;
}

const COLLAPSED_WIDTH_THRESHOLD = 100;

export function Sidebar({ collapsed: collapsedProp, onToggle }: SidebarProps) {
  const { t: i18nT } = useI18n();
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

  const navigate = useNavigate();
  const location = useLocation();
  const { activeProjectId } = useActiveProject();
  const entitlements = useProjectEntitlements(activeProjectId);
  const canUseAgent = !activeProjectId || entitlements.has("agent.use");
  const onResearchPath =
    location.pathname === "/research" ||
    location.pathname.endsWith("/research");
  const researchPath = activeProjectId
    ? `/projects/${activeProjectId}/research`
    : "/research";
  const homePath = activeProjectId
    ? `/projects/${activeProjectId}/home`
    : "/research";

  const [conversationListRequested, setConversationListRequested] =
    useState(false);
  // The chat list is code-split and data-backed, so it must not block
  // the shell's first paint -- but it must not hide behind a hover
  // either. One idle tick after mount requests it unconditionally;
  // hover/focus below remain as the fast path for an eager pointer.
  useEffect(() => {
    if (conversationListRequested) return;
    const idle =
      typeof requestIdleCallback === "function"
        ? requestIdleCallback(() => setConversationListRequested(true))
        : window.setTimeout(() => setConversationListRequested(true), 250);
    return () => {
      if (
        typeof cancelIdleCallback === "function" &&
        typeof idle === "number"
      ) {
        cancelIdleCallback(idle);
      } else if (typeof idle === "number") {
        window.clearTimeout(idle);
      }
    };
  }, [conversationListRequested]);
  const shouldLoadConversations =
    canUseAgent && !collapsed && (conversationListRequested || onResearchPath);

  const handleRequestConversationList = () => {
    if (collapsed) return;
    setConversationListRequested(true);
  };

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
            <Brand variant="icon" className="h-5 w-auto opacity-90" />
            <span className="text-sm font-semibold tracking-tight text-foreground">
              {i18nT("Lodge")}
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
            <ShellPanelLeftExpandIcon className="h-4 w-4" />
          ) : (
            <ShellPanelLeftCollapseIcon className="h-4 w-4" />
          )}
        </IconAction>
      </div>

      <div className="flex flex-col gap-0.5 px-2 pt-2">
        {!activeProjectId && (
          <SidebarNavLink
            to={homePath}
            icon={ShellHomeIcon}
            label={defineSourceText("Home")}
            collapsed={collapsed}
          />
        )}
        {canUseAgent && (
          <SidebarAction
            icon={ShellPlusIcon}
            label={defineSourceText("New chat")}
            collapsed={collapsed}
            onClick={() => navigate(`${researchPath}?new=1`)}
            emphasis
          />
        )}
      </div>

      {activeProjectId && (
        <ProjectNavigation projectId={activeProjectId} collapsed={collapsed} />
      )}

      {canUseAgent && !collapsed && (
        <div
          className="flex min-h-0 flex-1 flex-col"
          onFocus={handleRequestConversationList}
          onMouseEnter={handleRequestConversationList}
        >
          {shouldLoadConversations ? (
            <Suspense fallback={<SidebarChatListSkeleton />}>
              <LazySidebarConversationPanel initialLoad="eager" />
            </Suspense>
          ) : (
            <nav className="scrollbar-none mt-1 flex-1 overflow-y-auto px-1.5 pb-2">
              <ChatListPlaceholder />
            </nav>
          )}
        </div>
      )}
      {(collapsed || !canUseAgent) && <div className="flex-1" />}
      <SidebarPlanControl collapsed={collapsed} />
    </aside>
  );
}

function ChatListPlaceholder({
  label = defineSourceText("Chats"),
}: {
  label?: string;
}) {
  return (
    <div className="px-2 py-4 text-center">
      <BrandedLogo
        className="mx-auto mb-1.5 h-4 max-w-12 object-contain opacity-60"
        fallbackClassName="mx-auto mb-1.5 h-4 w-4 opacity-50"
      />
      <p className="text-caption text-muted-foreground">{label}</p>
    </div>
  );
}

function SidebarAction({
  icon,
  label,
  collapsed,
  onClick,
  emphasis,
}: {
  icon: React.ComponentType<{ className?: string }>;
  label: string;
  collapsed: boolean;
  onClick: () => void;
  emphasis?: boolean;
}) {
  const body = (
    <NavItem
      icon={icon}
      label={label}
      collapsed={collapsed}
      onClick={onClick}
      className={emphasis ? "bg-foreground/[0.06] text-foreground" : undefined}
    />
  );
  if (collapsed) {
    return (
      <ShellTooltip
        label={label}
        side="right"
      >
        {body}
      </ShellTooltip>
    );
  }
  return body;
}

function SidebarNavLink({
  to,
  icon,
  label,
  collapsed,
}: {
  to: string;
  icon: React.ComponentType<{ className?: string }>;
  label: string;
  collapsed: boolean;
}) {
  const link = (
    <NavItem to={to} icon={icon} label={label} collapsed={collapsed} />
  );
  if (collapsed) {
    return (
      <ShellTooltip
        label={label}
        side="right"
      >
        {link}
      </ShellTooltip>
    );
  }
  return link;
}
