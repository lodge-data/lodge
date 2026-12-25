import { lazy, Suspense, useEffect, useState } from "react";
import { OPEN_UPGRADE_EVENT } from "@/api/planRefusal";
import { useUpgradeOffer } from "./billingStatus";

const LazyUpgradePlanDialog = lazy(() =>
  import("@/modules/enterprise/admin/UpgradePlanDialog").then((module) => ({
    default: module.UpgradePlanDialog,
  })),
);

/**
 * Answers `openUpgrade()` from anywhere in the app (the sidebar, a limit
 * notice, the trial reminder) with the plan picker in place, for someone who
 * can change this organization's plan while it is on Free or the Growth
 * trial. Anyone else is left unanswered, so `openUpgrade()` falls back to
 * Billing & Usage.
 */
export function UpgradeHost() {
  const { offered: mayUpgrade } = useUpgradeOffer();
  const [open, setOpen] = useState(false);
  // The picker's code loads the first time it is asked for, not with the shell.
  const [requested, setRequested] = useState(false);

  useEffect(() => {
    if (!mayUpgrade) return;
    const answer = (event: Event) => {
      event.preventDefault();
      setRequested(true);
      setOpen(true);
    };
    window.addEventListener(OPEN_UPGRADE_EVENT, answer);
    return () => window.removeEventListener(OPEN_UPGRADE_EVENT, answer);
  }, [mayUpgrade]);

  if (!mayUpgrade || !requested) return null;
  return (
    <Suspense fallback={null}>
      <LazyUpgradePlanDialog open={open} onOpenChange={setOpen} />
    </Suspense>
  );
}
