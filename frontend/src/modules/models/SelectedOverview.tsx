import { defineSourceText, useI18n } from "@/lib/i18n";
import { MODEL_CARD_REVIEW_STATUS_LABELS } from "./modelCardPresentation";
import type { useModelStudio } from "./useModelStudio";

export function SelectedOverview({
  model,
  state,
}: {
  model: NonNullable<ReturnType<typeof useModelStudio>["selectedModel"]>;
  state: ReturnType<typeof useModelStudio>;
}) {
  const { t: i18nT } = useI18n();
  const ready = state.deployments.filter(
    (row) => row.status === "ready",
  ).length;
  return (
    <div className="h-full overflow-auto p-3 text-xs">
      <div className="flex flex-wrap items-center gap-x-5 gap-y-1 border-b pb-2">
        <Status label={i18nT("Task")} value={model.task_type} />
        <Status
          label={i18nT("Versions")}
          value={String(state.versions.length)}
        />
        <Status label={i18nT("Runs")} value={String(state.runs.length)} />
        <Status label={i18nT("Ready deployments")} value={String(ready)} />
      </div>
      <div className="mt-4 grid gap-4 lg:grid-cols-2">
        <section className="border-t pt-2">
          <h3 className="font-semibold">{i18nT("Prediction contract")}</h3>
          <dl className="mt-2 grid grid-cols-[8rem_minmax(0,1fr)] gap-y-1.5">
            <dt className="text-muted-foreground">{i18nT("Target")}</dt>
            <dd className="font-mono">{model.target_column}</dd>
            <dt className="text-muted-foreground">{i18nT("Row key")}</dt>
            <dd className="font-mono">{model.entity_key_column ?? "—"}</dd>
            <dt className="text-muted-foreground">{i18nT("Features")}</dt>
            <dd>{model.input_schema.columns?.length ?? 0}</dd>
            <dt className="text-muted-foreground">{i18nT("Configuration")}</dt>
            <dd>
              {defineSourceText("v")}
              {model.config_version}
            </dd>
          </dl>
        </section>
        <section className="border-t pt-2">
          <h3 className="font-semibold">{i18nT("Governance status")}</h3>
          <dl className="mt-2 grid grid-cols-[8rem_minmax(0,1fr)] gap-y-1.5">
            <dt className="text-muted-foreground">{i18nT("Model card")}</dt>
            <dd>
              {state.card
                ? i18nT("{value0} · revision {value1}", {
                    value0: i18nT(
                      MODEL_CARD_REVIEW_STATUS_LABELS[state.card.review_status],
                    ),
                    value1: state.card.revision,
                  })
                : "—"}
            </dd>
            <dt className="text-muted-foreground">{i18nT("Risk")}</dt>
            <dd className="capitalize">{state.card?.risk_rating ?? "—"}</dd>
            <dt className="text-muted-foreground">
              {i18nT("Approved versions")}
            </dt>
            <dd>
              {state.versions.filter((row) => row.state === "approved").length}
            </dd>
            <dt className="text-muted-foreground">
              {i18nT("Release channels")}
            </dt>
            <dd>
              {
                new Set(
                  state.releases
                    .filter((row) => !row.superseded_at)
                    .map((row) => row.channel),
                ).size
              }
            </dd>
          </dl>
        </section>
      </div>
      <section className="mt-4 border-t pt-2">
        <h3 className="font-semibold">{i18nT("Purpose")}</h3>
        <p className="mt-1 max-w-4xl text-muted-foreground">
          {model.description || i18nT("No description has been recorded.")}
        </p>
      </section>
    </div>
  );
}

function Status({ label, value }: { label: string; value: string }) {
  return (
    <span className="min-w-0">
      <span className="mr-1 text-muted-foreground">{label}</span>
      <strong className="capitalize">{value}</strong>
    </span>
  );
}
