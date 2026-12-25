import type { LocalizedText } from "@/lib/i18n";
import { useEffect, useRef, useState } from "react";
import { useNavigate } from "react-router-dom";
import * as Dialog from "@radix-ui/react-dialog";
import {
  fetchTransformTemplateDetail,
  fetchTransformTemplates,
  instantiateTemplate,
  type TransformTemplateDetail,
  type TransformTemplateInputSlot,
  type TransformTemplateSummary,
} from "./api";
import {
  fetchProjectWorkspace,
  type AssetDescriptor,
} from "@/modules/workspace/api";
import { defineSourceText, defineText, useI18n } from "@/lib/i18n";
import { CreateDestinationField } from "@/modules/library/CreateDestinationField";
import { useCreateDestination } from "@/modules/library/createDestination";

// Normalize backend category strings to canonical keys before grouping so
// that aliases (e.g. "cleaning" vs "cleanup") don't produce two identically-
// labelled sections with disjoint card sets.
const CATEGORY_CANONICAL: Record<string, string> = {
  cleaning: "cleanup",
};

const CATEGORY_LABELS: Record<string, LocalizedText> = {
  deduplication: defineText("Deduplication"),
  aggregation: defineText("Aggregation"),
  join: defineText("Join"),
  cleanup: defineText("Cleanup"),
  entity_resolution: defineText("Entity Resolution"),
  exploratory: defineText("Exploratory"),
};

const KIND_LABELS: Record<string, LocalizedText> = {
  sql: defineText("SQL"),
  python: defineText("Python"),
};

/** Returns the slots that need a DataTable picked (SQL slots with sql_placeholder). */
function sqlInputSlots(
  template: TransformTemplateDetail,
): TransformTemplateInputSlot[] {
  return template.default_inputs.filter((s) => !!s.sql_placeholder);
}

// ── Browse step ──────────────────────────────────────────────────────────────

function TemplateCard({
  template,
  onUse,
  loading,
  disabled,
}: {
  template: TransformTemplateSummary;
  onUse: () => void;
  loading: boolean;
  disabled: boolean;
}) {
  const { t: i18nT, rich: i18nRich } = useI18n();
  return (
    <div className="flex flex-col gap-3 rounded border bg-card p-4">
      <div className="flex items-start justify-between gap-2">
        <div className="flex flex-col gap-1">
          <span className="font-medium leading-tight">{template.title}</span>
          <div className="flex gap-1.5">
            <span className="rounded bg-secondary px-1.5 py-0.5 text-caption font-medium uppercase">
              {i18nT(KIND_LABELS[template.kind] ?? template.kind)}
            </span>
            {template.default_input_count > 0 && (
              <span className="rounded bg-secondary px-1.5 py-0.5 text-caption text-muted-foreground">
                {i18nRich("{count, plural, one {# input} other {# inputs}}", {
                  count: template.default_input_count,
                })}
              </span>
            )}
          </div>
        </div>
        <button
          onClick={onUse}
          disabled={loading || disabled}
          className="shrink-0 rounded bg-primary px-3 py-1.5 text-xs font-medium text-primary-foreground hover:opacity-90 disabled:opacity-50"
        >
          {loading ? i18nT("Loading…") : i18nT("Use template")}
        </button>
      </div>
      <p className="text-xs leading-relaxed text-muted-foreground">
        {template.description}
      </p>
    </div>
  );
}

// ── Configure step (SQL input binding) ───────────────────────────────────────

function ConfigureInputsStep({
  template,
  datatables,
  onBack,
  onCreate,
  creating,
  createError,
}: {
  template: TransformTemplateDetail;
  datatables: AssetDescriptor[];
  onBack: () => void;
  onCreate: (bindings: Record<string, string>) => void;
  creating: boolean;
  createError: string | null;
}) {
  const { t: i18nT, rich: i18nRich } = useI18n();
  const slots = sqlInputSlots(template);
  const [bindings, setBindings] = useState<Record<string, string>>(() =>
    Object.fromEntries(slots.map((s) => [s.name, ""])),
  );

  const allBound = slots.every((s) => !!bindings[s.name]);

  if (datatables.length === 0) {
    return (
      <div className="flex flex-col gap-4">
        <button
          onClick={onBack}
          className="w-fit text-xs text-muted-foreground hover:underline"
        >
          {i18nT("← Back to templates")}
        </button>
        <div className="rounded border border-amber-500/40 bg-amber-500/10 p-4 text-sm text-amber-800 dark:text-amber-300">
          <p className="font-medium">
            {i18nT("No DataTables in this project")}
          </p>
          <p className="mt-1">
            {i18nRich(
              "SQL templates read from DataTables in the <tag0>{value0}</tag0> as the transform. Upload a CSV via the Tables tab of this project first, then come back here to configure the template inputs.",
              {
                value0: i18nT("same project"),
                tag0: (chunks) => <strong>{chunks}</strong>,
              },
            )}
          </p>
        </div>
        <div className="flex justify-end">
          <button
            onClick={onBack}
            className="rounded border px-3 py-2 text-sm hover:bg-surface-hover"
          >
            {i18nT("Back to templates")}
          </button>
        </div>
      </div>
    );
  }

  return (
    <div className="flex flex-col gap-4">
      <div>
        <button
          onClick={onBack}
          className="text-xs text-muted-foreground hover:underline"
        >
          {i18nT("← Back to templates")}
        </button>
        <h3 className="mt-2 font-semibold">{template.title}</h3>
        <p className="mt-1 text-sm text-muted-foreground">
          {i18nT(
            "Pick a DataTable from this project for each input. The table name will be substituted into the SQL so the transform can run immediately.",
          )}
        </p>
      </div>

      <div className="flex flex-col gap-3">
        {slots.map((slot) => (
          <div key={slot.name} className="flex flex-col gap-1">
            {i18nRich("<tag1> Input: <tag0> {value0} </tag0> </tag1>", {
              value0: slot.name,
              tag0: (chunks) => (
                <code className="rounded bg-secondary px-1 py-0.5 text-xs">
                  {chunks}
                </code>
              ),
              tag1: (chunks) => (
                <label className="text-sm font-medium">{chunks}</label>
              ),
            })}
            <select
              value={bindings[slot.name] ?? ""}
              onChange={(e) =>
                setBindings((prev) => ({
                  ...prev,
                  [slot.name]: e.target.value,
                }))
              }
              className="w-full rounded border bg-background px-3 py-2 text-sm"
            >
              <option value="">{i18nT("— pick a DataTable —")}</option>
              {datatables.map((dt) => (
                <option key={dt.id} value={dt.id}>
                  {dt.name}
                </option>
              ))}
            </select>
          </div>
        ))}
      </div>

      {createError && (
        <div className="rounded border border-destructive/40 bg-destructive/10 p-3 text-sm text-destructive">
          {createError}
        </div>
      )}

      <div className="flex justify-end gap-2">
        <button
          onClick={onBack}
          className="rounded border px-3 py-2 text-sm hover:bg-surface-hover"
        >
          {i18nT("Back")}
        </button>
        <button
          onClick={() => onCreate(bindings)}
          disabled={!allBound || creating || datatables.length === 0}
          className="rounded bg-primary px-4 py-2 text-sm font-medium text-primary-foreground hover:opacity-90 disabled:opacity-50"
        >
          {creating ? i18nT("Creating…") : i18nT("Create transform")}
        </button>
      </div>
    </div>
  );
}

// ── Main browser ──────────────────────────────────────────────────────────────

type BrowserStep =
  | { kind: "browse" }
  | {
      kind: "configure";
      template: TransformTemplateDetail;
      datatables: AssetDescriptor[];
    };

export function TransformTemplateBrowser({
  projectId,
  open,
  onOpenChange,
}: {
  projectId: string;
  open: boolean;
  onOpenChange: (open: boolean) => void;
}) {
  const { t: i18nT } = useI18n();
  const navigate = useNavigate();

  const [templates, setTemplates] = useState<TransformTemplateSummary[] | null>(
    null,
  );
  const [error, setError] = useState<string | null>(null);
  const [step, setStep] = useState<BrowserStep>({ kind: "browse" });
  // loadingTemplateId: which card is in the "loading detail" state
  const [loadingTemplateId, setLoadingTemplateId] = useState<string | null>(
    null,
  );
  const [creating, setCreating] = useState(false);
  const [createError, setCreateError] = useState<string | null>(null);
  const abortRef = useRef<AbortController | null>(null);
  const destination = useCreateDestination(projectId, undefined, open);
  const folderId = destination.folder?.id;

  // Reset to browse step whenever the dialog opens.
  useEffect(() => {
    if (!open) {
      abortRef.current?.abort();
      return;
    }
    setStep({ kind: "browse" });
    setError(null);
    setCreateError(null);
    setLoadingTemplateId(null);
    const controller = new AbortController();
    abortRef.current = controller;
    setTemplates(null);
    fetchTransformTemplates({ signal: controller.signal })
      .then((rows) => setTemplates(rows.filter((t) => !t.deprecated)))
      .catch((err) => {
        if (err?.name === "AbortError") return;
        setError(err?.message ?? defineSourceText("Failed to load templates"));
      });
    return () => controller.abort();
  }, [open]);

  async function handleUse(templateId: string) {
    if (!folderId) return;
    setLoadingTemplateId(templateId);
    setCreateError(null);
    const controller = new AbortController();
    abortRef.current = controller;
    try {
      // Fetch the full template detail to see if it has SQL input slots.
      const detail = await fetchTransformTemplateDetail(
        templateId,
        controller.signal,
      );
      const needsBinding = sqlInputSlots(detail).length > 0;

      if (!needsBinding) {
        // Non-SQL or SQL without table placeholders — instantiate directly.
        setCreating(true);
        const transform = await instantiateTemplate(projectId, templateId, {
          folderId,
          signal: controller.signal,
        });
        onOpenChange(false);
        navigate(`/projects/${projectId}/transforms/${transform.id}`);
        return;
      }

      // SQL template with table placeholders — fetch project datatables and
      // move to the configure step.
      const workspace = await fetchProjectWorkspace(projectId, {
        kind: ["datatable"],
        limit: 200,
        include_total: false,
        include_facets: false,
        include_tag_facets: false,
        include_asset_details: false,
        include_live: false,
        signal: controller.signal,
      });
      setStep({
        kind: "configure",
        template: detail,
        datatables: workspace.assets,
      });
    } catch (err: unknown) {
      if (err instanceof Error && err.name === "AbortError") return;
      setCreateError(
        err instanceof Error ? err.message : defineSourceText("Failed to load template"),
      );
    } finally {
      setLoadingTemplateId(null);
      setCreating(false);
    }
  }

  async function handleCreate(bindings: Record<string, string>) {
    if (step.kind !== "configure" || !folderId) return;
    setCreating(true);
    setCreateError(null);
    const controller = new AbortController();
    abortRef.current = controller;
    try {
      const transform = await instantiateTemplate(projectId, step.template.id, {
        inputBindings: bindings,
        folderId,
        signal: controller.signal,
      });
      onOpenChange(false);
      navigate(`/projects/${projectId}/transforms/${transform.id}`);
    } catch (err: unknown) {
      if (err instanceof Error && err.name === "AbortError") return;
      setCreateError(
        err instanceof Error ? err.message : defineSourceText("Failed to create transform"),
      );
    } finally {
      setCreating(false);
    }
  }

  const byCategory = (templates ?? []).reduce<
    Record<string, TransformTemplateSummary[]>
  >((acc, t) => {
    const raw = t.category ?? "other";
    const cat = CATEGORY_CANONICAL[raw] ?? raw;
    (acc[cat] ??= []).push(t);
    return acc;
  }, {});

  return (
    <Dialog.Root open={open} onOpenChange={onOpenChange}>
      <Dialog.Portal>
        <Dialog.Overlay className="fixed inset-0 z-50 bg-black/50 data-[state=closed]:animate-out data-[state=closed]:fade-out-0 data-[state=open]:animate-in data-[state=open]:fade-in-0" />
        <Dialog.Content className="fixed left-1/2 top-1/2 z-50 flex w-full max-w-2xl -translate-x-1/2 -translate-y-1/2 flex-col gap-4 overflow-hidden rounded-lg border bg-background p-6 shadow-xl focus:outline-none data-[state=closed]:animate-out data-[state=closed]:fade-out-0 data-[state=open]:animate-in data-[state=open]:fade-in-0 max-h-[80vh]">
          <div className="flex items-center justify-between gap-4">
            <div>
              <Dialog.Title className="text-lg font-semibold">
                {step.kind === "configure"
                  ? i18nT("Configure inputs")
                  : i18nT("Transform templates")}
              </Dialog.Title>
              {step.kind === "browse" && (
                <Dialog.Description className="text-sm text-muted-foreground">
                  {i18nT(
                    "Start from a curated recipe. You can edit the source after creation.",
                  )}
                </Dialog.Description>
              )}
            </div>
            <Dialog.Close className="rounded p-1 hover:bg-surface-hover">
              <span className="sr-only">{i18nT("Close")}</span>
              <svg
                className="h-4 w-4"
                fill="none"
                viewBox="0 0 24 24"
                stroke="currentColor"
                strokeWidth={2}
              >
                <path
                  strokeLinecap="round"
                  strokeLinejoin="round"
                  d="M6 18L18 6M6 6l12 12"
                />
              </svg>
            </Dialog.Close>
          </div>

          {error && (
            <div className="rounded border border-destructive/40 bg-destructive/10 p-3 text-sm text-destructive">
              {error}
            </div>
          )}

          <CreateDestinationField
            projectId={projectId}
            destination={destination}
            disabled={creating || loadingTemplateId !== null}
          />

          {step.kind === "browse" && (
            <div className="flex flex-1 flex-col gap-6 overflow-y-auto pr-1">
              {templates === null && !error && (
                <div className="text-sm text-muted-foreground">
                  {i18nT("Loading templates…")}
                </div>
              )}

              {templates !== null &&
                Object.entries(byCategory).map(([cat, items]) => (
                  <section key={cat} className="flex flex-col gap-3">
                    <h2 className="text-xs font-semibold uppercase tracking-wide text-muted-foreground">
                      {i18nT(CATEGORY_LABELS[cat] ?? cat)}
                    </h2>
                    <div className="flex flex-col gap-2">
                      {items.map((t) => (
                        <TemplateCard
                          key={t.id}
                          template={t}
                          loading={loadingTemplateId === t.id}
                          disabled={!folderId}
                          onUse={() => handleUse(t.id)}
                        />
                      ))}
                    </div>
                  </section>
                ))}
            </div>
          )}

          {step.kind === "configure" && (
            <div className="flex-1 overflow-y-auto">
              <ConfigureInputsStep
                template={step.template}
                datatables={step.datatables}
                onBack={() => setStep({ kind: "browse" })}
                onCreate={handleCreate}
                creating={creating}
                createError={createError}
              />
            </div>
          )}
        </Dialog.Content>
      </Dialog.Portal>
    </Dialog.Root>
  );
}
