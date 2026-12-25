import { IconPuzzle } from "@tabler/icons-react";
import { useSearchParams } from "react-router-dom";
import { TabbedSettings } from "@/components/admin/TabbedSettings";
import { Separator } from "@/components/ui/separator";
import { ConnectorAppsSection } from "@/modules/admin/integrations/ConnectorAppsSection";
import { EmailDeliverySection } from "@/modules/admin/integrations/EmailDeliverySection";
import { FirecrawlSection } from "@/modules/admin/integrations/FirecrawlSection";
import { useAdminCan } from "@/hooks/useAdminAccess";
import { useI18n } from "@/lib/i18n";

export function AdminIntegrations() {
  const { t: i18nT } = useI18n();
  const [searchParams] = useSearchParams();
  const requestedTab = searchParams.get("tab");
  const { can, systemAdmin } = useAdminCan();
  // Each tab is shown to the callers its backend admits (see the nav rule,
  // which opens the page to a holder of any one of these).
  const tabs = [
    {
      key: "firecrawl",
      label: i18nT("Firecrawl"),
      content: <FirecrawlSection />,
      visible: can("tenant.settings.read"),
    },
    {
      key: "email-delivery",
      label: i18nT("Email delivery"),
      content: <EmailDeliverySection />,
      visible: systemAdmin || can("tenant.communication.manage"),
    },
    {
      key: "connector-apps",
      label: i18nT("Connector sign-in"),
      content: <ConnectorAppsSection />,
      visible: systemAdmin || can("tenant.integration.manage"),
    },
  ]
    .filter((tab) => tab.visible)
    .map(({ key, label, content }) => ({ key, label, content }));
  const defaultTab =
    tabs.find((tab) => tab.key === requestedTab)?.key ?? tabs[0]?.key;

  return (
    <div className="flex h-full flex-col">
      <div className="flex items-center gap-3 px-2 pb-2 pt-2">
        <IconPuzzle className="h-5 w-5 text-muted-foreground" />
        <div>
          <h1 className="text-lg font-semibold text-foreground">
            {i18nT("Integrations")}
          </h1>
          <p className="text-xs text-muted-foreground">
            {i18nT(
              "Tenant-scoped credentials and URLs for third-party services Lodge proxies on behalf of the workspace.",
            )}
          </p>
        </div>
      </div>
      <Separator />
      <TabbedSettings defaultKey={defaultTab} tabs={tabs} />
    </div>
  );
}
