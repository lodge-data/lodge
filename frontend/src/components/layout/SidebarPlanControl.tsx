import { IconSparkles } from "@tabler/icons-react";
import { openUpgrade } from "@/api/planRefusal";
import { Button } from "@/components/ui/button";
import { NavItem } from "@/components/ui/nav-item";
import { useI18n } from "@/lib/i18n";
import { useUpgradeOffer } from "./billingStatus";
import { growthTrial, trialTitle } from "./growthTrial";
import { ShellTooltip } from "./ShellSplitLayout";

/**
 * The plan at the foot of the workspace sidebar, with the upgrade one click
 * away, for someone who can change it while the organization is on Free or
 * the Growth trial. It opens the plan picker in place.
 */
export function SidebarPlanControl({ collapsed }: { collapsed: boolean }) {
  const { t: i18nT } = useI18n();
  const { status, offered } = useUpgradeOffer();
  if (!offered) return null;
  const trial = status ? growthTrial(status) : null;
  const where = trial ? trialTitle(trial.daysLeft, i18nT) : i18nT("Free plan");
  const action = trial ? i18nT("Choose a plan") : i18nT("Upgrade");

  if (collapsed) {
    return (
      <div className="flex flex-col px-2 pb-2">
        <ShellTooltip
          label={`${where}. ${action}`}
          side="right"
        >
          <NavItem
            icon={IconSparkles}
            label={action}
            ariaLabel={`${where}. ${action}`}
            collapsed
            onClick={() => openUpgrade()}
          />
        </ShellTooltip>
      </div>
    );
  }
  return (
    <div
      className="mx-2 mb-2 rounded-xl border border-border bg-background/70 p-2.5"
      data-testid="sidebar-plan"
    >
      <p className="text-caption text-muted-foreground">{where}</p>
      <Button
        size="sm"
        className="mt-2 w-full gap-1.5"
        onClick={() => openUpgrade()}
      >
        <IconSparkles className="h-3.5 w-3.5" aria-hidden="true" />
        {action}
      </Button>
    </div>
  );
}
