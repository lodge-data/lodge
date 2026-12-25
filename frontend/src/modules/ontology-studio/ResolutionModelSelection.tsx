import type { Dispatch, SetStateAction } from "react";
import { ModelStartupNotice } from "@/modules/models/ModelStartupNotice";
import type {
  ResolutionContractDraft,
  ResolutionScoringModel,
} from "./resolutionWorkbenchApi";

export function ResolutionModelSelection({
  draft,
  setDraft,
  models,
}: {
  draft: ResolutionContractDraft;
  setDraft: Dispatch<SetStateAction<ResolutionContractDraft>>;
  models: ResolutionScoringModel[];
}) {
  return (
    <>
      <label className="block text-xs font-medium">
        Resolution model
        <select
          aria-label="Resolution model"
          className="mt-1 h-9 w-full border border-border bg-background px-2 text-sm"
          value={draft.configuredModelId}
          onChange={(event) => {
            const model = models.find((item) => item.id === event.target.value);
            setDraft((current) => ({
              ...current,
              configuredModelId: event.target.value,
              configuredServedModelId: model?.served_model_id ?? "",
              configuredModelVersionId: model?.model_version_id ?? "",
              configuredDeploymentId: model?.deployment_id ?? "",
              configuredModelCardId: model?.model_card_id ?? "",
              configuredModelRenderVersion: model?.render_version ?? 1,
            }));
          }}
        >
          {models.map((model) => (
            <option key={model.id} value={model.id}>
              {model.display_name}
              {model.is_default ? " · Lodge default" : ""} · render v
              {model.render_version}
            </option>
          ))}
        </select>
        {models.some((model) => model.id === draft.configuredModelId) ? (
          <span className="mt-1 block text-xs font-normal text-muted-foreground">
            Approved release · available on demand · approved model card
          </span>
        ) : null}
      </label>
      <ModelStartupNotice m3 />
    </>
  );
}
