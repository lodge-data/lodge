import { IconBell } from "@tabler/icons-react";
import { Separator } from "@/components/ui/separator";
import { NotificationPreferences } from "@/modules/notifications/NotificationPreferences";
import { NotificationSubscriptions } from "@/modules/notifications/NotificationSubscriptions";
import { defineSourceText, useI18n } from "@/lib/i18n";

export function NotificationSettingsPage() {
  const { t: i18nT } = useI18n();
  return (
    <div className="flex h-full flex-col">
      <div className="flex items-center gap-3 px-4 pb-2 pt-4">
        <IconBell className="h-5 w-5 text-muted-foreground" />
        <h1 className="text-lg font-semibold text-foreground">
          {i18nT("Notification settings")}
        </h1>
      </div>
      <Separator />
      <div className="flex-1 overflow-y-auto p-4">
        <div className="mx-auto max-w-3xl">
          <p className="text-muted-foreground mb-4 text-xs leading-relaxed">
            {i18nT(
              "Control notifications across your account, then edit project-specific subscriptions below.",
            )}
          </p>
          <NotificationPreferences />
          <NotificationSubscriptions subjectLabel={defineSourceText("You")} />
        </div>
      </div>
    </div>
  );
}
