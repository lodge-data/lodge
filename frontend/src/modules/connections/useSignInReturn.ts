import { useEffect, useRef } from "react";
import { useSearchParams } from "react-router-dom";
import { toast } from "sonner";

import { defineSourceText } from "@/lib/i18n";
import { parseRunsParam, RUNS_PARAM, SIGNIN_PARAM } from "./signInAgain";
import { useConnectionSyncs } from "./useConnectionSyncs";
import type { ProjectConnectionsData } from "./useProjectConnections";

/**
 * Back from signing a login in again: follow the runs the server started for
 * its connections, or say the sign-in was cancelled. Each return is handled
 * once, then its parameters leave the address so a reload does not repeat it.
 */
export function useSignInReturn(data: ProjectConnectionsData | null, reload: () => void) {
  const { syncs, followRuns } = useConnectionSyncs(reload);
  const [params, setParams] = useSearchParams();
  const runs = params.get(RUNS_PARAM);
  const signin = params.get(SIGNIN_PARAM);
  const handled = useRef(false);

  useEffect(() => {
    if (!data || (!runs && !signin) || handled.current) return;
    handled.current = true;
    if (signin === "cancelled") {
      toast.message(defineSourceText("Sign-in was cancelled. Nothing changed."));
    } else {
      const parsed = parseRunsParam(runs);
      if (parsed.size > 0) followRuns(parsed);
    }
    setParams(
      (current) => {
        const next = new URLSearchParams(current);
        next.delete(RUNS_PARAM);
        next.delete(SIGNIN_PARAM);
        return next;
      },
      { replace: true },
    );
  }, [data, runs, signin, setParams, followRuns]);

  useEffect(() => {
    if (!runs && !signin) handled.current = false;
  }, [runs, signin]);

  return syncs;
}
