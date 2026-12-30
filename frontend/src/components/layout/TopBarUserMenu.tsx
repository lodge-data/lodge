import {
  IconBell,
  IconHelp,
  IconLogout,
  IconMailForward,
  IconPalette,
  IconPlugConnected,
  IconRoute,
  IconShieldCheck,
  IconUser,
  IconUserCircle,
} from "@tabler/icons-react";
import { useState } from "react";
import { useLocation, useNavigate } from "react-router-dom";
import { Button } from "@/components/ui/button";
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuSeparator,
  DropdownMenuTrigger,
} from "@/components/ui/dropdown-menu";
import { LODGE_CONTACT_EMAIL } from "@/lib/lodgeContact";
import { coreMessages, useI18n } from "@/lib/i18n";
import { selectOrganization } from "@/providers/organization";
import { useAuth } from "@/providers/AuthProvider";
import { useBranding } from "@/hooks/useBranding";
import { useAdminAccess } from "@/hooks/useAdminAccess";
import { adminAreaVisible } from "@/modules/admin/adminNav";
import { startTour } from "@/modules/onboarding/tourStore";
import { useActiveProject } from "@/hooks/useActiveProject";

/** Rendered only while the menu is open, so the project lookup stays off the
 * always-mounted top bar. The tour lives in the project shell. */
function GettingStartedItems() {
  const { t: i18nT } = useI18n();
  const navigate = useNavigate();
  const { pathname, search } = useLocation();
  const { activeProjectId } = useActiveProject();
  if (!activeProjectId) return null;
  return (
    <>
      <DropdownMenuItem
        onClick={() =>
          navigate(`/projects/${activeProjectId}/welcome`, {
            state: { from: pathname + search },
          })
        }
        className="gap-2 text-sm"
      >
        <IconPlugConnected className="h-3.5 w-3.5" />
        {i18nT("Connect your AI")}
      </DropdownMenuItem>
      <DropdownMenuItem onClick={startTour} className="gap-2 text-sm">
        <IconRoute className="h-3.5 w-3.5" />
        {i18nT("Take the tour")}
      </DropdownMenuItem>
    </>
  );
}

interface TopBarUserMenuProps {
  admin: boolean;
  initialOpen?: boolean;
  onPreferences: () => void;
}

export function TopBarUserMenu({
  admin,
  initialOpen = false,
  onPreferences,
}: TopBarUserMenuProps) {
  const { t: i18nT } = useI18n();
  const navigate = useNavigate();
  const { user, logout } = useAuth();
  const branding = useBranding();
  const supportEmail = branding?.support_email?.trim() || LODGE_CONTACT_EMAIL;
  const { t } = useI18n();
  const [open, setOpen] = useState(initialOpen);
  // The admin area admits anyone who administers some page in it, which a
  // tenant grant can confer without users.is_admin.
  const { access } = useAdminAccess({ enabled: open && !admin });
  const showAdminLink = admin || adminAreaVisible(access);

  if (!user) return null;
  const organizations = Object.entries(user.organizations ?? {});

  return (
    <DropdownMenu open={open} onOpenChange={setOpen}>
      <DropdownMenuTrigger asChild>
        <Button
          variant="ghost"
          size="icon-sm"
          className="text-muted-foreground"
          aria-label={i18nT("User menu")}
          title={user.display_name || user.email}
        >
          <IconUser className="h-4 w-4" />
        </Button>
      </DropdownMenuTrigger>
      <DropdownMenuContent align="end" className="w-48">
        <div className="px-2 py-1.5 text-xs text-muted-foreground">
          {user.email}
        </div>
        {organizations.length > 1 && (
          <>
            <DropdownMenuSeparator />
            <div className="max-h-48 overflow-y-auto" role="group" aria-label={i18nT("Organization")}>
              {organizations.map(([id, name]) => (
                <DropdownMenuItem key={id} disabled={id === user.tenant_id}
                  onSelect={() => selectOrganization(user, id)}
                  className="text-sm">
                  <span className="truncate">{name}</span>
                  {id === user.tenant_id && <span className="ml-auto text-xs">{i18nT("Current")}</span>}
                </DropdownMenuItem>
              ))}
            </div>
          </>
        )}
        <DropdownMenuSeparator />
        <DropdownMenuItem
          onClick={() => navigate("/settings/account")}
          className="gap-2 text-sm"
        >
          <IconUserCircle className="h-3.5 w-3.5" />
          {i18nT("Account")}
        </DropdownMenuItem>
        <DropdownMenuItem onClick={onPreferences} className="gap-2 text-sm">
          <IconPalette className="h-3.5 w-3.5" />
          {i18nT("Appearance")}
        </DropdownMenuItem>
        <DropdownMenuItem
          onClick={() => navigate("/settings/notifications")}
          className="gap-2 text-sm"
        >
          <IconBell className="h-3.5 w-3.5" />
          {t(coreMessages.navNotificationSettings)}
        </DropdownMenuItem>
        <DropdownMenuItem
          onClick={() => navigate("/settings/email-sender")}
          className="gap-2 text-sm"
        >
          <IconMailForward className="h-3.5 w-3.5" />
          {t(coreMessages.navEmailSenderSettings)}
        </DropdownMenuItem>
        {showAdminLink && (
          <>
            <DropdownMenuSeparator />
            <DropdownMenuItem
              onClick={() => navigate(admin ? "/research" : "/admin")}
              className="gap-2 text-sm"
            >
              <IconShieldCheck className="h-3.5 w-3.5" />
              {admin
                ? t(coreMessages.navBackToWorkspace)
                : t(coreMessages.navAdminPanel)}
            </DropdownMenuItem>
          </>
        )}
        <DropdownMenuSeparator />
        {admin ? null : <GettingStartedItems />}
        <DropdownMenuItem asChild className="gap-2 text-sm">
          <a href={`mailto:${encodeURIComponent(supportEmail)}`}>
            <IconHelp className="h-3.5 w-3.5" />
            {i18nT("Contact support")}
          </a>
        </DropdownMenuItem>
        <DropdownMenuSeparator />
        <DropdownMenuItem onClick={logout} className="gap-2 text-sm">
          <IconLogout className="h-3.5 w-3.5" />
          {t(coreMessages.authSignOut)}
        </DropdownMenuItem>
      </DropdownMenuContent>
    </DropdownMenu>
  );
}
