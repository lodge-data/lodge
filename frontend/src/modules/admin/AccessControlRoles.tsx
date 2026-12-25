import { useEffect, useMemo, useState } from "react";
import { toast } from "sonner";

import { apiFetch } from "@/api/client";
import { Button } from "@/components/ui/button";
import { useAdminCan } from "@/hooks/useAdminAccess";
import { useConfirm } from "@/providers/ConfirmProvider";
import { defineText, useI18n } from "@/lib/i18n";
import { TenantRoleGrants } from "./TenantRoleGrants";
import { RoleDefinitionPanel } from "./RoleDefinitionPanel";
import { draftFromRole, emptyDraft, type RoleDraft } from "./roleDraft";
import type {
  CapabilitySpec,
  PrincipalOption,
  RoleDefinition,
} from "./accessControlTypes";
import { accessControlRequest } from "./accessControlApi";
import { EmptyState } from "@/components/ui/empty-state";
import { ListPane, ListPaneItem } from "@/components/ui/list-pane";
import { Detail, Pane } from "@/components/ui/page-header";
import { Pill } from "@/components/ui/pill";

interface Props {
  roles: RoleDefinition[];
  capabilities: CapabilitySpec[];
  principals: PrincipalOption[];
  projects: Array<{ id: string; name: string }>;
  tenantId: string | null;
  onChanged: () => Promise<void>;
}

/**
 * The panel's resting state: the first role. Roles arrive after the tab
 * mounts, so an empty list is "not loaded yet" and opens nothing; a blank
 * editor opens only when a manager asks for one with New role.
 */
function firstDraft(roles: RoleDefinition[]): RoleDraft | null {
  return roles[0] ? draftFromRole(roles[0]) : null;
}

/**
 * Every role in the tenant, each one openable. Selecting a role shows its
 * whole definition; a custom role opens in the editor for callers holding
 * tenant.user.manage, a built-in role (or any role, for a read-only caller)
 * opens read-only.
 */
export function AccessControlRoles({
  roles,
  capabilities,
  principals,
  projects,
  tenantId,
  onChanged,
}: Props) {
  const { t: i18nT } = useI18n();
  // Listing roles takes tenant.user.read (the tab's rule); creating,
  // editing, deleting, and granting take tenant.user.manage.
  const { can } = useAdminCan();
  const canManage = can("tenant.user.manage");
  const confirm = useConfirm();
  const [draft, setDraft] = useState<RoleDraft | null>(() => firstDraft(roles));
  const [saving, setSaving] = useState(false);
  const [query, setQuery] = useState("");

  // Preserve edits on refresh; a deleted role falls back to the first role.
  useEffect(() => {
    setDraft((current) => {
      if (current?.role === null) return current;
      const fresh = current
        ? roles.find((role) => role.id === current.role?.id)
        : undefined;
      if (!fresh || !current?.role) return firstDraft(roles);
      const saved = current.role;
      const unchanged =
        current.name === saved.name &&
        current.description === (saved.description ?? "") &&
        current.capabilities.size === saved.capabilities.length &&
        saved.capabilities.every((capability) =>
          current.capabilities.has(capability),
        );
      return unchanged ? draftFromRole(fresh) : { ...current, role: fresh };
    });
  }, [roles]);

  const sections = useMemo(
    () =>
      [
        {
          key: "tenant",
          label: i18nT("Tenant-wide roles"),
          roles: roles.filter((role) => role.scope === "tenant"),
        },
        {
          key: "project",
          label: i18nT("Project roles"),
          roles: roles.filter((role) => role.scope === "project"),
        },
      ].filter((section) => section.roles.length > 0),
    [roles, i18nT],
  );

  const editable =
    draft !== null && canManage && !(draft.role?.builtin ?? false);

  const saveRole = async () => {
    if (!draft) return;
    const editingId = draft.role?.id ?? null;
    setSaving(true);
    try {
      const saved = await apiFetch<RoleDefinition>(
        editingId ? `/admin/roles/${editingId}` : "/admin/roles",
        accessControlRequest(tenantId, {
          method: editingId ? "PATCH" : "POST",
          body: JSON.stringify(
            editingId
              ? {
                  name: draft.name.trim(),
                  description: draft.description.trim() || null,
                  capabilities: [...draft.capabilities],
                }
              : {
                  name: draft.name.trim(),
                  key: draft.key.trim(),
                  description: draft.description.trim() || undefined,
                  scope: draft.scope,
                  project_id:
                    draft.scope === "project" && draft.projectId
                      ? draft.projectId
                      : undefined,
                  capabilities: [...draft.capabilities],
                },
          ),
        }),
      );
      setDraft(draftFromRole(saved));
      await onChanged();
      toast.success(editingId ? i18nT("Role updated") : i18nT("Role created"));
    } catch (error) {
      const fallback = editingId
        ? i18nT("Role update failed")
        : i18nT("Role creation failed");
      toast.error(error instanceof Error ? error.message : fallback);
    } finally {
      setSaving(false);
    }
  };

  const removeRole = async (role: RoleDefinition) => {
    const confirmed = await confirm({
      title: defineText("Delete the role {value0}?", { value0: role.name }),
      description: defineText("Everyone holding it loses it."),
      confirmLabel: defineText("Delete role"),
      variant: "destructive",
    });
    if (!confirmed) return;
    try {
      await apiFetch(
        `/admin/roles/${role.id}`,
        accessControlRequest(tenantId, { method: "DELETE" }),
      );
      await onChanged();
      toast.success(i18nT("Role deleted"));
    } catch (error) {
      toast.error(
        error instanceof Error ? error.message : i18nT("Role deletion failed"),
      );
    }
  };

  const duplicateRole = (role: RoleDefinition) => {
    const reserved = new Set(
      capabilities.filter((spec) => spec.reserved).map((spec) => spec.name),
    );
    setDraft({
      ...emptyDraft(),
      name: i18nT("Copy of {value0}", { value0: role.name }),
      key: `${role.key}_copy`,
      description: role.description ?? "",
      scope: role.scope,
      projectId: role.project_id ?? "",
      // A custom role cannot carry reserved authority, so the copy drops it.
      capabilities: new Set(
        role.capabilities.filter((name) => !reserved.has(name)),
      ),
    });
  };

  const needle = query.trim().toLowerCase();
  return (
    <Pane>
      <ListPane
        label={i18nT("Roles")}
        query={query}
        onQuery={setQuery}
        action={
          canManage && (
            <Button
              size="sm"
              variant={draft?.role === null ? "secondary" : "outline"}
              className="h-6 px-2 text-xs"
              onClick={() => setDraft(emptyDraft())}
            >
              {i18nT("New role")}
            </Button>
          )
        }
      >
        {sections.map((section) => {
          const listed = section.roles.filter(
            (role) =>
              !needle ||
              `${role.name} ${role.key}`.toLowerCase().includes(needle),
          );
          if (listed.length === 0) return null;
          return (
            <div key={section.key} className="mb-2">
              <p className="px-2.5 pt-2 pb-1 text-caption font-medium text-muted-foreground">
                {section.label}
              </p>
              {listed.map((role) => (
                <ListPaneItem
                  key={role.id}
                  selected={draft?.role?.id === role.id}
                  onSelect={() => setDraft(draftFromRole(role))}
                  title={
                    <span className="flex min-w-0 items-center gap-1.5">
                      <span className="truncate">{role.name}</span>
                      {role.builtin && <Pill>{i18nT("Built in")}</Pill>}
                    </span>
                  }
                  meta={role.capabilities.length}
                />
              ))}
            </div>
          );
        })}
      </ListPane>
      <Detail>
        {draft ? (
          <RoleDefinitionPanel
            key={draft.role?.id ?? "new"}
            draft={draft}
            onDraftChange={setDraft}
            capabilities={capabilities}
            projects={projects}
            editable={editable}
            canManage={canManage}
            saving={saving}
            onSave={() => void saveRole()}
            onDelete={(role) => void removeRole(role)}
            onDuplicate={duplicateRole}
            onCancel={() =>
              setDraft(
                draft.role ? draftFromRole(draft.role) : firstDraft(roles),
              )
            }
            holders={
              <TenantRoleGrants
                role={draft.role}
                principals={principals}
                tenantId={tenantId}
                canManage={canManage}
              />
            }
          />
        ) : (
          <EmptyState
            title={i18nT("No role selected")}
            description={
              canManage
                ? i18nT(
                    "Choose a role to see its settings, or create a new role.",
                  )
                : i18nT("Choose a role to see its settings.")
            }
          />
        )}
      </Detail>
    </Pane>
  );
}
