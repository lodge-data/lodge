import {
  IconAlertTriangle,
  IconArrowRight,
  IconCheck,
  IconPlayerPause,
} from "@tabler/icons-react";

import { cn } from "@/lib/utils";
import { defineSourceText, useI18n, type LocalizedText } from "@/lib/i18n";

import type {
  ManagedPipelineDefinition,
  ManagedPipelineGraphNode,
  ManagedPipelineNodeRead,
  ManagedPipelineNodeTypeDefinition,
} from "../api";
import { InspectorHashChip } from "./Inspector";
import {
  assetKindLabel,
  contractStatus,
  declaredOutputAssets,
  humanConfigKey,
  missingRequiredConfig,
  portAssets,
  providerStatusLabels,
  resolvedInputAssets,
  runAfterStepLabels,
  schemaFieldLabels,
  type DisplayAsset,
} from "./nodeContractModel";

interface Props {
  node: ManagedPipelineNodeRead;
  definition?: ManagedPipelineDefinition;
  graphNode?: ManagedPipelineGraphNode | null;
  graphNodesByKey?: Map<string, ManagedPipelineGraphNode>;
  nodeTypeDefinition?: ManagedPipelineNodeTypeDefinition | null;
}

/**
 * The first thing every step modal shows: whether the step can run, what it
 * needs, what it reads and what it makes, in that order and in plain words.
 * Developer detail stays behind one disclosure at the bottom.
 */
export function NodeContractPanel({
  node,
  definition,
  graphNode,
  graphNodesByKey,
  nodeTypeDefinition,
}: Props) {
  const { t: i18nT } = useI18n();
  if (!nodeTypeDefinition && !graphNode) return null;

  const missingRequired = missingRequiredConfig(
    node,
    nodeTypeDefinition?.executable_required_config,
  );
  const schemaTitles =
    (nodeTypeDefinition?.draft_config_schema?.properties as
      | Record<string, { title?: LocalizedText }>
      | undefined) ?? {};
  const requiredLabel = (key: string) =>
    schemaTitles[key]?.title || humanConfigKey(key);
  const inputAssets = resolvedInputAssets({
    definition,
    node,
    graphNode,
    graphNodesByKey,
    translate: i18nT,
  });
  const outputAssets = declaredOutputAssets(graphNode);
  const reads =
    inputAssets.length > 0
      ? inputAssets
      : portAssets(nodeTypeDefinition?.input_ports ?? [], i18nT);
  const makes =
    outputAssets.length > 0
      ? outputAssets
      : portAssets(nodeTypeDefinition?.output_ports ?? [], i18nT);
  const runAfterSteps = runAfterStepLabels(definition, node);
  const status = contractStatus(node.enabled, missingRequired);
  const StatusIcon =
    status.kind === "ready"
      ? IconCheck
      : status.kind === "draft"
        ? IconPlayerPause
        : IconAlertTriangle;

  return (
    <section
      className="space-y-4 border-b border-border pb-5"
      aria-label={i18nT("Step summary")}
    >
      <div className="flex items-start gap-3">
        <span
          className={cn(
            "mt-0.5 inline-flex h-6 w-6 shrink-0 items-center justify-center rounded-full",
            status.kind === "ready"
              ? "bg-emerald-500/15 text-emerald-700 dark:text-emerald-300"
              : status.kind === "draft"
                ? "bg-muted text-muted-foreground"
                : "bg-amber-500/15 text-amber-800 dark:text-amber-200",
          )}
        >
          <StatusIcon className="h-3.5 w-3.5" aria-hidden />
        </span>
        <div className="min-w-0 space-y-0.5">
          <div className="font-medium">{i18nT(status.label)}</div>
          <div className="text-label text-muted-foreground">
            {i18nT(status.detail)}
          </div>
          {nodeTypeDefinition?.description ? (
            <div className="text-label text-muted-foreground">
              {nodeTypeDefinition.description}
            </div>
          ) : null}
        </div>
      </div>

      {missingRequired.length > 0 ? (
        <div className="flex flex-wrap items-center gap-1.5 text-label">
          <span className="font-medium">{i18nT("Still needed:")}</span>
          {missingRequired.map((key) => (
            <span
              key={key}
              className="rounded-full border border-amber-500/30 bg-amber-500/10 px-2 py-0.5 text-amber-800 dark:text-amber-200"
            >
              {i18nT(requiredLabel(key))}
            </span>
          ))}
        </div>
      ) : null}

      <div className="grid items-stretch gap-2 sm:grid-cols-[minmax(0,1fr)_auto_minmax(0,1fr)]">
        <AssetColumn
          label={defineSourceText("Uses")}
          emptyLabel={defineSourceText("Nothing from earlier steps")}
          assets={reads}
        />
        <IconArrowRight
          className="hidden h-4 w-4 self-center text-muted-foreground sm:block"
          aria-hidden
        />
        <AssetColumn
          label={defineSourceText("Produces")}
          emptyLabel={defineSourceText("Nothing saved")}
          assets={makes}
        />
      </div>

      {runAfterSteps.length > 0 ? (
        <div className="text-label text-muted-foreground">
          {i18nT("Waits for {steps} to finish first.", {
            steps: runAfterSteps.join(", "),
          })}
        </div>
      ) : null}

      <TechnicalDetails nodeTypeDefinition={nodeTypeDefinition ?? null} />
    </section>
  );
}

function AssetColumn({
  label,
  emptyLabel,
  assets,
}: {
  label: LocalizedText;
  emptyLabel: LocalizedText;
  assets: DisplayAsset[];
}) {
  const { t: i18nT } = useI18n();
  return (
    <div className="min-w-0 rounded-md border border-border bg-muted/20 px-3 py-2">
      <div className="mb-1 text-caption font-medium uppercase tracking-wide text-muted-foreground">
        {i18nT(label)}
      </div>
      {assets.length === 0 ? (
        <div className="text-label text-muted-foreground">{i18nT(emptyLabel)}</div>
      ) : (
        <ul className="space-y-1.5">
          {assets.map((asset) => (
            <li key={asset.key} className="min-w-0 text-label">
              <div className="flex min-w-0 items-baseline gap-1.5">
                <span className="min-w-0 font-medium [overflow-wrap:anywhere]">
                  {i18nT(asset.label)}
                </span>
                {asset.required === false ? (
                  <span className="shrink-0 text-muted-foreground">
                    {i18nT("(optional)")}
                  </span>
                ) : null}
              </div>
              <div className="flex flex-wrap items-center gap-1.5 text-caption text-muted-foreground">
                <span>{assetKindLabel(asset.assetKind)}</span>
                {asset.detail ? <span>· {asset.detail}</span> : null}
                {asset.assetId ? (
                  <InspectorHashChip value={asset.assetId} />
                ) : null}
              </div>
            </li>
          ))}
        </ul>
      )}
    </div>
  );
}

function TechnicalDetails({
  nodeTypeDefinition,
}: {
  nodeTypeDefinition: ManagedPipelineNodeTypeDefinition | null;
}) {
  const { t: i18nT } = useI18n();
  if (!nodeTypeDefinition) return null;
  const rows: Array<[string, string[]]> = [
    [
      i18nT("Saves"),
      (nodeTypeDefinition.materialized_asset_kinds ?? []).map(assetKindLabel),
    ],
    [
      i18nT("Reports"),
      [
        ...(nodeTypeDefinition.emitted_events ?? []),
        ...(nodeTypeDefinition.progress_events ?? []),
      ],
    ],
    [
      i18nT("Can run"),
      (nodeTypeDefinition.run_scopes ?? []).map(humanConfigKey),
    ],
    [
      i18nT("Settings fields"),
      schemaFieldLabels(nodeTypeDefinition.draft_config_schema).map(
        humanConfigKey,
      ),
    ],
    [i18nT("Optional fields"), nodeTypeDefinition.optional_config ?? []],
    [i18nT("Provider"), providerStatusLabels(nodeTypeDefinition.provider_status)],
    [
      i18nT("Runtime"),
      [
        nodeTypeDefinition.runtime_handler,
        nodeTypeDefinition.concrete_type,
      ].filter((value): value is string => Boolean(value)),
    ],
  ];
  const filled = rows.filter(([, values]) => values.length > 0);
  if (filled.length === 0) return null;
  return (
    <details className="text-caption text-muted-foreground">
      <summary className="cursor-pointer select-none font-medium hover:text-foreground">
        {i18nT("Technical details")}
      </summary>
      <dl className="mt-2 grid grid-cols-[minmax(0,140px)_minmax(0,1fr)] gap-x-3 gap-y-1.5">
        {filled.map(([label, values]) => (
          <div key={label} className="contents">
            <dt>{label}</dt>
            <dd className="flex min-w-0 flex-wrap gap-1">
              {values.map((value) => (
                <span
                  key={value}
                  className="rounded bg-muted px-1.5 py-0.5 font-mono text-foreground/80"
                >
                  {value}
                </span>
              ))}
            </dd>
          </div>
        ))}
      </dl>
    </details>
  );
}
