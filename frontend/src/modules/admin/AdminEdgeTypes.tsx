import {
  IconArrowsExchange,
  IconLoader2,
  IconPencil,
  IconPlus,
  IconRefresh,
} from "@tabler/icons-react";
import { useCallback, useEffect, useMemo, useState } from "react";
import { toast } from "sonner";
import { apiFetch } from "@/api/client";
import { Button } from "@/components/ui/button";
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog";
import { Separator } from "@/components/ui/separator";
import { AdminPageHeader, StatusBadge } from "@/modules/admin/adminUxControls";
import { useConfirm } from "@/providers/ConfirmProvider";
import { defineSourceText, useI18n, defineText } from "@/lib/i18n";

/**
 * Admin page for the asset edge-type registry (lineage
 * redesign). Tenant admins can add custom edge types and soft-
 * deprecate them; system types (the seeded ones from migrations
 * 0181 + 0182) are read-only.
 *
 * Mirrors AdminEntityTypes.tsx at a smaller scale — edge types
 * have a thinner schema (no JSONB properties, no icon/color), so
 * the form is correspondingly simpler.
 */

interface EdgeType {
  id: string;
  tenant_id: string | null;
  name: string;
  display_name: string;
  description: string | null;
  category: string;
  deprecated_at: string | null;
  created_at: string;
  updated_at: string;
  created_by: string | null;
  is_system: boolean;
}

interface FormState {
  name: string;
  display_name: string;
  description: string;
  category: string;
}

const EMPTY: FormState = {
  name: "",
  display_name: "",
  description: "",
  category: "user",
};

// 'system' is reserved for migration-seeded rows — tenant admins
// can only create 'citation' or 'user' types from the UI.
const TENANT_CATEGORIES = ["citation", "user"] as const;

function formFromItem(item: EdgeType): FormState {
  return {
    name: item.name,
    display_name: item.display_name,
    description: item.description ?? "",
    category: item.category,
  };
}

export function AdminEdgeTypes() {
  const { t: i18nT, rich: i18nRich } = useI18n();
  const confirm = useConfirm();
  const [items, setItems] = useState<EdgeType[]>([]);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [form, setForm] = useState<FormState>(EMPTY);
  const [saving, setSaving] = useState(false);
  const [showDeprecated, setShowDeprecated] = useState(false);
  const [editing, setEditing] = useState<EdgeType | null>(null);
  const [editForm, setEditForm] = useState<FormState>(EMPTY);
  const [updating, setUpdating] = useState(false);

  const load = useCallback(async () => {
    setLoading(true);
    setError(null);
    try {
      const data = await apiFetch<EdgeType[]>(
        `/admin/edge-types?include_deprecated=${showDeprecated}`,
      );
      setItems(data ?? []);
    } catch (e: unknown) {
      setError(e instanceof Error ? e.message : defineSourceText("Failed to load edge types"));
    } finally {
      setLoading(false);
    }
  }, [showDeprecated]);

  useEffect(() => {
    load();
  }, [load]);

  const canCreate = useMemo(
    () => form.name.trim().length > 0 && form.display_name.trim().length > 0,
    [form.display_name, form.name],
  );

  async function handleCreate() {
    if (!canCreate) return;
    setSaving(true);
    try {
      await apiFetch("/admin/edge-types", {
        method: "POST",
        body: JSON.stringify({
          name: form.name.trim(),
          display_name: form.display_name.trim(),
          description: form.description.trim() || null,
          category: form.category,
        }),
      });
      toast.success(i18nT("Edge type {value0} created", { value0: form.name }));
      setForm(EMPTY);
      await load();
    } catch (e: unknown) {
      toast.error(
        e instanceof Error ? e.message : i18nT("Failed to create edge type"),
      );
    } finally {
      setSaving(false);
    }
  }

  function startEdit(item: EdgeType) {
    setEditing(item);
    setEditForm(formFromItem(item));
  }

  async function handleUpdate() {
    if (!editing) return;
    setUpdating(true);
    try {
      await apiFetch(`/admin/edge-types/${editing.id}`, {
        method: "PATCH",
        body: JSON.stringify({
          display_name: editForm.display_name.trim(),
          description: editForm.description.trim() || null,
        }),
      });
      toast.success(
        i18nT("Edge type {value0} updated", { value0: editing.name }),
      );
      setEditing(null);
      await load();
    } catch (e: unknown) {
      toast.error(
        e instanceof Error ? e.message : i18nT("Failed to update edge type"),
      );
    } finally {
      setUpdating(false);
    }
  }

  async function handleDeprecate(item: EdgeType) {
    const ok = await confirm({
      title: defineText('Deprecate "{value0}"?', { value0: item.display_name }),
      description: i18nT(
        "The type will stop appearing in 'add new edge' pickers, but historical edges that reference it stay intact. You can undeprecate later.",
      ),
      confirmLabel: i18nT("Deprecate"),
    });
    if (!ok) return;
    try {
      await apiFetch(`/admin/edge-types/${item.id}/deprecate`, {
        method: "POST",
      });
      toast.success(i18nT("Deprecated {value0}", { value0: item.name }));
      await load();
    } catch (e: unknown) {
      toast.error(
        e instanceof Error ? e.message : i18nT("Failed to deprecate"),
      );
    }
  }

  async function handleUndeprecate(item: EdgeType) {
    try {
      await apiFetch(`/admin/edge-types/${item.id}/undeprecate`, {
        method: "POST",
      });
      toast.success(i18nT("Restored {value0}", { value0: item.name }));
      await load();
    } catch (e: unknown) {
      toast.error(e instanceof Error ? e.message : i18nT("Failed to restore"));
    }
  }

  return (
    <div className="space-y-4 p-4">
      <AdminPageHeader
        icon={<IconArrowsExchange />}
        title={i18nT("Edge type registry")}
        description={defineSourceText("Lineage edges across Lodge use a typed vocabulary. System types are seeded by migration and read-only here; tenant admins can add custom citation or user types and soft-deprecate them when no longer needed.")}
        actions={
          <Button
            variant="outline"
            size="icon"
            onClick={load}
            disabled={loading}
            aria-label={i18nT("Refresh")}
            title={i18nT("Refresh")}
          >
            {loading ? (
              <IconLoader2 className="size-4 animate-spin" />
            ) : (
              <IconRefresh className="size-4" />
            )}
          </Button>
        }
      />

      <Separator />

      <section className="space-y-3">
        <h2 className="text-sm font-semibold">{i18nT("Create new type")}</h2>
        <div className="grid grid-cols-1 gap-3 md:grid-cols-2">
          <TextField
            label={defineSourceText("Name (snake_case)")}
            value={form.name}
            onChange={(v) => setForm((p) => ({ ...p, name: v }))}
            placeholder={i18nT("e.g. evidence_against")}
          />
          <TextField
            label={defineSourceText("Display name")}
            value={form.display_name}
            onChange={(v) => setForm((p) => ({ ...p, display_name: v }))}
            placeholder={i18nT("e.g. Evidence against")}
          />
          <TextField
            label={defineSourceText("Description")}
            value={form.description}
            onChange={(v) => setForm((p) => ({ ...p, description: v }))}
            placeholder={i18nT("When should this edge type be used?")}
            multiline
          />
          <div className="space-y-1">
            <label className="text-sm font-medium">{i18nT("Category")}</label>
            <select
              className="border-input bg-background w-full rounded-md border px-3 py-2 text-sm"
              value={form.category}
              onChange={(e) =>
                setForm((p) => ({ ...p, category: e.target.value }))
              }
            >
              {TENANT_CATEGORIES.map((c) => (
                <option key={c} value={c}>
                  {c}
                </option>
              ))}
            </select>
          </div>
        </div>
        <Button onClick={handleCreate} disabled={!canCreate || saving}>
          {saving ? (
            <IconLoader2 className="mr-2 size-4 animate-spin" />
          ) : (
            <IconPlus className="mr-2 size-4" />
          )}{" "}
          {i18nRich("Create")}
        </Button>
      </section>

      <Separator />

      <section className="space-y-3">
        <div className="flex items-center justify-between">
          <h2 className="text-sm font-semibold">{i18nT("Registered types")}</h2>
          <label className="flex items-center gap-2 text-sm">
            <input
              type="checkbox"
              checked={showDeprecated}
              onChange={(e) => setShowDeprecated(e.target.checked)}
            />
            {i18nT("Show deprecated")}
          </label>
        </div>
        {error && <div className="text-destructive text-sm">{error}</div>}
        <div className="overflow-hidden rounded-md border">
          <table className="w-full text-sm">
            <thead className="bg-muted/50 text-muted-foreground text-left">
              <tr>
                <th className="px-3 py-2">{i18nT("Name")}</th>
                <th className="px-3 py-2">{i18nT("Display")}</th>
                <th className="px-3 py-2">{i18nT("Category")}</th>
                <th className="px-3 py-2">{i18nT("Source")}</th>
                <th className="px-3 py-2">{i18nT("Status")}</th>
                <th className="px-3 py-2"></th>
              </tr>
            </thead>
            <tbody>
              {items.map((item) => (
                <tr key={item.id} className="border-t">
                  <td className="px-3 py-2 font-mono">{item.name}</td>
                  <td className="px-3 py-2">{item.display_name}</td>
                  <td className="px-3 py-2">{item.category}</td>
                  <td className="px-3 py-2 text-muted-foreground">
                    {item.is_system ? i18nT("system") : i18nT("tenant")}
                  </td>
                  <td className="px-3 py-2">
                    <StatusBadge deprecatedAt={item.deprecated_at} />
                  </td>
                  <td className="px-3 py-2 text-right">
                    {!item.is_system && (
                      <div className="flex justify-end gap-2">
                        <Button
                          variant="ghost"
                          size="sm"
                          onClick={() => startEdit(item)}
                          aria-label={i18nT("Edit")}
                        >
                          <IconPencil className="size-4" />
                        </Button>
                        {item.deprecated_at ? (
                          <Button
                            variant="outline"
                            size="sm"
                            onClick={() => handleUndeprecate(item)}
                          >
                            {i18nT("Restore")}
                          </Button>
                        ) : (
                          <Button
                            variant="outline"
                            size="sm"
                            onClick={() => handleDeprecate(item)}
                          >
                            {i18nT("Deprecate")}
                          </Button>
                        )}
                      </div>
                    )}
                  </td>
                </tr>
              ))}
              {items.length === 0 && !loading && (
                <tr>
                  <td
                    colSpan={6}
                    className="text-muted-foreground px-3 py-8 text-center"
                  >
                    {i18nT("No edge types match the current filters.")}
                  </td>
                </tr>
              )}
            </tbody>
          </table>
        </div>
      </section>

      <Dialog
        open={!!editing}
        onOpenChange={(open) => !open && setEditing(null)}
      >
        <DialogContent>
          <DialogHeader>
            <DialogTitle>{i18nT("Edit edge type")}</DialogTitle>
            <DialogDescription>
              {i18nT(
                "Name and category are not editable — renaming would orphan historical edges. Use deprecate + create-new instead.",
              )}
            </DialogDescription>
          </DialogHeader>
          <div className="space-y-3">
            <TextField
              label={defineSourceText("Name")}
              value={editForm.name}
              onChange={() => {}}
              disabled
            />
            <TextField
              label={defineSourceText("Display name")}
              value={editForm.display_name}
              onChange={(v) => setEditForm((p) => ({ ...p, display_name: v }))}
            />
            <TextField
              label={defineSourceText("Description")}
              value={editForm.description}
              onChange={(v) => setEditForm((p) => ({ ...p, description: v }))}
              multiline
            />
          </div>
          <DialogFooter>
            <Button variant="outline" onClick={() => setEditing(null)}>
              {i18nT("Cancel")}
            </Button>
            <Button onClick={handleUpdate} disabled={updating}>
              {updating && <IconLoader2 className="mr-2 size-4 animate-spin" />}{" "}
              {i18nRich("Save")}
            </Button>
          </DialogFooter>
        </DialogContent>
      </Dialog>
    </div>
  );
}

function TextField({
  label,
  value,
  onChange,
  placeholder,
  multiline,
  disabled,
}: {
  label: string;
  value: string;
  onChange: (v: string) => void;
  placeholder?: string;
  multiline?: boolean;
  disabled?: boolean;
}) {
  return (
    <div className="space-y-1">
      <label className="text-sm font-medium">{label}</label>
      {multiline ? (
        <textarea
          className="border-input bg-background w-full rounded-md border px-3 py-2 text-sm disabled:opacity-60"
          value={value}
          onChange={(e) => onChange(e.target.value)}
          placeholder={placeholder}
          rows={3}
          disabled={disabled}
        />
      ) : (
        <input
          className="border-input bg-background w-full rounded-md border px-3 py-2 text-sm disabled:opacity-60"
          value={value}
          onChange={(e) => onChange(e.target.value)}
          placeholder={placeholder}
          disabled={disabled}
        />
      )}
    </div>
  );
}
