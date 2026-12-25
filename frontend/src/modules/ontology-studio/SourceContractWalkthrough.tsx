import { useEditorSession } from "@/hooks/useEditorSession";
import { useMemo, useState } from "react";
import { IconDeviceFloppy } from "@tabler/icons-react";

import { ConfigurationWalkthrough } from "@/components/workbench/ConfigurationWalkthrough";
import { type MultiSelectOption } from "@/components/ui/multi-select-popover";
import type {
  ContractDraft,
  ContractMode,
} from "@/modules/admin/ontologyCompleteness/types";
import type {
  EntityTypeDefinitionRead,
  RelationshipTypeRead,
} from "@/modules/pipelines/connectorAdminApi";
import { AssetAnnotationSummary } from "@/modules/workspace/AssetAnnotations";
import { AssetMappingList } from "./AssetMappingList";
import { ContractTypeScopeFields } from "./ContractTypeScopeFields";
import { defineSourceText, defineText, useI18n } from "@/lib/i18n";
import { SourceContractReadiness } from "./SourceContractReadiness";
import type { ResolutionContract } from "./resolutionWorkbenchApi";
import type { CompletenessAsset } from "@/modules/admin/ontologyCompleteness/types";

export function SourceContractWalkthrough({
  open,
  sourceName,
  sourceKind,
  draft,
  entityTypes,
  relationshipTypes,
  busy,
  onOpenChange,
  onSave,
  resolutionContracts = [],
  savedValidation,
  saveError,
  onDraftChange,
  onConfigureMatching,
  inheritedContract = false,
  source,
}: {
  open: boolean;
  sourceName: string;
  sourceKind: string;
  draft: ContractDraft;
  entityTypes: EntityTypeDefinitionRead[];
  relationshipTypes: RelationshipTypeRead[];
  busy: boolean;
  onOpenChange: (open: boolean) => void;
  onSave: (draft: ContractDraft) => void;
  resolutionContracts?: ResolutionContract[];
  savedValidation?: CompletenessAsset | null;
  saveError?: string | null;
  onDraftChange?: () => void;
  onConfigureMatching?: (draft: ContractDraft, entityType: string) => void;
  inheritedContract?: boolean;
  /** The source row, for its tags, note, and active mappings. */
  source: CompletenessAsset;
}) {
  const { t: i18nT } = useI18n();
  const [step, setStep] = useState(0);
  const [workingDraft, setWorkingDraft] = useState(draft);
  const isTable = sourceKind === "datatable";
  const mappingNames = source.mappings
    .map((mapping) =>
      i18nT("{value0} (v{value1})", {
        value0: mapping.name,
        value1: mapping.version,
      }),
    )
    .join(", ");
  const disabled = workingDraft.mode === "disabled";
  const matchingScope = savedValidation
    ? savedValidation.missing_contract_items
        .filter((key) => key.startsWith("entity_resolution:"))
        .map((key) => key.slice("entity_resolution:".length))
    : disabled || sourceKind !== "document"
      ? []
      : (workingDraft.entityTypeScope === "unbounded"
          ? ["*"]
          : workingDraft.allowedEntityTypes
        ).filter(
          (name) =>
            !resolutionContracts.some(
              (contract) =>
                contract.enabled && contract.entity_type_name === name,
            ),
        );
  const missingMatching = matchingScope.map((name) => ({
    name,
    label:
      name === "*"
        ? i18nT("Any object type")
        : entityTypes.find((type) => type.name === name)?.display_name || name,
  }));
  const entityOptions = useMemo<MultiSelectOption[]>(
    () =>
      entityTypes
        .filter((type) => !type.deprecated_at)
        .map((type) => ({
          value: type.name,
          label: type.display_name || type.name,
          color: type.color ?? undefined,
        })),
    [entityTypes],
  );
  const relationshipOptions = useMemo<MultiSelectOption[]>(
    () =>
      relationshipTypes
        .filter((type) => !type.deprecated_at)
        .map((type) => ({
          value: type.name,
          label: type.display_name || type.name,
        })),
    [relationshipTypes],
  );

  useEditorSession(open, sourceKind, () => {
    setStep(0);
    setWorkingDraft(draft);
  });

  function patch(value: Partial<ContractDraft>) {
    onDraftChange?.();
    setWorkingDraft((current) => ({ ...current, ...value }));
  }

  return (
    <ConfigurationWalkthrough
      open={open}
      onOpenChange={onOpenChange}
      title={i18nT("Configure extraction contract")}
      steps={[
        i18nT("Choose extraction behavior"),
        i18nT("Choose allowed kinds"),
        i18nT("Review the contract"),
      ]}
      step={step}
      busy={busy}
      error={saveError}
      canContinue={
        step !== 1 ||
        disabled ||
        ((workingDraft.entityTypeScope === "unbounded" ||
          workingDraft.allowedEntityTypes.length > 0) &&
          (workingDraft.mode !== "entities_and_relationships" ||
            workingDraft.relationshipTypeScope === "unbounded" ||
            workingDraft.allowedRelationshipTypes.length > 0))
      }
      onBack={() => setStep((current) => current - 1)}
      onContinue={() => setStep((current) => current + 1)}
      onSubmit={() => onSave(workingDraft)}
      submitLabel={i18nT("Save contract")}
      submitIcon={<IconDeviceFloppy className="h-4 w-4" />}
    >
      {step === 0 ? (
        <div className="space-y-4">
          <StepTitle
            title={i18nT("What should Lodge extract from this source?")}
            hint={sourceName}
          />
          <AssetAnnotationSummary
            name={source.name}
            tags={source.tags}
            note={source.note}
          />
          {inheritedContract ? (
            <p className="border border-border bg-muted/40 px-3 py-2 text-xs text-muted-foreground">
              {i18nT(
                "This source uses a shared contract. Saving here creates a contract for this source only.",
              )}
            </p>
          ) : null}
          <div className="divide-y divide-border border border-border">
            {(
              [
                [
                  "entities_only",
                  defineText("Items only"),
                  defineText("Pull items without links"),
                ],
                [
                  "entities_and_relationships",
                  defineText("Items and links"),
                  defineText("Pull items and the links between them"),
                ],
                [
                  "disabled",
                  defineText("Disabled"),
                  defineText("Do not pull data from this source"),
                ],
              ] as const
            ).map(([value, label, hint]) => (
              <label
                key={value}
                className="flex cursor-pointer gap-3 p-3 hover:bg-muted/40"
              >
                <input
                  type="radio"
                  className="mt-1"
                  checked={workingDraft.mode === value}
                  onChange={() => patch({ mode: value as ContractMode })}
                />
                <span>
                  <span className="block text-sm font-medium">
                    {i18nT(label)}
                  </span>
                  <span className="block text-xs text-muted-foreground">
                    {i18nT(hint)}
                  </span>
                </span>
              </label>
            ))}
          </div>
          {isTable && !disabled ? (
            <label className="grid gap-1 text-sm">
              <span className="font-medium">
                {i18nT("How should rows become items?")}
              </span>
              <select
                className="h-9 rounded border border-border bg-background px-2"
                value={workingDraft.entityProjectionMode}
                onChange={(event) =>
                  patch({
                    entityProjectionMode: event.target.value as
                      "mapping" | "agent_rows",
                  })
                }
              >
                <option value="mapping">
                  {i18nT("Use the active table mapping")}
                </option>
                <option value="agent_rows">
                  {i18nT("Run the extraction agent for each row")}
                </option>
              </select>
            </label>
          ) : null}
          {isTable &&
          !disabled &&
          workingDraft.entityProjectionMode === "mapping" ? (
            <AssetMappingList asset={source} compact />
          ) : null}
        </div>
      ) : null}

      {step === 1 ? (
        <div className="space-y-4">
          <StepTitle
            title={i18nT("Which kinds can come from this source?")}
            hint={i18nT(
              "Limit extraction to selected kinds, or allow any kind.",
            )}
          />
          <ContractTypeScopeFields
            draft={workingDraft}
            entityOptions={entityOptions}
            relationshipOptions={relationshipOptions}
            disabled={disabled || busy}
            onChange={patch}
          />
        </div>
      ) : null}

      {step === 2 ? (
        <div className="space-y-4">
          <StepTitle
            title={i18nT("Review the exact contract")}
            hint={i18nT(
              "The saved contract remains editable from the source workbench.",
            )}
          />
          <dl className="divide-y divide-border border border-border text-sm">
            <ReviewRow label={i18nT("Source")} value={sourceName} />
            <ReviewRow
              label={i18nT("Behavior")}
              value={modeLabel(workingDraft.mode)}
            />
            {isTable ? (
              <ReviewRow
                label={i18nT("Row extraction")}
                value={
                  workingDraft.entityProjectionMode === "mapping"
                    ? mappingNames || i18nT("Active table mapping (none yet)")
                    : i18nT("Extraction agent per row")
                }
              />
            ) : null}
            <ReviewRow
              label={i18nT("Kinds")}
              value={
                workingDraft.entityTypeScope === "unbounded"
                  ? i18nT("Allow any kind")
                  : workingDraft.allowedEntityTypes.join(", ")
              }
            />
            <ReviewRow
              label={i18nT("Link kinds")}
              value={
                workingDraft.mode === "entities_and_relationships"
                  ? workingDraft.relationshipTypeScope === "unbounded"
                    ? i18nT("Allow any kind")
                    : workingDraft.allowedRelationshipTypes.join(", ")
                  : i18nT("Not extracted")
              }
            />
          </dl>
          <SourceContractReadiness
            missingTypes={missingMatching}
            settingsSaved={
              savedValidation?.contract_status === "contract_incomplete"
            }
            savedReason={
              savedValidation?.contract_status === "contract_incomplete" &&
              !savedValidation.missing_contract_items[0]?.startsWith(
                "entity_resolution:",
              )
                ? savedValidation.contract_reason
                : undefined
            }
            busy={busy}
            onConfigure={
              onConfigureMatching
                ? (type) => onConfigureMatching(workingDraft, type)
                : undefined
            }
          />
        </div>
      ) : null}
    </ConfigurationWalkthrough>
  );
}

function StepTitle({ title, hint }: { title: string; hint: string }) {
  return (
    <div>
      <h3 className="text-base font-semibold">{title}</h3>
      <p className="mt-1 text-sm text-muted-foreground">{hint}</p>
    </div>
  );
}

function ReviewRow({ label, value }: { label: string; value: string }) {
  return (
    <div className="grid grid-cols-[9rem_minmax(0,1fr)] gap-3 px-3 py-2.5">
      <dt className="text-xs text-muted-foreground">{label}</dt>
      <dd className="min-w-0 break-words font-medium">{value}</dd>
    </div>
  );
}

function modeLabel(mode: ContractMode): string {
  if (mode === "entities_and_relationships")
    return defineSourceText("Items and links");
  if (mode === "entities_only") return defineSourceText("Items only");
  return defineSourceText("Disabled");
}
