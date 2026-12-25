import { useEditorSession } from "@/hooks/useEditorSession";
import { useState, type ReactNode } from "react";

import {
  ConfigurationFieldLabel,
  ConfigurationWalkthrough,
} from "@/components/workbench/ConfigurationWalkthrough";
import { useI18n } from "@/lib/i18n";
import type { ModelCard, ModelCardWrite } from "./api";

const STEPS = [
  "Set review and risk",
  "Describe approved use",
  "Record risks and safeguards",
  "Assign ownership and review",
] as const;
const fieldClass =
  "h-8 w-full rounded border border-input bg-background px-2 text-sm focus:outline-none focus:ring-2 focus:ring-ring";

function lines(value: string): string[] {
  return value
    .split("\n")
    .map((row) => row.trim())
    .filter(Boolean);
}

function joined(value: string[]): string {
  return value.join("\n");
}

function editableCard(card: ModelCard): ModelCardWrite {
  return {
    model_version_id: card.model_version_id,
    review_status: card.review_status,
    risk_rating: card.risk_rating,
    summary: card.summary,
    intended_uses: card.intended_uses,
    out_of_scope_uses: card.out_of_scope_uses,
    limitations: card.limitations,
    ethical_considerations: card.ethical_considerations,
    owners: card.owners,
    review_notes: card.review_notes,
    tags: card.tags,
    documentation_markdown: card.documentation_markdown,
  };
}

export function ModelCardRevisionDialog({
  card,
  open,
  busy,
  error,
  onOpenChange,
  onSave,
}: {
  card: ModelCard;
  open: boolean;
  busy: boolean;
  error?: string | null;
  onOpenChange: (open: boolean) => void;
  onSave: (draft: ModelCardWrite) => void;
}) {
  const { t: i18nT } = useI18n();
  const [step, setStep] = useState(0);
  const [draft, setDraft] = useState<ModelCardWrite>(() => editableCard(card));
  useEditorSession(open, JSON.stringify([card.project_id, card.model_id, card.model_version_id]), () => {
    setStep(0);
    setDraft(editableCard(card));
  });

  const patch = <K extends keyof ModelCardWrite>(
    key: K,
    value: ModelCardWrite[K],
  ) => setDraft((current) => ({ ...current, [key]: value }));
  const canContinue = step !== 1 || Boolean(draft.summary.trim());

  return (
    <ConfigurationWalkthrough
      open={open}
      onOpenChange={onOpenChange}
      title={i18nT("Revise model card")}
      steps={STEPS}
      step={step}
      busy={busy}
      error={error}
      canContinue={canContinue}
      onBack={() => setStep((current) => current - 1)}
      onContinue={() => setStep((current) => current + 1)}
      onSubmit={() => onSave(draft)}
      submitLabel={i18nT("Save revision")}
    >
      {step === 0 ? (
        <Step
          title={i18nT("What governance state should this revision have?")}
          detail={i18nT(
            "Approval is versioned. Every saved revision freezes its lifecycle evidence.",
          )}
        >
          <div className="grid gap-4 sm:grid-cols-2">
            <label className="grid gap-1 text-xs font-medium">
              <ConfigurationFieldLabel
                label={i18nT("Review status")}
                help={i18nT(
                  "Draft is editable work, In review requests scrutiny, and Approved makes this the governed statement for the selected scope.",
                )}
              />
              <select
                className={fieldClass}
                value={draft.review_status}
                onChange={(event) =>
                  patch(
                    "review_status",
                    event.target.value as ModelCardWrite["review_status"],
                  )
                }
              >
                <option value="draft">{i18nT("Draft")}</option>
                <option value="in_review">{i18nT("In review")}</option>
                <option value="approved">{i18nT("Approved")}</option>
              </select>
            </label>
            <label className="grid gap-1 text-xs font-medium">
              <ConfigurationFieldLabel
                label={i18nT("Risk rating")}
                help={i18nT(
                  "The highest consequence of plausible misuse or model failure, before safeguards.",
                )}
              />
              <select
                className={fieldClass}
                value={draft.risk_rating}
                onChange={(event) =>
                  patch(
                    "risk_rating",
                    event.target.value as ModelCardWrite["risk_rating"],
                  )
                }
              >
                <option value="low">{i18nT("Low")}</option>
                <option value="medium">{i18nT("Medium")}</option>
                <option value="high">{i18nT("High")}</option>
                <option value="critical">{i18nT("Critical")}</option>
              </select>
            </label>
          </div>
        </Step>
      ) : null}
      {step === 1 ? (
        <Step
          title={i18nT("What is this model for?")}
          detail={i18nT(
            "These become the Model Description and Uses sections in the Hugging Face README.",
          )}
        >
          <TextArea
            label={i18nT("Model summary")}
            value={draft.summary}
            onChange={(value) => patch("summary", value)}
          />
          <TextArea
            label={i18nT("Technical documentation (Markdown): how to run it, inputs and outputs, evaluation, failure modes")}
            value={draft.documentation_markdown ?? ""}
            onChange={(value) => patch("documentation_markdown", value || null)}
            tall
          />
          <div className="grid gap-4 sm:grid-cols-2">
            <ListArea
              label={i18nT("Intended uses")}
              value={draft.intended_uses}
              onChange={(value) => patch("intended_uses", value)}
            />
            <ListArea
              label={i18nT("Out-of-scope uses")}
              value={draft.out_of_scope_uses}
              onChange={(value) => patch("out_of_scope_uses", value)}
            />
          </div>
        </Step>
      ) : null}
      {step === 2 ? (
        <Step
          title={i18nT("What can go wrong?")}
          detail={i18nT(
            "Be explicit. These statements travel with the portable model card.",
          )}
        >
          <ListArea
            label={i18nT("Limitations and known failure modes")}
            value={draft.limitations}
            onChange={(value) => patch("limitations", value)}
          />
          <ListArea
            label={i18nT("Responsible-use recommendations")}
            value={draft.ethical_considerations}
            onChange={(value) => patch("ethical_considerations", value)}
          />
        </Step>
      ) : null}
      {step === 3 ? (
        <Step
          title={i18nT("Who owns this revision?")}
          detail={i18nT(
            "Owners and tags make the model discoverable; review notes remain in Lodge governance history.",
          )}
        >
          <div className="grid gap-4 sm:grid-cols-2">
            <ListArea
              label={i18nT("Owners or contacts")}
              value={draft.owners}
              onChange={(value) => patch("owners", value)}
            />
            <ListArea
              label={i18nT("Discovery tags")}
              value={draft.tags}
              onChange={(value) => patch("tags", value)}
            />
          </div>
          <TextArea
            label={i18nT("Review notes")}
            value={draft.review_notes ?? ""}
            onChange={(value) => patch("review_notes", value || null)}
          />
        </Step>
      ) : null}
    </ConfigurationWalkthrough>
  );
}

function Step({
  title,
  detail,
  children,
}: {
  title: string;
  detail: string;
  children: ReactNode;
}) {
  return (
    <div className="grid gap-5">
      <div>
        <h3 className="text-base font-semibold">{title}</h3>
        <p className="mt-1 text-sm text-muted-foreground">{detail}</p>
      </div>
      {children}
    </div>
  );
}

function TextArea({
  label,
  value,
  onChange,
  tall = false,
}: {
  label: string;
  value: string;
  onChange: (value: string) => void;
  tall?: boolean;
}) {
  return (
    <label className="grid gap-1 text-xs font-medium">
      {label}
      <textarea
        className={`${tall ? "min-h-72 font-mono" : "min-h-24"} rounded border bg-background p-2 text-sm`}
        value={value}
        onChange={(event) => onChange(event.target.value)}
      />
    </label>
  );
}

function ListArea({
  label,
  value,
  onChange,
}: {
  label: string;
  value: string[];
  onChange: (value: string[]) => void;
}) {
  const { t: i18nT } = useI18n();
  return (
    <label className="grid gap-1 text-xs font-medium">
      {label}
      <textarea
        className="min-h-28 rounded border bg-background p-2 text-sm"
        value={joined(value)}
        onChange={(event) => onChange(lines(event.target.value))}
        placeholder={i18nT("One item per line")}
      />
    </label>
  );
}
