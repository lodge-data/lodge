import { CROSS_PROJECT_TEXT } from "./crossProjectResolutionText";
import { ModelStartupNotice } from "@/modules/models/ModelStartupNotice";
import { ResolutionModelSelection } from "./ResolutionModelSelection";
import { useEditorSession } from "@/hooks/useEditorSession";
import { useMemo, useState } from "react";
import { toast } from "sonner";

import {
  ConfigurationFieldLabel,
  ConfigurationWalkthrough,
} from "@/components/workbench/ConfigurationWalkthrough";
import { Input } from "@/components/ui/input";
import {
  MultiSelectPopover,
  type MultiSelectOption,
} from "@/components/ui/multi-select-popover";
import {
  draftFromContract,
  getResolutionScoringOptions,
  saveResolutionContract,
  startResolutionRun,
  type ResolutionContract,
  type ResolutionContractDraft,
  type ResolutionScoringMethod,
  type ResolutionScoringOptions,
} from "./resolutionWorkbenchApi";
import { ResolutionConstraints } from "./ResolutionConstraints";
import { constraintError } from "./resolutionWorkbenchApi";
import { schemaOptions } from "./schemaSelectionOptions";
import { ResolutionRunScope } from "./ResolutionRunScope";
import {
  PROJECT_SCOPE,
  crossProjectRequest,
  scopeComplete,
  type ResolutionRunScopeChoice,
} from "./crossProjectResolution";
import { useI18n } from "@/lib/i18n";

const RESOLUTION_SETUP_STEPS = [
  "Scope",
  "Rule families",
  "Scoring",
  "Decisions",
  "Review",
] as const;

const METHOD_COPY: Record<
  ResolutionScoringMethod,
  { label: string; description: string }
> = {
  deterministic: {
    label: "Exact identifiers and saved rules",
    description: "Only decide matches proven by identifiers or approved name decisions.",
  },
  fellegi_sunter: {
    label: "Fellegi–Sunter scoring formula",
    description: "Score bounded candidate pairs with the configured comparison formula.",
  },
  configured_model: {
    label: "Configured resolution model",
    description: "Use the active served model, then route uncertain cases for review.",
  },
  codex: {
    label: "Codex adjudication",
    description: "Send bounded ambiguous pairs to Codex without a structured scorer.",
  },
};

function recordArray(value: unknown): Record<string, unknown>[] {
  return Array.isArray(value)
    ? value.filter(
        (item): item is Record<string, unknown> =>
          Boolean(item) && typeof item === "object" && !Array.isArray(item),
      )
    : [];
}

function stringArray(value: unknown): string[] {
  return Array.isArray(value)
    ? value.map((item) => String(item).trim()).filter(Boolean)
    : [];
}

function rulePath(rule: Record<string, unknown>): string {
  const path = rule.path;
  return Array.isArray(path) ? stringArray(path).join(".") : String(path ?? "").trim();
}

function compactList(values: string[], empty: string): string {
  return values.length > 0 ? values.join(", ") : empty;
}

function methodUnavailable(
  method: ResolutionScoringMethod,
  options: ResolutionScoringOptions | null,
  binaryFormulaSupported: boolean,
  crossProjectReason: string | null,
): string | null {
  if (method === "deterministic" && crossProjectReason) return crossProjectReason;
  if (method === "fellegi_sunter" && !binaryFormulaSupported) {
    return "This type participates in a parent/child ontology, so binary scoring is unsafe.";
  }
  if (method === "configured_model" && options?.configured_model_status !== "ready") {
    return options?.configured_model_status === "unavailable"
      ? "The configured model is currently unavailable."
      : "No compatible resolution model is configured.";
  }
  return null;
}

export function ResolutionSetupDialog({
  open,
  mode,
  projectId,
  entityTypeName,
  entityTypeLabel,
  propertyNames,
  binaryFormulaSupported,
  contract,
  onOpenChange,
  onComplete,
}: {
  open: boolean;
  mode: "edit" | "run";
  projectId: string;
  entityTypeName: string;
  entityTypeLabel: string;
  propertyNames: string[];
  binaryFormulaSupported: boolean;
  contract: ResolutionContract | null;
  onOpenChange: (open: boolean) => void;
  onComplete: (contract: ResolutionContract) => void;
}) {
  const { t } = useI18n();
  const [step, setStep] = useState(0);
  const [draft, setDraft] = useState<ResolutionContractDraft>(() =>
    draftFromContract(contract),
  );
  const [options, setOptions] = useState<ResolutionScoringOptions | null>(null);
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [scope, setScope] = useState<ResolutionRunScopeChoice>(PROJECT_SCOPE);
  const crossProject = mode === "run" ? crossProjectRequest(scope) : null;
  const crossProjectReason = crossProject ? t(CROSS_PROJECT_TEXT.identifiersOnlyUnavailable) : null;

  useEditorSession(open, JSON.stringify([projectId, entityTypeName, mode]), () => {
    const next = draftFromContract(contract);
    if (mode === "run") next.enabled = true;
    setDraft(next);
    setStep(0);
    setError(null);
    setScope(PROJECT_SCOPE);
    const controller = new AbortController();
    void getResolutionScoringOptions(projectId, entityTypeName, controller.signal)
      .then((nextOptions) => {
        if (controller.signal.aborted) return;
        setOptions(nextOptions);
        setDraft((current) => {
          if (
            current.scoringMethod !== "configured_model" ||
            current.configuredModelId ||
            nextOptions.configured_models.length === 0
          ) {
            return current;
          }
          const model =
            nextOptions.configured_models.find((item) => item.is_default) ??
            nextOptions.configured_models[0];
          return {
            ...current,
            configuredModelId: model.id,
            configuredServedModelId: model.served_model_id,
            configuredModelVersionId: model.model_version_id,
            configuredDeploymentId: model.deployment_id,
            configuredModelCardId: model.model_card_id,
            configuredModelRenderVersion: model.render_version,
          };
        });
      })
      .catch(() => {
        if (controller.signal.aborted) return;
        setOptions({
          formula_available: true,
          identifier_namespaces: [],
          configured_models: [],
          configured_model_status: "unavailable",
        });
      });
    return () => controller.abort();
  });

  const selectedModel = options?.configured_models.find(
    (model) => model.id === draft.configuredModelId,
  );
  const comparisonChoices = useMemo(
    () => [...new Set([...propertyNames, "canonical_name"])].sort(),
    [propertyNames],
  );
  const identifierChoices = useMemo(
    () => schemaOptions([...propertyNames, ...(options?.identifier_namespaces ?? [])], [
      ...draft.hardIdentifiers,
      ...draft.weakIdentifiers,
    ]),
    [draft.hardIdentifiers, draft.weakIdentifiers, options, propertyNames],
  );
  const compositeKeys = recordArray(contract?.composite_key_config?.keys).map((key) => {
    const components = recordArray(key.components).map((component) =>
      component.kind === "identifier"
        ? String(component.namespace ?? "").trim()
        : component.kind === "related_entity"
        ? String(component.relationship_type ?? "").trim()
        : Array.isArray(component.path)
          ? stringArray(component.path).join(".")
          : String(component.path ?? "").trim(),
    ).filter(Boolean);
    const name = String(key.name ?? "Composite key").trim();
    return components.length > 0 ? `${name}: ${components.join(" + ")}` : name;
  });
  const propertyRules = recordArray(draft.cannotLinkRules).filter(
    (rule) => rule.kind === "conflicting_property" && rulePath(rule),
  );
  const partitions = propertyRules
    .filter((rule) => rule.blocking === true)
    .map(rulePath);
  const cannotLinks = recordArray(draft.cannotLinkRules)
    .filter((rule) => rule.kind !== "conflicting_property" || rule.blocking !== true)
    .map((rule) =>
      rule.kind === "conflicting_property"
        ? rulePath(rule)
        : String(rule.kind ?? "Configured constraint").replaceAll("_", " "),
    )
    .filter(Boolean);
  const normalizations = propertyRules.map((rule) =>
    `${rulePath(rule)}: ${String(rule.normalization ?? "text").replaceAll("_", " ")}`,
  );
  const blockingRules = stringArray(contract?.splink_blocking_config?.blocking_rules)
    .map((rule) => rule.replaceAll("_", " "));
  const rulesError = constraintError(draft.cannotLinkRules);
  const canContinue = !rulesError && (step !== 0 || scopeComplete(scope)) && (
    step !== 2 ||
    (!methodUnavailable(draft.scoringMethod, options, binaryFormulaSupported, crossProjectReason) &&
      (draft.scoringMethod !== "fellegi_sunter" || draft.comparisonFields.length > 0) &&
      (draft.scoringMethod !== "configured_model" || Boolean(draft.configuredModelId))));

  function chooseMethod(method: ResolutionScoringMethod) {
    const model = options?.configured_models[0];
    setDraft((current) => ({
      ...current,
      scoringMethod: method,
      strategy: method === "deterministic" ? "deterministic_only" : "probabilistic_auto",
      resolutionProfile:
        method === "deterministic"
          ? "structured_deterministic"
          : method === "configured_model"
            ? "hybrid_semantic"
            : method === "codex"
              ? "agentic_comprehensive"
              : "structured_probabilistic",
      configuredModelId: method === "configured_model" ? model?.id ?? "" : "",
      configuredServedModelId:
        method === "configured_model" ? model?.served_model_id ?? "" : "",
      configuredModelVersionId:
        method === "configured_model" ? model?.model_version_id ?? "" : "",
      configuredDeploymentId:
        method === "configured_model" ? model?.deployment_id ?? "" : "",
      configuredModelCardId:
        method === "configured_model" ? model?.model_card_id ?? "" : "",
      configuredModelRenderVersion:
        method === "configured_model" ? model?.render_version ?? 1 : 1,
      comparisonFields:
        method === "fellegi_sunter" && current.comparisonFields.length === 0
          ? [comparisonChoices[0]]
          : current.comparisonFields,
    }));
  }

  async function submit() {
    setSaving(true);
    setError(null);
    try {
      if (rulesError) throw new Error(rulesError);
      const saved = await saveResolutionContract({
        projectId,
        entityTypeName,
        contract,
        draft,
      });
      if (mode === "run") await startResolutionRun(projectId, saved.id, crossProject);
      toast.success(
        mode === "run"
          ? `${entityTypeLabel} resolution queued`
          : `${entityTypeLabel} resolution setup saved as v${saved.version}`,
      );
      onComplete(saved);
      onOpenChange(false);
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : "Resolution setup failed");
    } finally {
      setSaving(false);
    }
  }

  return (
    <ConfigurationWalkthrough
      open={open}
      onOpenChange={onOpenChange}
      title={mode === "run" ? "New resolution run" : "Edit resolution setup"}
      steps={RESOLUTION_SETUP_STEPS}
      step={step}
      busy={saving}
      error={error}
      canContinue={canContinue}
      onBack={() => setStep((current) => current - 1)}
      onContinue={() => setStep((current) => current + 1)}
      onSubmit={() => void submit()}
      submitLabel={mode === "run" ? "Save and start run" : "Save setup"}
    >
          {step === 0 ? (
            <ResolutionRunScope mode={mode} projectId={projectId} entityTypeName={entityTypeName} entityTypeLabel={entityTypeLabel} scope={scope} onScopeChange={setScope} />
          ) : null}

          {step === 1 ? (
            <div className="space-y-4">
              <div>
                <h3 className="text-base font-semibold">Which rules run before scoring?</h3>
                <p className="mt-1 text-sm text-muted-foreground">These rules can prove a match, prevent one, standardize values, or limit which records are compared.</p>
              </div>
              <ResolutionIdentifierFields
                options={identifierChoices}
                hardIdentifiers={draft.hardIdentifiers}
                weakIdentifiers={draft.weakIdentifiers}
                onHardIdentifiersChange={(hardIdentifiers) =>
                  setDraft((current) => ({ ...current, hardIdentifiers }))
                }
                onWeakIdentifiersChange={(weakIdentifiers) =>
                  setDraft((current) => ({ ...current, weakIdentifiers }))
                }
              />
              {rulesError && <p role="alert" className="text-xs text-destructive">{rulesError}</p>}
              <ResolutionConstraints rules={draft.cannotLinkRules} propertyNames={propertyNames} onChange={(cannotLinkRules) => setDraft(current => ({ ...current, cannotLinkRules }))} />
              <dl className="divide-y divide-border border border-border text-sm">
                <RuleFamilyRow label="Automatically match" value={compactList(draft.hardIdentifiers, "No exact identifiers selected")} detail={compactList(compositeKeys, "No composite keys configured")} />
                <RuleFamilyRow label="Saved name decisions" value="Apply every approved decision for this entity type" detail="Manage individual sets in the Name decisions workbench" />
                <RuleFamilyRow label="Normalize before matching" value={compactList(normalizations, "Default identifier and name normalization")} detail="Normalization is applied before equality and conflict checks" />
                <RuleFamilyRow label="Must agree" value={compactList(partitions, "No required-equality partitions configured")} detail="Records with conflicting values are excluded from the same candidate block" />
                <RuleFamilyRow label="Never match" value={compactList(cannotLinks, "No additional cannot-link rules configured")} detail="Conflicting records cannot be merged, regardless of score" />
                <RuleFamilyRow label="Limit comparisons" value={compactList(blockingRules, "Default exact-name and identifier blocking")} detail="Only candidates admitted by these blocking lanes reach the scorer" />
              </dl>
            </div>
          ) : null}

          {step === 2 ? (
            <div className="space-y-4">
              <div>
                <h3 className="text-base font-semibold">How should Lodge decide a match?</h3>
                <p className="mt-1 text-sm text-muted-foreground">These are the actual scoring paths available to the resolver.</p>
              </div>
              <div className="divide-y divide-border border border-border">
                {(Object.keys(METHOD_COPY) as ResolutionScoringMethod[]).map((method) => {
                  const unavailable = methodUnavailable(method, options, binaryFormulaSupported, crossProjectReason);
                  return (
                    <label key={method} className={`flex gap-3 p-3 ${unavailable ? "cursor-not-allowed opacity-55" : "cursor-pointer hover:bg-muted/40"}`}>
                      <input type="radio" name="scoring-method" className="mt-1" disabled={Boolean(unavailable)} checked={draft.scoringMethod === method} onChange={() => chooseMethod(method)} />
                      <span className="min-w-0">
                        <span className="block text-sm font-medium">{METHOD_COPY[method].label}</span>
                        <span className="block text-xs text-muted-foreground">{unavailable ?? METHOD_COPY[method].description}</span>
                      </span>
                    </label>
                  );
                })}
              </div>
              {draft.scoringMethod === "configured_model" ? (
                <ResolutionModelSelection draft={draft} setDraft={setDraft} models={options?.configured_models ?? []} />
              ) : null}
              {draft.scoringMethod === "fellegi_sunter" ? (
                <fieldset>
                  <legend className="text-xs font-medium">Fields compared by the formula</legend>
                  <div className="mt-2 grid grid-cols-2 gap-1 border border-border p-2 sm:grid-cols-3">
                    {comparisonChoices.map((field) => <label key={field} className="flex min-w-0 items-center gap-2 px-1 py-1 text-xs"><input type="checkbox" checked={draft.comparisonFields.includes(field)} onChange={(event) => setDraft((current) => ({ ...current, comparisonFields: event.target.checked ? [...current.comparisonFields, field] : current.comparisonFields.filter((item) => item !== field) }))} /><span className="truncate">{field}</span></label>)}
                  </div>
                </fieldset>
              ) : null}
            </div>
          ) : null}

          {step === 3 ? (
            <div className="space-y-5">
              <div>
                <h3 className="text-base font-semibold">What happens after scoring?</h3>
                <p className="mt-1 text-sm text-muted-foreground">Set the automatic decision boundary and route uncertain candidates.</p>
              </div>
              <div className="grid gap-4 sm:grid-cols-3">
                <label className="text-xs font-medium">Automatic decision threshold<Input aria-label="Automatic decision threshold" type="number" min={0.5} max={1} step={0.01} className="mt-1 h-9 text-sm" value={draft.autoApplyConfidence} onChange={(event) => setDraft((current) => ({ ...current, autoApplyConfidence: Math.min(1, Math.max(0.5, Number(event.target.value) || 0.5)) }))} /></label>
                <label className="text-xs font-medium">Uncertain cases<select aria-label="Uncertain case review" className="mt-1 h-9 w-full border border-border bg-background px-2 text-sm" value={draft.reviewMode} onChange={(event) => setDraft((current) => ({ ...current, reviewMode: event.target.value === "llm" ? "llm" : "manual" }))}><option value="manual">Send to manual review</option><option value="llm">Codex, then manual review</option></select></label>
                <label className="text-xs font-medium"><ConfigurationFieldLabel label="QA sample" help="The number of automatic decisions Lodge randomly sets aside for quality review. It audits the run without changing which records are compared or resolved." /><Input aria-label="QA sample size" type="number" min={0} max={10000} className="mt-1 h-9 text-sm" value={draft.qaSampleSize} onChange={(event) => setDraft((current) => ({ ...current, qaSampleSize: Math.min(10000, Math.max(0, Number(event.target.value) || 0)) }))} /></label>
              </div>
            </div>
          ) : null}

          {step === 4 ? (
            <div className="space-y-4">
              <div>
                <h3 className="text-base font-semibold">Review the exact setup</h3>
                <p className="mt-1 text-sm text-muted-foreground">This will be saved as a versioned contract and remain editable in the workbench.</p>
              </div>
              <dl className="divide-y divide-border border border-border text-sm">
                <SummaryRow label="Scope" value={crossProject ? t(CROSS_PROJECT_TEXT.matchOtherWith, { project: scope.targetProjectName, link: scope.linkLabel }) : `Every ${entityTypeLabel} in this project`} />
                <SummaryRow label="Matching" value={draft.scoringMethod === "configured_model" ? `${METHOD_COPY[draft.scoringMethod].label}: ${selectedModel?.display_name ?? draft.configuredModelId}` : METHOD_COPY[draft.scoringMethod].label} />
                <SummaryRow label="Exact evidence" value={draft.hardIdentifiers.join(", ") || "No exact identifiers selected"} />
                <SummaryRow label="Supporting evidence" value={draft.weakIdentifiers.join(", ") || "No supporting identifiers selected"} />
                <SummaryRow label="Composite keys" value={compactList(compositeKeys, "None configured")} />
                <SummaryRow label="Required agreement" value={compactList(partitions, "None configured")} />
                <SummaryRow label="Cannot-link rules" value={compactList(cannotLinks, "None configured")} />
                <SummaryRow label="Candidate blocking" value={compactList(blockingRules, "Default exact-name and identifier blocking")} />
                <SummaryRow label="Automatic decisions" value={`At or above ${draft.autoApplyConfidence.toFixed(2)}`} />
                <SummaryRow label="Uncertain cases" value={draft.reviewMode === "llm" ? "Codex, then manual review" : "Manual review"} />
                <SummaryRow label="Name decisions" value="Apply all saved decisions for this entity type" />
              </dl>
              {draft.scoringMethod === "configured_model" ? <ModelStartupNotice m3 /> : null}
              {mode === "run" ? <p className="text-xs text-muted-foreground">{crossProject ? t(CROSS_PROJECT_TEXT.startLinks) : "Starting the run may automatically merge candidates that meet this contract."}</p> : null}
            </div>
          ) : null}

    </ConfigurationWalkthrough>
  );
}

export function ResolutionIdentifierFields({
  options,
  hardIdentifiers,
  weakIdentifiers,
  onHardIdentifiersChange,
  onWeakIdentifiersChange,
}: {
  options: MultiSelectOption[];
  hardIdentifiers: string[];
  weakIdentifiers: string[];
  onHardIdentifiersChange: (values: string[]) => void;
  onWeakIdentifiersChange: (values: string[]) => void;
}) {
  return (
    <div className="grid gap-4 sm:grid-cols-2">
      <label className="grid gap-1.5 text-xs font-medium">
        <ConfigurationFieldLabel
          label="Exact identifiers"
          help="A shared value proves identity by itself and may authorize an automatic match. Use only stable, unique IDs such as an official team ID or canonical URI."
        />
        <MultiSelectPopover
          options={options}
          selected={hardIdentifiers}
          onChange={onHardIdentifiersChange}
          allLabel="Choose exact identifiers"
          emptyMessage="No properties are declared for this entity type"
          ariaLabel="Select exact identifier properties"
          triggerClassName="h-9 w-full"
        />
      </label>
      <label className="grid gap-1.5 text-xs font-medium">
        <ConfigurationFieldLabel
          label="Supporting identifiers"
          help="A shared value helps find or score candidates but can never prove identity by itself. Use potentially reused values such as abbreviations, school names, or conference."
        />
        <MultiSelectPopover
          options={options}
          selected={weakIdentifiers}
          onChange={onWeakIdentifiersChange}
          allLabel="Choose supporting identifiers"
          emptyMessage="No properties are declared for this entity type"
          ariaLabel="Select supporting identifier properties"
          triggerClassName="h-9 w-full"
        />
      </label>
    </div>
  );
}


function SummaryRow({ label, value }: { label: string; value: string }) {
  return <div className="grid grid-cols-[9rem_minmax(0,1fr)] gap-3 px-3 py-2.5"><dt className="text-xs text-muted-foreground">{label}</dt><dd className="min-w-0 break-words font-medium">{value}</dd></div>;
}

function RuleFamilyRow({ label, value, detail }: { label: string; value: string; detail: string }) {
  return <div className="grid gap-1 px-3 py-2.5 sm:grid-cols-[9rem_minmax(0,1fr)] sm:gap-3"><dt className="text-xs font-medium">{label}</dt><dd className="min-w-0"><span className="block break-words text-xs font-medium">{value}</span><span className="mt-0.5 block text-xs text-muted-foreground">{detail}</span></dd></div>;
}
