import { defineSourceText as i18nT } from "@/lib/i18n";
import { useState } from "react";
import { Field, fieldClass } from "@/components/ui/field";
import { ConfigurationWalkthrough } from "@/components/workbench/ConfigurationWalkthrough";
import {
  accessRequest,
  messageOf,
  type AccessContext,
  type Dimension,
} from "./api";
import { createNameProblem, MAX_KEY, MAX_NAME } from "./vocabulary";

type Kind = "scope" | "marking";
type Reach = "project" | "organization";

function Choice<T extends string>({
  value,
  current,
  title,
  hint,
  onPick,
}: {
  value: T;
  current: T;
  title: string;
  hint: string;
  onPick: (value: T) => void;
}) {
  return (
    <button
      type="button"
      aria-pressed={current === value}
      onClick={() => onPick(value)}
      className={`rounded-lg border p-3 text-left transition-colors focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring/50 ${
        current === value
          ? "selection-glass"
          : "hover:bg-surface-hover"
      }`}
    >
      <span className="block text-meta font-medium">{title}</span>
      <span className="mt-0.5 block text-xs leading-4 text-muted-foreground">
        {hint}
      </span>
    </button>
  );
}

/** Creates a dimension for this project, private to it or shared by the whole organization. */
export function DimensionCreateWalkthrough({
  context,
  onClose,
  onCreated,
}: {
  context: AccessContext;
  onClose: () => void;
  onCreated: (created: Dimension) => void;
}) {
  const [step, setStep] = useState(0);
  const [name, setName] = useState("");
  const [key, setKey] = useState("");
  const [kind, setKind] = useState<Kind>("scope");
  const [reach, setReach] = useState<Reach>("project");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const problem = step === 0 ? createNameProblem(name, key) : null;
  const submit = async () => {
    setBusy(true);
    setError("");
    try {
      const created = await accessRequest<Dimension>(
        context,
        "/dimensions",
        "POST",
        {
          name: name.trim(),
          key: key.trim(),
          kind,
          tenant_wide: reach === "organization",
        },
      );
      onCreated(created);
      onClose();
    } catch (e) {
      setError(messageOf(e));
    } finally {
      setBusy(false);
    }
  };
  return (
    <ConfigurationWalkthrough
      open
      onOpenChange={(open) => !open && onClose()}
      title={i18nT("New dimension")}
      steps={[i18nT("Name"), i18nT("Type"), i18nT("Reach"), i18nT("Review")]}
      step={step}
      busy={busy}
      error={error}
      canContinue={problem === null}
      onBack={() => setStep((value) => value - 1)}
      onContinue={() => setStep((value) => value + 1)}
      onSubmit={() => void submit()}
      submitLabel={i18nT("Create dimension")}
      submitTestId="create-dimension-submit"
    >
      {step === 0 ? (
        <div className="space-y-4 text-sm">
          <p>
            {i18nT(
              "A dimension is one way your data is divided. Records and people both carry its keys.",
            )}
          </p>
          <Field
            label={i18nT("Name")}
            help={i18nT("Shown to admins, for example Department.")}
          >
            <input
              className={fieldClass}
              value={name}
              onChange={(e) => setName(e.target.value)}
              maxLength={MAX_NAME}
              autoFocus
            />
          </Field>
          <Field
            label={i18nT("Key")}
            help={i18nT(
              "Used in rules and keys, for example department. It cannot change later.",
            )}
          >
            <input
              className={`${fieldClass} font-mono`}
              value={key}
              onChange={(e) => setKey(e.target.value)}
              maxLength={MAX_KEY}
            />
          </Field>
          {problem && name.trim() + key.trim() !== "" && (
            <p className="text-xs text-destructive">{problem}</p>
          )}
        </div>
      ) : step === 1 ? (
        <div className="space-y-3 text-sm">
          <p>{i18nT("How should this dimension work?")}</p>
          <div className="grid gap-2 sm:grid-cols-2">
            <Choice<Kind>
              value="scope"
              current={kind}
              onPick={setKind}
              title={i18nT("Divides data into areas")}
              hint={i18nT(
                "People see records in the areas they hold, like their department or site.",
              )}
            />
            <Choice<Kind>
              value="marking"
              current={kind}
              onPick={setKind}
              title={i18nT("Labels sensitive data")}
              hint={i18nT(
                "People need a clearance for each label on a record, like PII.",
              )}
            />
          </div>
        </div>
      ) : step === 2 ? (
        <div className="space-y-3 text-sm">
          <p>{i18nT("Who can use this dimension?")}</p>
          <div className="grid gap-2 sm:grid-cols-2">
            <Choice<Reach>
              value="project"
              current={reach}
              onPick={setReach}
              title={i18nT("Only this project")}
              hint={i18nT(
                "Other projects can have their own dimension with the same name. Nothing changes for their rules.",
              )}
            />
            <Choice<Reach>
              value="organization"
              current={reach}
              onPick={setReach}
              title={i18nT("Whole organization")}
              hint={i18nT(
                "One dimension with one key that every project shares.",
              )}
            />
          </div>
        </div>
      ) : (
        <dl className="grid grid-cols-[8rem_minmax(0,1fr)] gap-x-3 gap-y-2 text-sm">
          <dt className="text-muted-foreground">{i18nT("Name")}</dt>
          <dd>{name.trim()}</dd>
          <dt className="text-muted-foreground">{i18nT("Key")}</dt>
          <dd className="font-mono">{key.trim()}</dd>
          <dt className="text-muted-foreground">{i18nT("Type")}</dt>
          <dd>
            {kind === "marking"
              ? i18nT("Labels sensitive data")
              : i18nT("Divides data into areas")}
          </dd>
          <dt className="text-muted-foreground">{i18nT("Reach")}</dt>
          <dd>
            {reach === "organization"
              ? i18nT("Whole organization")
              : i18nT("Only this project")}
          </dd>
        </dl>
      )}
    </ConfigurationWalkthrough>
  );
}
