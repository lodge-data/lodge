import { IconUserCircle } from "@tabler/icons-react";
import { Separator } from "@/components/ui/separator";
import { LoginEmailSection } from "@/modules/account/LoginEmailSection";
import { TwoFactorSection } from "@/modules/account/TwoFactorSection";
import { useI18n } from "@/lib/i18n";

/** The signed-in person's own account: login email and two-factor authentication. */
export function AccountSettingsPage() {
  const { t: i18nT } = useI18n();
  return (
    <div className="flex h-full flex-col">
      <div className="flex items-center gap-3 px-4 pb-2 pt-4">
        <IconUserCircle className="h-5 w-5 text-muted-foreground" />
        <h1 className="text-lg font-semibold text-foreground">
          {i18nT("Account")}
        </h1>
      </div>
      <Separator />
      <div className="flex-1 overflow-y-auto p-4">
        <div className="mx-auto max-w-3xl space-y-6">
          <LoginEmailSection />
          <Separator />
          <TwoFactorSection />
        </div>
      </div>
    </div>
  );
}
