import { IconArrowLeft, IconBell } from "@tabler/icons-react";
import { useEffect, useState } from "react";
import { Link, useParams } from "react-router-dom";
import { apiFetch } from "@/api/client";
import { Separator } from "@/components/ui/separator";
import { NotificationSubscriptions } from "@/modules/notifications/NotificationSubscriptions";
import { defineSourceText, useI18n } from "@/lib/i18n";

interface UserRow {
  id: string;
  email: string;
  display_name: string | null;
  is_admin: boolean;
  is_active: boolean;
}

export function AdminUserNotifications() {
  const { t: i18nT, rich: i18nRich } = useI18n();
  const { userId } = useParams<{ userId: string }>();
  const [user, setUser] = useState<UserRow | null>(null);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    if (!userId) return;
    apiFetch<UserRow>(`/admin/users/${userId}`)
      .then(setUser)
      .catch((e) =>
        setError(e instanceof Error ? e.message : defineSourceText("Failed to load user")),
      );
  }, [userId]);

  if (!userId) {
    return (
      <div className="p-4 text-sm text-muted-foreground">
        {i18nT("Missing user id")}
      </div>
    );
  }

  const displayLabel = user
    ? user.display_name || user.email
    : defineSourceText("user {value0}…", { value0: userId.slice(0, 8) });

  return (
    <div className="flex h-full flex-col">
      <div className="flex items-center justify-between px-2 pb-2 pt-2">
        <div className="flex items-center gap-3">
          <IconBell className="h-5 w-5 text-muted-foreground" />
          <h1 className="text-lg font-semibold text-foreground">
            {i18nT("Notifications for {value0}", { value0: displayLabel })}
          </h1>
        </div>
        <Link
          to="/admin/users"
          className="border-border hover:bg-surface-hover flex items-center gap-1 rounded border px-2 py-1 text-xs"
        >
          <IconArrowLeft size={12} />
          {i18nRich("Back to users")}
        </Link>
      </div>
      <Separator />
      {error && (
        <div className="border-destructive/30 bg-destructive/10 text-destructive m-3 rounded border px-3 py-2 text-xs">
          {error}
        </div>
      )}
      <div className="flex-1 overflow-y-auto p-3">
        <div className="mx-auto max-w-3xl">
          <p className="text-muted-foreground mb-4 text-xs leading-relaxed">
            {i18nT(
              "Managing subscriptions on behalf of {value0}. Changes here take effect immediately and the user sees them on their own notification settings page.",
              { value0: displayLabel },
            )}
          </p>
          <NotificationSubscriptions
            targetUserId={userId}
            subjectLabel={displayLabel}
          />
        </div>
      </div>
    </div>
  );
}
