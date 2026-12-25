import { useEffect } from "react";
import { useNavigate } from "react-router-dom";

import type { AssetDescriptor } from "@/modules/workspace/api";
import { FinishSetupLine } from "./FinishSetupLine";
import { claimSetupAutoOpen } from "./setupModel";
import { useProjectSetup } from "./useProjectSetup";

/** Project home's setup hook-up. A project with no apps and unfinished setup
 * opens on the setup page, once per session. Otherwise it renders the compact
 * "Finish setup" line until setup is complete. */
export function HomeSetupGate({
  projectId,
  assets,
}: {
  projectId: string;
  /** Home's workspace listing, null until it loads. */
  assets: AssetDescriptor[] | null;
}) {
  const appsLoaded = assets !== null;
  const hasApps = (assets ?? []).some((asset) => asset.kind === "app_workspace");
  const navigate = useNavigate();
  const { setup } = useProjectSetup(projectId);

  useEffect(() => {
    if (!setup || !appsLoaded || setup.complete || hasApps) return;
    if (claimSetupAutoOpen(projectId)) {
      navigate(`/projects/${projectId}/setup`, { replace: true });
    }
  }, [projectId, setup, appsLoaded, hasApps, navigate]);

  return setup ? <FinishSetupLine projectId={projectId} setup={setup} /> : null;
}
