import type { ReactNode } from "react";
import { Navigate, useLocation } from "react-router-dom";
import { useAuth } from "@/providers/AuthProvider";
import { FullScreenLoader } from "@/components/layout/FullScreenLoader";
import { sameOriginReturnPath } from "@/components/layout/returnPath";

interface RequireAuthProps {
  children: ReactNode;
}

export function RequireAuth({ children }: RequireAuthProps) {
  const { user, loading } = useAuth();
  const location = useLocation();

  if (loading) {
    return <FullScreenLoader />;
  }

  const returnPath = sameOriginReturnPath(location.pathname, location.search);

  if (!user) {
    return <Navigate to="/login" state={{ from: returnPath }} replace />;
  }

  if (user.force_password_change && location.pathname !== "/change-password") {
    return (
      <Navigate to="/change-password" state={{ from: returnPath }} replace />
    );
  }

  return <>{children}</>;
}
