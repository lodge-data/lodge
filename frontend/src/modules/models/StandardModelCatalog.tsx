import { useEffect, useState } from "react";

import { Button } from "@/components/ui/button";
import { useI18n } from "@/lib/i18n";
import type { ModelServingProfile } from "./api";
import {
  bindStandardModel,
  fetchStandardModels,
  type StandardModelPublication,
} from "./standardModelApi";

export function StandardModelCatalog({
  projectId,
  profiles,
  onBound,
}: {
  projectId: string;
  profiles: ModelServingProfile[];
  onBound: (modelId: string) => Promise<void>;
}) {
  const { t: i18nT } = useI18n();
  const [models, setModels] = useState<StandardModelPublication[]>([]);
  const [selected, setSelected] = useState<Record<string, string>>({});
  const [busy, setBusy] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    let current = true;
    setModels([]);
    setError(null);
    fetchStandardModels(projectId).then(
      (rows) => {
        if (current) setModels(rows.filter((row) => row.role !== "entity_encoder"));
      },
      (reason: unknown) => {
        if (current) setError(reason instanceof Error ? reason.message : i18nT("Could not load standard models"));
      },
    );
    return () => { current = false; };
  }, [projectId, i18nT]);

  async function add(model: StandardModelPublication, profileId: string) {
    setBusy(model.id);
    setError(null);
    try {
      const result = await bindStandardModel(projectId, model.id, profileId);
      await onBound(result.model_id);
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : i18nT("Could not add model"));
    } finally {
      setBusy(null);
    }
  }

  if (!models.length && !error) return null;
  return (
    <section className="shrink-0 border-b px-3 py-2 text-xs" aria-label={i18nT("Standard models")}>
      <div className="mb-1 font-semibold">{i18nT("Standard models")}</div>
      {error ? <p role="alert" className="text-destructive">{error}</p> : null}
      {models.map((model) => {
        const options = profiles.filter((profile) => model.permitted_serving_profile_ids.includes(profile.id));
        const profileId = selected[model.id] ?? options[0]?.id ?? "";
        return (
          <div key={model.id} className="flex min-w-0 items-center gap-2 border-t py-1.5">
            <div className="min-w-0 flex-1">
              <div className="truncate font-medium">{model.name}</div>
              {!model.available && model.unavailable_reason ? (
                <div className="text-muted-foreground">{model.unavailable_reason}</div>
              ) : null}
            </div>
            {options.length > 1 ? (
              <select
                aria-label={i18nT("Compute profile for {value0}", { value0: model.name })}
                className="h-7 max-w-40 border bg-background px-1"
                value={profileId}
                onChange={(event) => setSelected((current) => ({ ...current, [model.id]: event.target.value }))}
              >
                {options.map((profile) => <option key={profile.id} value={profile.id}>{profile.display_name}</option>)}
              </select>
            ) : null}
            <Button size="sm" disabled={!model.available || !profileId || busy !== null} onClick={() => void add(model, profileId)}>
              {busy === model.id ? i18nT("Adding…") : i18nT("Add")}
            </Button>
          </div>
        );
      })}
    </section>
  );
}
