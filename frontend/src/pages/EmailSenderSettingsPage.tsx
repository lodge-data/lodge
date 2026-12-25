import { IconMailForward } from "@tabler/icons-react";
import { Link } from "react-router-dom";
import { Button } from "@/components/ui/button";
import { Separator } from "@/components/ui/separator";
import { PersonalEmailSenderSection } from "@/modules/email/PersonalEmailSenderSection";
import { useAuth } from "@/providers/AuthProvider";
import { useI18n } from "@/lib/i18n";

/** Standalone home for each user's own sending provider and credentials. */
export function EmailSenderSettingsPage() {
  const { t: i18nT } = useI18n();
  const { user } = useAuth();
  return (
    <div className="flex h-full flex-col">
      <div className="flex items-center gap-3 px-4 pb-2 pt-4">
        <IconMailForward className="h-5 w-5 text-muted-foreground" />
        <h1 className="text-lg font-semibold text-foreground">
          {i18nT("Email sending")}
        </h1>
      </div>
      <Separator />
      <div className="flex-1 overflow-y-auto p-4">
        <div className="mx-auto max-w-3xl space-y-5">
          <PersonalEmailSenderSection />
          {user?.is_admin ? (
            <>
              <Separator />
              <div className="flex items-center justify-between gap-4">
                <div>
                  <h2 className="text-sm font-medium">
                    {i18nT("Workspace defaults")}
                  </h2>
                  <p className="text-xs text-muted-foreground">
                    {i18nT(
                      "Configure tenant-wide Resend or Gmail fallback credentials.",
                    )}
                  </p>
                </div>
                <Button asChild variant="outline">
                  <Link to="/admin/integrations?tab=email-delivery">
                    {i18nT("Configure defaults")}
                  </Link>
                </Button>
              </div>
            </>
          ) : null}
        </div>
      </div>
    </div>
  );
}
