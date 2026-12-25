import {
  IconForms,
  IconPlus,
  IconRefresh,
  IconSearch,
} from "@tabler/icons-react";
import { useCallback, useEffect, useMemo, useState } from "react";
import { toast } from "sonner";
import { Button } from "@/components/ui/button";
import { CompactIconButton } from "@/components/ui/compact-icon-button";
import { Input } from "@/components/ui/input";
import { Separator } from "@/components/ui/separator";
import { formatNumber } from "@/lib/format";
import {
  ADMIN_ASSET_KIND_OPTIONS,
  assetKindLabel,
} from "@/modules/admin/adminAssetKinds";
import {
  FieldRow,
  humanizeFieldName,
  Labeled,
  OptionListEditor,
  SummaryTile,
  typeLabel,
} from "@/modules/admin/AdminCustomFieldsComponents";
import {
  createCustomFieldSchema,
  deleteCustomFieldSchema,
  listCustomFieldSchemas,
  type CreateCustomFieldBody,
  type CustomFieldSchema,
  type CustomFieldType,
} from "@/modules/custom-fields/api";
import { nativeSelectCls } from "@/modules/custom-fields/styles";
import type { AssetKind } from "@/modules/workspace/api";
import { useConfirm } from "@/providers/ConfirmProvider";
import { defineSourceText, useI18n, defineText } from "@/lib/i18n";

const TYPES: CustomFieldType[] = ["text", "number", "boolean", "select"];
type RequirementFilter = "all" | "required" | "optional";

interface FormState {
  kind: AssetKind;
  fieldName: string;
  fieldType: CustomFieldType;
  required: boolean;
  options: string[];
  displayOrder: string;
}

const EMPTY_FORM: FormState = {
  kind: "entity",
  fieldName: "",
  fieldType: "text",
  required: false,
  options: [],
  displayOrder: "0",
};

export function AdminCustomFields() {
  const { t: i18nT } = useI18n();
  const confirm = useConfirm();
  const [rows, setRows] = useState<CustomFieldSchema[] | null>(null);
  const [loadError, setLoadError] = useState<string | null>(null);
  const [creating, setCreating] = useState(false);
  const [submitting, setSubmitting] = useState(false);
  const [form, setForm] = useState<FormState>(EMPTY_FORM);
  const [query, setQuery] = useState("");
  const [kindFilter, setKindFilter] = useState<AssetKind | "all">("all");
  const [typeFilter, setTypeFilter] = useState<CustomFieldType | "all">("all");
  const [requirementFilter, setRequirementFilter] =
    useState<RequirementFilter>("all");

  const reload = useCallback(async () => {
    setLoadError(null);
    try {
      setRows(await listCustomFieldSchemas());
    } catch (err) {
      setLoadError(err instanceof Error ? err.message : defineSourceText("Failed to load"));
    }
  }, []);

  useEffect(() => {
    void reload();
  }, [reload]);

  const allRows = useMemo(() => rows ?? [], [rows]);
  const summary = useMemo(() => {
    const kinds = new Set(allRows.map((row) => row.asset_kind));
    return {
      total: allRows.length,
      required: allRows.filter((row) => row.required).length,
      select: allRows.filter((row) => row.field_type === "select").length,
      kinds: kinds.size,
    };
  }, [allRows]);

  const visibleRows = useMemo(() => {
    const needle = query.trim().toLowerCase();
    return allRows.filter((row) => {
      if (kindFilter !== "all" && row.asset_kind !== kindFilter) return false;
      if (typeFilter !== "all" && row.field_type !== typeFilter) return false;
      if (requirementFilter === "required" && !row.required) return false;
      if (requirementFilter === "optional" && row.required) return false;
      if (!needle) return true;
      return [
        row.field_name,
        row.field_type,
        assetKindLabel(row.asset_kind),
        ...(row.options ?? []),
      ].some((value) => value.toLowerCase().includes(needle));
    });
  }, [allRows, kindFilter, query, requirementFilter, typeFilter]);

  const handleDelete = useCallback(
    async (row: CustomFieldSchema) => {
      const ok = await confirm({
        title: defineText('Remove "{value0}"?', {
          value0: humanizeFieldName(row.field_name),
        }),
        description: i18nT(
          "The field will disappear from matching asset profiles. Existing saved values stay in the database for audit/history, but users will no longer see or edit them from the asset page.",
        ),
      });
      if (!ok) return;
      try {
        await deleteCustomFieldSchema(row.id);
        toast.success(i18nT("Field removed from asset profiles"));
        await reload();
      } catch (err) {
        toast.error(
          err instanceof Error ? err.message : i18nT("Failed to delete"),
        );
      }
    },
    [confirm, i18nT, reload],
  );

  const submit = async () => {
    if (!form.fieldName.trim()) {
      toast.error(i18nT("Field name is required"));
      return;
    }
    if (form.fieldType === "select" && form.options.length === 0) {
      toast.error(i18nT("Select fields need at least one option"));
      return;
    }
    const body: CreateCustomFieldBody = {
      asset_kind: form.kind,
      field_name: form.fieldName.trim(),
      field_type: form.fieldType,
      required: form.required,
      display_order: Number(form.displayOrder) || 0,
    };
    if (form.fieldType === "select") body.options = form.options;

    setSubmitting(true);
    try {
      await createCustomFieldSchema(body);
      toast.success(i18nT("Field added to asset profiles"));
      setForm(EMPTY_FORM);
      setCreating(false);
      await reload();
    } catch (err) {
      toast.error(
        err instanceof Error ? err.message : i18nT("Failed to create"),
      );
    } finally {
      setSubmitting(false);
    }
  };

  return (
    <div className="flex h-full flex-col">
      <header className="flex items-center justify-between px-2 pb-2 pt-2">
        <div className="flex min-w-0 items-center gap-3">
          <IconForms className="h-5 w-5 shrink-0 text-muted-foreground" />
          <div className="min-w-0">
            <h1 className="text-lg font-semibold text-foreground">
              {i18nT("Custom Fields")}
            </h1>
            <p className="truncate text-xs text-muted-foreground">
              {i18nT("Metadata fields shown on matching asset profiles.")}
            </p>
          </div>
        </div>
        <div className="flex items-center gap-1">
          <CompactIconButton label={defineSourceText("Refresh custom fields")} onClick={reload}>
            <IconRefresh className="h-4 w-4" />
          </CompactIconButton>
          <Button
            size="sm"
            onClick={() => setCreating((value) => !value)}
            data-testid="admin-cf-new"
          >
            <IconPlus className="h-4 w-4" />
            {i18nT("New field")}
          </Button>
        </div>
      </header>
      <Separator />

      <div className="flex-1 space-y-3 overflow-auto p-3">
        {loadError && (
          <div className="rounded border border-destructive/30 bg-destructive/10 px-3 py-2 text-sm text-destructive">
            {loadError}
          </div>
        )}

        <div className="grid grid-cols-2 gap-2 lg:grid-cols-4">
          <SummaryTile label={defineSourceText("Fields")} value={summary.total} tone="neutral" />
          <SummaryTile label={defineSourceText("Required")} value={summary.required} tone="warn" />
          <SummaryTile
            label={defineSourceText("Select lists")}
            value={summary.select}
            tone="neutral"
          />
          <SummaryTile label={defineSourceText("Asset kinds")} value={summary.kinds} tone="good" />
        </div>

        {creating && (
          <section className="rounded border border-border bg-muted/20 p-3">
            <div className="mb-2 flex items-center gap-1.5 text-xs font-semibold uppercase tracking-wide">
              <IconPlus className="h-3.5 w-3.5" />
              {i18nT("New asset metadata field")}
            </div>
            <div className="grid grid-cols-1 gap-2 lg:grid-cols-3">
              <Labeled label={defineSourceText("Asset kind")}>
                <select
                  value={form.kind}
                  onChange={(event) =>
                    setForm({ ...form, kind: event.target.value as AssetKind })
                  }
                  className={nativeSelectCls}
                  data-testid="admin-cf-kind"
                >
                  {ADMIN_ASSET_KIND_OPTIONS.map((kind) => (
                    <option key={kind} value={kind}>
                      {assetKindLabel(kind)}
                    </option>
                  ))}
                </select>
              </Labeled>
              <Labeled label={defineSourceText("Field name")}>
                <Input
                  value={form.fieldName}
                  onChange={(event) =>
                    setForm({ ...form, fieldName: event.target.value })
                  }
                  placeholder={i18nT("business_owner")}
                  data-testid="admin-cf-field-name"
                />
              </Labeled>
              <Labeled label={defineSourceText("Type")}>
                <select
                  value={form.fieldType}
                  onChange={(event) =>
                    setForm({
                      ...form,
                      fieldType: event.target.value as CustomFieldType,
                      options:
                        event.target.value === "select" ? form.options : [],
                    })
                  }
                  className={nativeSelectCls}
                  data-testid="admin-cf-type"
                >
                  {TYPES.map((type) => (
                    <option key={type} value={type}>
                      {typeLabel(type)}
                    </option>
                  ))}
                </select>
              </Labeled>
              <Labeled label={defineSourceText("Display order")}>
                <Input
                  type="number"
                  value={form.displayOrder}
                  onChange={(event) =>
                    setForm({ ...form, displayOrder: event.target.value })
                  }
                  data-testid="admin-cf-order"
                />
              </Labeled>
              <Labeled label={defineSourceText("Required")}>
                <label className="flex h-8 items-center gap-2 text-sm">
                  <input
                    type="checkbox"
                    checked={form.required}
                    onChange={(event) =>
                      setForm({ ...form, required: event.target.checked })
                    }
                    className="h-4 w-4 cursor-pointer rounded border-border text-primary"
                    data-testid="admin-cf-required"
                  />
                  <span className="text-muted-foreground">
                    {i18nT("Must be set on matching assets")}
                  </span>
                </label>
              </Labeled>
              {form.fieldType === "select" && (
                <Labeled label={defineSourceText("Options")} className="lg:col-span-3">
                  <OptionListEditor
                    value={form.options}
                    onChange={(options) => setForm({ ...form, options })}
                    data-testid="admin-cf-options"
                  />
                </Labeled>
              )}
            </div>
            <div className="mt-3 flex justify-end gap-2">
              <Button
                variant="outline"
                size="sm"
                onClick={() => {
                  setForm(EMPTY_FORM);
                  setCreating(false);
                }}
                disabled={submitting}
              >
                {i18nT("Cancel")}
              </Button>
              <Button
                size="sm"
                onClick={() => void submit()}
                disabled={submitting}
                data-testid="admin-cf-submit"
              >
                {i18nT("Create")}
              </Button>
            </div>
          </section>
        )}

        <section className="space-y-2">
          <div className="grid grid-cols-1 gap-2 lg:grid-cols-[minmax(12rem,1fr)_10rem_9rem_9rem]">
            <div className="relative">
              <IconSearch className="pointer-events-none absolute left-2 top-1/2 h-3.5 w-3.5 -translate-y-1/2 text-muted-foreground" />
              <input
                value={query}
                onChange={(event) => setQuery(event.target.value)}
                placeholder={i18nT("Search fields, kinds, options...")}
                className="h-8 w-full rounded border border-border bg-background pl-7 pr-2 text-xs"
              />
            </div>
            <select
              value={kindFilter}
              onChange={(event) =>
                setKindFilter(event.target.value as AssetKind | "all")
              }
              className="h-8 rounded border border-border bg-background px-2 text-xs"
            >
              <option value="all">{i18nT("All asset kinds")}</option>
              {ADMIN_ASSET_KIND_OPTIONS.map((kind) => (
                <option key={kind} value={kind}>
                  {assetKindLabel(kind)}
                </option>
              ))}
            </select>
            <select
              value={typeFilter}
              onChange={(event) =>
                setTypeFilter(event.target.value as CustomFieldType | "all")
              }
              className="h-8 rounded border border-border bg-background px-2 text-xs"
            >
              <option value="all">{i18nT("All types")}</option>
              {TYPES.map((type) => (
                <option key={type} value={type}>
                  {typeLabel(type)}
                </option>
              ))}
            </select>
            <select
              value={requirementFilter}
              onChange={(event) =>
                setRequirementFilter(event.target.value as RequirementFilter)
              }
              className="h-8 rounded border border-border bg-background px-2 text-xs"
            >
              <option value="all">{i18nT("Required + optional")}</option>
              <option value="required">{i18nT("Required only")}</option>
              <option value="optional">{i18nT("Optional only")}</option>
            </select>
          </div>

          <div className="text-xs text-muted-foreground">
            {rows === null
              ? i18nT("Loading custom fields...")
              : i18nT("{value0} of {value1} fields", {
                  value0: formatNumber(visibleRows.length),
                  value1: formatNumber(allRows.length),
                })}
          </div>

          {rows !== null && visibleRows.length === 0 ? (
            <div
              className="rounded border border-dashed border-border p-8 text-center text-sm text-muted-foreground"
              data-testid={allRows.length === 0 ? "admin-cf-empty" : undefined}
            >
              {allRows.length === 0
                ? i18nT(
                    "No custom fields defined. Add one to start capturing structured metadata on asset profiles.",
                  )
                : i18nT("No fields match the current filters.")}
            </div>
          ) : (
            <div className="space-y-1" data-testid="admin-cf-table">
              {visibleRows.map((row) => (
                <FieldRow
                  key={row.id}
                  row={row}
                  onDelete={() => void handleDelete(row)}
                />
              ))}
            </div>
          )}
        </section>
      </div>
    </div>
  );
}
