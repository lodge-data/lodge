import { Button } from "@/components/ui/button";
import type { TransformSummary } from "@/modules/transforms/api";

import { InspectorSection } from "./Inspector";
import { matchingTransforms } from "./transformInspectorHelpers";
import { defineSourceText, useI18n } from "@/lib/i18n";

interface TransformInspectorConfigureSectionProps {
  operationLabel: string;
  projectTransforms: TransformSummary[];
  shellOperationKind: string | null;
  shellTransformKind: string | null;
  transformDraftId: string;
  saving: boolean;
  creatingCodeTransform: boolean;
  onCreateCodeTransform: () => void;
  onTransformDraftChange: (transformId: string) => void;
  onSaveTransformBinding: () => void;
}

export function TransformInspectorConfigureSection({
  operationLabel,
  projectTransforms,
  shellOperationKind,
  shellTransformKind,
  transformDraftId,
  saving,
  creatingCodeTransform,
  onCreateCodeTransform,
  onTransformDraftChange,
  onSaveTransformBinding,
}: TransformInspectorConfigureSectionProps) {
  const { t: i18nT, rich: i18nRich } = useI18n();
  const matching = matchingTransforms(
    projectTransforms,
    shellOperationKind,
    shellTransformKind,
  );

  return (
    <InspectorSection label={defineSourceText("Configure {value0}", { value0: operationLabel })}>
      <div className="grid gap-3">
        <div className="rounded-md border border-border bg-muted/20 p-3">
          <div className="text-sm font-medium">{i18nT("Create new")}</div>
          <p className="mt-1 text-xs text-muted-foreground">
            {i18nT(
              "Configure a new {value0} transform for this pipeline node.",
              { value0: operationLabel },
            )}
          </p>
          {shellTransformKind ? (
            <Button
              type="button"
              size="sm"
              variant="outline"
              onClick={onCreateCodeTransform}
              disabled={saving || creatingCodeTransform}
              className="mt-3"
            >
              {creatingCodeTransform
                ? i18nT("Creating...")
                : i18nT("Create new {value0}", { value0: operationLabel })}
            </Button>
          ) : null}
        </div>

        <div className="rounded-md border border-border bg-muted/20 p-3">
          <div className="text-sm font-medium">{i18nT("Copy existing")}</div>
          <p className="mt-1 text-xs text-muted-foreground">
            {i18nT(
              "Create a node-owned copy of an active {value0} transform. The original stays unchanged when this pipeline node is edited.",
              { value0: operationLabel },
            )}
          </p>
          {matching.length === 0 ? (
            <p className="mt-3 rounded border border-dashed border-border bg-background px-3 py-2 text-xs text-muted-foreground">
              {i18nRich("No active {value0} transforms are available.", {
                value0: shellOperationKind ? `${operationLabel} ` : "",
              })}
            </p>
          ) : (
            <div className="mt-3 flex gap-2">
              <select
                className="border-input bg-background min-w-0 flex-1 rounded-md border px-3 py-2 text-sm"
                value={transformDraftId}
                onChange={(event) => onTransformDraftChange(event.target.value)}
                disabled={saving}
              >
                {matching.map((candidate) => (
                  <option key={candidate.id} value={candidate.id}>
                    {candidate.display_name}
                  </option>
                ))}
              </select>
              <Button
                size="sm"
                onClick={onSaveTransformBinding}
                disabled={!transformDraftId || saving}
              >
                {saving ? i18nT("Copying...") : i18nT("Copy into node")}
              </Button>
            </div>
          )}
        </div>
      </div>
    </InspectorSection>
  );
}
