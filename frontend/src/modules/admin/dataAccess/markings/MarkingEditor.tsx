import { useState } from "react";
import { ConfigurationWalkthrough } from "@/components/workbench/ConfigurationWalkthrough";
import { defineSourceText as i18nT } from "@/lib/i18n";
import { accessRequest, messageOf, type AccessContext } from "../api";
import { keyPath, type Marking, type Operation } from "./api";
import { Operations } from "./Operations";
import { operationName, operations } from "./api";
import { Field, fieldClass } from "@/components/ui/field";

export function MarkingEditor({
  context,
  marking,
  onClose,
  onSaved,
}: {
  context: AccessContext;
  marking?: Marking;
  onClose: () => void;
  onSaved: (key: Marking) => void;
}) {
  const [step, setStep] = useState(0);
  const [name, setName] = useState(marking?.name || "");
  const [value, setValue] = useState(marking?.value || "");
  const [sealed, setSealed] = useState(marking?.sealed || false);
  const [selectedOperations, setOperations] = useState<Operation[]>(
    marking?.default_operations || operations,
  );
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const save = async () => {
    setBusy(true);
    setError("");
    try {
      const result = await accessRequest<Marking>(
        context,
        marking ? keyPath(marking.id) : "/markings",
        marking ? "PATCH" : "POST",
        {
          name: name.trim(),
          default_operations:
            selectedOperations.length || marking?.default_operations.length
              ? selectedOperations
              : undefined,
          ...(marking ? {} : { value: value.trim(), sealed }),
        },
      );
      onSaved(result);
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
      title={marking ? i18nT("Edit marking") : i18nT("New marking")}
      steps={[i18nT("Name"), i18nT("Protection"), i18nT("Review")]}
      step={step}
      onBack={() => setStep((v) => v - 1)}
      onContinue={() => setStep((v) => v + 1)}
      onSubmit={() => void save()}
      busy={busy}
      error={error}
      canContinue={
        step === 0
          ? !!name.trim() && !!value.trim()
          : selectedOperations.length > 0 ||
            (!!marking && marking.default_operations.length === 0)
      }
    >
      {step === 0 && (
        <div className="flex flex-col gap-4">
          <Field
            label={i18nT("Name")}
            help={i18nT(
              "What people see, like Confidential or Medical records.",
            )}
          >
            <input
              autoFocus
              className={fieldClass}
              value={name}
              onChange={(e) => setName(e.target.value)}
              maxLength={200}
            />
          </Field>
          <Field
            label={i18nT("Code")}
            help={
              marking
                ? i18nT("The code cannot change after the marking is created.")
                : i18nT(
                    "A short unique code, like pii. It cannot be changed later.",
                  )
            }
          >
            <input
              className={fieldClass}
              value={value}
              onChange={(e) => setValue(e.target.value)}
              disabled={!!marking}
              maxLength={64}
            />
          </Field>
        </div>
      )}
      {step === 1 && (
        <div className="flex flex-col gap-4">
          <Operations value={selectedOperations} onChange={setOperations} />
          <label className="flex items-start gap-2 text-meta">
            <input
              className="mt-0.5"
              type="checkbox"
              checked={sealed}
              onChange={(e) => setSealed(e.target.checked)}
              disabled={!!marking}
            />
            <span>
              {i18nT("Require two people to remove sealed protection")}
              <span className="block text-caption text-muted-foreground">
                {i18nT(
                  "Removing this marking from a record then needs two independent approvals.",
                )}
              </span>
            </span>
          </label>
          {!!marking && (
            <p className="text-xs text-muted-foreground">
              {i18nT("Operation defaults apply to future manual assignments.")}
            </p>
          )}
        </div>
      )}
      {step === 2 && (
        <dl className="grid gap-3 text-sm">
          <div>
            <dt className="text-muted-foreground">{i18nT("Marking")}</dt>
            <dd>
              {name} · {value}
            </dd>
          </div>
          <div>
            <dt className="text-muted-foreground">
              {i18nT("Requires clearance for")}
            </dt>
            <dd>
              {selectedOperations.length
                ? selectedOperations.map(operationName).join(" · ")
                : i18nT("No content restrictions")}
            </dd>
          </div>
          <div>
            <dt className="text-muted-foreground">{i18nT("Removal")}</dt>
            <dd>
              {sealed
                ? i18nT("Two independent approvals")
                : i18nT("Authorized operator")}
            </dd>
          </div>
        </dl>
      )}
    </ConfigurationWalkthrough>
  );
}
