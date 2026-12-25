import { defineSourceText as i18nT } from "@/lib/i18n";
import { useEffect, useMemo, useState, type ReactNode } from "react";
import { Button } from "@/components/ui/button";
import { Field, fieldClass } from "@/components/ui/field";
import { Pill } from "@/components/ui/pill";
import { ConfigurationWalkthrough } from "@/components/workbench/ConfigurationWalkthrough";
import { messageOf } from "./api";
import {
  chooseProblem,
  listTenantDimensions,
  mergeCandidates,
  nameProblem,
  resultLines,
  reviewLines,
  unifyDimensions,
  type TenantDimension,
  type UnifyResult,
} from "./vocabulary";

const rowClass =
  "flex cursor-pointer items-start gap-2 border-b px-3 py-2 text-sm last:border-b-0 hover:bg-surface-hover";

function Group({ label, children }: { label: string; children: ReactNode }) {
  return (
    <div role="group" aria-label={label} className="flex flex-col gap-1.5">
      <span className="text-label font-medium text-foreground">{label}</span>
      {children}
    </div>
  );
}

function DimensionRow({
  dimension,
  control,
}: {
  dimension: TenantDimension;
  control: ReactNode;
}) {
  return (
    <label className={rowClass}>
      {control}
      <span className="min-w-0 flex-1">
        <span className="flex flex-wrap items-center gap-2">
          <span className="font-medium">{dimension.name}</span>
          <code className="text-caption text-muted-foreground">
            {dimension.key}
          </code>
          {dimension.sealed_key_count > 0 && (
            <Pill tone="warn">{i18nT("Has sealed labels")}</Pill>
          )}
        </span>
        <span className="block text-xs text-muted-foreground">
          {dimension.projects
            .map((p) =>
              p.key === dimension.key
                ? p.project_name
                : i18nT("{project} (as {key})", {
                    project: p.project_name,
                    key: p.key,
                  }),
            )
            .join(", ")}
        </span>
      </span>
    </label>
  );
}

/** Combines dimensions of several projects into one dimension shared by the organization. */
export function CombineDimensionsWalkthrough({
  tenantId,
  onClose,
  onCombined,
}: {
  tenantId: string | null;
  onClose: () => void;
  onCombined: () => void;
}) {
  const [step, setStep] = useState(0);
  const [all, setAll] = useState<TenantDimension[] | null>(null);
  const [survivorId, setSurvivorId] = useState("");
  const [mergedIds, setMergedIds] = useState<string[]>([]);
  const [name, setName] = useState("");
  const [key, setKey] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [result, setResult] = useState<UnifyResult | null>(null);

  useEffect(() => {
    let live = true;
    listTenantDimensions(tenantId)
      .then((data) => live && setAll(data.dimensions))
      .catch((e) => live && setError(messageOf(e)));
    return () => {
      live = false;
    };
  }, [tenantId]);

  const survivor = all?.find((item) => item.id === survivorId);
  const candidates = useMemo(
    () => mergeCandidates(all ?? [], survivor),
    [all, survivor],
  );
  const merged = candidates.filter((item) => mergedIds.includes(item.id));
  const problem =
    step === 0 ? chooseProblem(survivor, merged) : step === 1 ? nameProblem(name, key) : null;

  const keep = (id: string) => {
    const next = all?.find((item) => item.id === id);
    setSurvivorId(id);
    setMergedIds([]);
    setName(next?.name ?? "");
    setKey(next?.key ?? "");
  };
  const toggle = (id: string) =>
    setMergedIds((current) =>
      current.includes(id)
        ? current.filter((item) => item !== id)
        : [...current, id],
    );
  const submit = async () => {
    if (!survivor) return;
    setBusy(true);
    setError("");
    try {
      setResult(
        await unifyDimensions(tenantId, {
          survivor_id: survivor.id,
          merged_ids: merged.map((item) => item.id),
          key: key.trim(),
          name: name.trim(),
        }),
      );
      onCombined();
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
      title={i18nT("Combine dimensions")}
      steps={[i18nT("Choose"), i18nT("Name"), i18nT("Review")]}
      step={result ? 2 : step}
      busy={busy}
      error={error}
      canContinue={problem === null}
      showFooter={!result}
      onBack={() => {
        setError("");
        setStep((value) => value - 1);
      }}
      onContinue={() => {
        setError("");
        setStep((value) => value + 1);
      }}
      onSubmit={() => void submit()}
      submitLabel={i18nT("Combine dimensions")}
      submitTestId="combine-dimensions-submit"
    >
      {result ? (
        <div className="space-y-3 text-sm" data-testid="combine-dimensions-result">
          <p className="font-medium">
            {i18nT("The dimensions are now combined as {name}.", {
              name: name.trim(),
            })}
          </p>
          <ul className="list-disc space-y-1 pl-5">
            {resultLines(result.counts).map((line) => (
              <li key={line}>{line}</li>
            ))}
          </ul>
          <Button size="sm" onClick={onClose}>
            {i18nT("Done")}
          </Button>
        </div>
      ) : step === 0 ? (
        <div className="space-y-4 text-sm" data-testid="combine-dimensions-choose">
          <p>
            {i18nT(
              "Pick the dimension to keep, then the dimensions of other projects that mean the same thing. Only dimensions of the same type can be combined.",
            )}
          </p>
          {all === null ? (
            <p className="text-xs text-muted-foreground">
              {error ? "" : i18nT("Loading dimensions")}
            </p>
          ) : (
            <>
              <Group label={i18nT("Dimension to keep")}>
                <div className="max-h-64 overflow-y-auto rounded-md border">
                  {all.length === 0 && (
                    <p className="px-3 py-2 text-xs text-muted-foreground">
                      {i18nT("There are no dimensions to combine.")}
                    </p>
                  )}
                  {all.map((item) => (
                    <DimensionRow
                      key={item.id}
                      dimension={item}
                      control={
                        <input
                          type="radio"
                          name="survivor"
                          className="mt-1"
                          checked={survivorId === item.id}
                          onChange={() => keep(item.id)}
                          aria-label={item.name}
                        />
                      }
                    />
                  ))}
                </div>
              </Group>
              {survivor && (
                <Group label={i18nT("Dimensions to combine into it")}>
                  <div className="max-h-64 overflow-y-auto rounded-md border">
                    {candidates.length === 0 && (
                      <p className="px-3 py-2 text-xs text-muted-foreground">
                        {i18nT(
                          "No other dimension has the same type and case rule.",
                        )}
                      </p>
                    )}
                    {candidates.map((item) => (
                      <DimensionRow
                        key={item.id}
                        dimension={item}
                        control={
                          <input
                            type="checkbox"
                            className="mt-1"
                            checked={mergedIds.includes(item.id)}
                            onChange={() => toggle(item.id)}
                            aria-label={item.name}
                          />
                        }
                      />
                    ))}
                  </div>
                </Group>
              )}
            </>
          )}
          {survivorId && problem && (
            <p className="text-xs text-destructive">{problem}</p>
          )}
        </div>
      ) : step === 1 ? (
        <div className="space-y-4 text-sm" data-testid="combine-dimensions-name">
          <p>
            {i18nT(
              "Name the combined dimension. Its key is how rules and records refer to it across the whole organization.",
            )}
          </p>
          <Field label={i18nT("Name")}>
            <input
              className={fieldClass}
              value={name}
              onChange={(e) => setName(e.target.value)}
              maxLength={200}
              autoFocus
            />
          </Field>
          <Field
            label={i18nT("Key")}
            help={i18nT(
              "Used in rules and keys, for example department. It is shared by every project.",
            )}
          >
            <input
              className={`${fieldClass} font-mono`}
              value={key}
              onChange={(e) => setKey(e.target.value)}
              maxLength={64}
            />
          </Field>
          {problem && <p className="text-xs text-destructive">{problem}</p>}
        </div>
      ) : (
        survivor && (
          <div className="space-y-3 text-sm" data-testid="combine-dimensions-review">
            <p className="font-medium">
              {i18nT("Review what will change.")}
            </p>
            <ul className="list-disc space-y-1.5 pl-5">
              {reviewLines(survivor, merged, name, key).map((line) => (
                <li key={line}>{line}</li>
              ))}
            </ul>
          </div>
        )
      )}
    </ConfigurationWalkthrough>
  );
}
