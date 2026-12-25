import type { ReactNode } from "react";
import { Navigate } from "react-router-dom";
import { FullScreenLoader } from "@/components/layout/FullScreenLoader";
import { Button } from "@/components/ui/button";
import { useAdminAccess } from "@/hooks/useAdminAccess";
import { useI18n } from "@/lib/i18n";
import { ruleAllows, type AdminAccessRule } from "@/modules/admin/adminAccess";
import { adminAreaVisible } from "@/modules/admin/adminNav";
import { useAuth } from "@/providers/AuthProvider";

interface RequireAdminProps {
  children: ReactNode;
  /** Narrower than the admin area: the caller must satisfy this rule.
   * Without it, any caller who administers some admin page may enter. */
  rule?: AdminAccessRule;
}

/** The admin area's door, decided by the caller's resolved authority
 * (GET /auth/me/admin-access) rather than the `is_admin` flag: a user
 * holding a tenant grant administers the pages that grant covers. */
export function RequireAdmin({ children, rule }: RequireAdminProps) {
  const { t: i18nT } = useI18n();
  const { user, loading } = useAuth();
  const adminAccess = useAdminAccess();

  if (loading) {
    return <FullScreenLoader />;
  }

  if (!user) {
    return <Navigate to="/login" replace />;
  }

  if (adminAccess.status === "loading") {
    return <FullScreenLoader />;
  }

  if (adminAccess.status === "error") {
    return (
      <div className="flex h-screen w-screen flex-col items-center justify-center gap-3 p-4 text-center">
        <p className="text-sm font-medium">
          {i18nT("Could not load your admin access")}
        </p>
        <p className="max-w-md text-xs text-muted-foreground">
          {adminAccess.error}
        </p>
        <Button size="sm" variant="outline" onClick={adminAccess.retry}>
          {i18nT("Retry")}
        </Button>
      </div>
    );
  }

  const allowed = rule
    ? ruleAllows(rule, adminAccess.access)
    : adminAreaVisible(adminAccess.access);
  if (!allowed) {
    return <Navigate to="/research" replace />;
  }

  return <>{children}</>;
}
