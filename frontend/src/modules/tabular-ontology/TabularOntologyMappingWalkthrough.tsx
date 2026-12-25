import { IconBrain, IconLoader2, IconSparkles } from "@tabler/icons-react";

import { Button } from "@/components/ui/button";
import { ConfigurationWalkthrough } from "@/components/workbench/ConfigurationWalkthrough";
import { useI18n } from "@/lib/i18n";
import type { TabularOntologyMapping, TabularOntologyProposal } from "./api";
import type { TabularMappingDraft } from "./mappingDraft";
import type { RelationshipTargetContext } from "./foreignRelationshipTargets";
import { TabularOntologyMappingEditor } from "./TabularOntologyMappingEditor";

const EDITOR_STEP_CLASSES = [
  "[&>div>section]:hidden [&>div>section:nth-of-type(1)]:block",
  "[&>div>section]:hidden [&>div>section:nth-of-type(2)]:block",
  "[&>div>section]:hidden [&>div>section:nth-of-type(3)]:block",
  "[&>div>section]:hidden [&>div>section:nth-of-type(4)]:block",
  "[&>div>section]:hidden [&>div>section:nth-of-type(5)]:block",
] as const;

export function TabularOntologyMappingWalkthrough({
  open,
  step,
  tableId,
  datatableName,
  draft,
  availableColumns,
  candidateTargetMappings,
  relationshipTargets,
  aiProposal,
  aiWarnings,
  canActivate,
  busy,
  error,
  onOpenChange,
  onStepChange,
  onDraftChange,
  onFillWithAI,
  onActivate,
}: {
  open: boolean;
  step: number;
  tableId: string;
  datatableName: string;
  draft: TabularMappingDraft;
  availableColumns: string[];
  candidateTargetMappings: TabularOntologyMapping[];
  relationshipTargets: RelationshipTargetContext;
  aiProposal: TabularOntologyProposal | null;
  aiWarnings: string[];
  canActivate: boolean;
  busy: "ai" | "activate" | "materialize" | null;
  error: string | null;
  onOpenChange: (open: boolean) => void;
  onStepChange: (step: number) => void;
  onDraftChange: (draft: TabularMappingDraft) => void;
  onFillWithAI: () => void;
  onActivate: () => void;
}) {
  const { t: i18nT } = useI18n();
  const steps = [
    i18nT("Name the entity"),
    i18nT("Pick identity"),
    i18nT("Choose labels and properties"),
    i18nT("Choose survivorship"),
    i18nT("Add relationships"),
    i18nT("Review before activating"),
  ];
  const identityReady = draft.identity_columns.length > 0;
  const canContinue =
    step === 0
      ? Boolean(draft.entity_type.trim() && draft.display_name.trim())
      : step === 1
        ? identityReady
        : step === steps.length - 1
          ? canActivate
          : true;

  return (
    <ConfigurationWalkthrough
      open={open}
      onOpenChange={onOpenChange}
      title={i18nT("Tabular ontology mapping")}
      steps={steps}
      step={step}
      busy={busy === "activate"}
      error={error}
      canContinue={canContinue}
      onBack={() => onStepChange(step - 1)}
      onContinue={() => onStepChange(step + 1)}
      onSubmit={onActivate}
      submitLabel={i18nT("Activate mapping")}
      submitIcon={<IconBrain className="h-4 w-4" />}
      submitTestId="activate-tabular-ontology-mapping"
      className="sm:max-w-4xl"
    >
      {step < 5 ? (
        <div className="space-y-3">
          {step === 0 ? (
            <div className="flex justify-end">
              <Button
                type="button"
                variant="outline"
                size="sm"
                onClick={onFillWithAI}
                disabled={busy !== null}
                data-testid="ai-generate-tabular-ontology-mapping"
              >
                {busy === "ai" ? (
                  <IconLoader2 className="h-4 w-4 animate-spin" />
                ) : (
                  <IconSparkles className="h-4 w-4" />
                )}
                {busy === "ai" ? i18nT("Asking AI...") : i18nT("Fill with AI")}
              </Button>
            </div>
          ) : null}
          <div className={EDITOR_STEP_CLASSES[step]}>
            <TabularOntologyMappingEditor
              tableId={tableId}
              datatableName={datatableName}
              draft={draft}
              availableColumns={availableColumns}
              candidateTargetMappings={candidateTargetMappings}
              relationshipTargets={relationshipTargets}
              disabled={busy !== null}
              onChange={onDraftChange}
            />
          </div>
          {aiProposal ? (
            <p className="text-xs font-medium text-primary">
              {i18nT("AI-filled draft")}
            </p>
          ) : null}
          {aiWarnings.length > 0 ? (
            <ul className="space-y-1 text-xs text-amber-800 dark:text-amber-200">
              {aiWarnings.map((warning, index) => (
                <li key={`${warning}-${index}`}>- {warning}</li>
              ))}
            </ul>
          ) : null}
        </div>
      ) : (
        <div className="space-y-4">
          <div>
            <h3 className="text-base font-semibold">
              {i18nT("Review the mapping")}
            </h3>
            <p className="mt-1 text-sm text-muted-foreground">
              {i18nT(
                "Activation saves a versioned mapping. Materialization remains a separate, monitored run.",
              )}
            </p>
          </div>
          <dl className="divide-y divide-border border border-border text-sm">
            <ReviewRow
              label={i18nT("Entity type")}
              value={draft.display_name || draft.entity_type}
            />
            <ReviewRow
              label={i18nT("Identity")}
              value={draft.identity_columns.join(", ")}
            />
            {draft.identifier_claims.length > 0 && (
              <ReviewRow
                label={i18nT("Known IDs")}
                value={draft.identifier_claims
                  .map((claim) =>
                    i18nT("{column} as {namespace}", {
                      column: claim.column,
                      namespace: claim.namespace,
                    }),
                  )
                  .join(", ")}
              />
            )}
            {draft.row_filter.length > 0 && (
              <ReviewRow
                label={i18nT("Rows used")}
                value={draft.row_filter
                  .filter((entry) => entry.column)
                  .map((entry) => `${entry.column} = ${entry.value}`)
                  .join(", ")}
              />
            )}
            {draft.aggregation === "time_series" && (
              <ReviewRow
                label={i18nT("Series")}
                value={draft.time_series_properties
                  .map((entry) => `${entry.property} (${entry.shadow})`)
                  .join(", ")}
              />
            )}
            <ReviewRow
              label={i18nT("Source evidence")}
              value={
                draft.preserved.property_provenance_mode == null
                  ? i18nT("Automatic")
                  : draft.preserved.property_provenance_mode === "row"
                    ? i18nT("Use source rows")
                    : draft.preserved.property_provenance_mode === "property"
                      ? i18nT("Record each property")
                      : i18nT("Other saved setting")
              }
            />
            <ReviewRow
              label={i18nT("Properties")}
              value={String(draft.property_mappings.length)}
            />
            <ReviewRow
              label={i18nT("Relationships")}
              value={String(draft.relationship_mappings.length)}
            />
            <ReviewRow label={i18nT("Source table")} value={datatableName} />
          </dl>
          <p
            className="rounded-md border border-border bg-muted/40 p-3 text-xs text-muted-foreground"
            data-testid="mapping-access-note"
          >
            {i18nT(
              "If this table decides who can see what, Lodge keeps trusting it after your change when you manage access for this project. If you do not, the records it decides stay hidden until a project admin confirms the change on the project's Home page.",
            )}
          </p>
        </div>
      )}
    </ConfigurationWalkthrough>
  );
}

function ReviewRow({ label, value }: { label: string; value: string }) {
  return (
    <div className="grid grid-cols-[8rem_minmax(0,1fr)] gap-3 px-3 py-2.5">
      <dt className="text-xs text-muted-foreground">{label}</dt>
      <dd className="min-w-0 break-words font-medium">{value || "—"}</dd>
    </div>
  );
}
