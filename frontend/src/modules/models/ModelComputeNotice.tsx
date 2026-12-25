import { Link } from "react-router-dom";

import { useAdminCan } from "@/hooks/useAdminAccess";
import { useI18n } from "@/lib/i18n";
import { MODEL_COMPUTE_ADMIN_PATH, type ModelComputeGap } from "./modelComputeGap";

/** A one-line, plain-language reason runs cannot start, with the next step for this person. */
export function ModelComputeNotice({ gap }: { gap: ModelComputeGap | null }) {
  const { t: i18nT } = useI18n();
  const { canOpen } = useAdminCan();
  if (gap === null) return null;
  const canSetUp = canOpen(MODEL_COMPUTE_ADMIN_PATH);
  // Only GPU machines are self-serve; other compute is enabled by Lodge.
  const selfServe = gap !== "no_matching_compute";
  const reason = {
    not_set_up: i18nT("Model compute is not set up for this project, so models cannot be trained or run yet."),
    no_gpu_group: i18nT("No GPU machine is available to this project, so this video model cannot run."),
    no_gpu_online: i18nT("No GPU machine is online. Runs you start wait until one connects."),
    no_matching_compute: i18nT("Lodge compute for this kind of model is not enabled for your organization. Contact Lodge support to enable it."),
  }[gap];
  return (
    <p
      role="status"
      className="border-b px-3 py-2 text-xs text-amber-700 dark:text-amber-300"
      data-testid="model-compute-notice"
    >
      {reason}{" "}
      {selfServe ? (
        canSetUp ? (
          <Link to={MODEL_COMPUTE_ADMIN_PATH} className="font-medium underline underline-offset-2">
            {gap === "no_gpu_online" ? i18nT("Check GPU machines") : i18nT("Connect a GPU machine")}
          </Link>
        ) : (
          <span className="text-muted-foreground">
            {i18nT("Ask an administrator to connect a GPU machine under Admin, Model compute.")}
          </span>
        )
      ) : null}
    </p>
  );
}
