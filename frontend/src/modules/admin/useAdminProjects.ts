import type { DataTableSortDirection } from "@/components/admin/DataTable";
import { useCallback, useEffect, useRef, useState } from "react";
import { apiFetch } from "@/api/client";
import { defineSourceText } from "@/lib/i18n";

export interface Project {
  id: string;
  name: string;
  description: string | null;
  owner_id: string;
  owner_display_name: string | null;
  owner_email: string | null;
  tenant_id: string | null;
  created_at: string;
  updated_at: string;
  member_count: number;
  active_asset_count: number;
  archived_asset_count: number;
  last_activity_at: string | null;
  irb_metadata: Record<string, unknown> | null;
  export_controls: Record<string, unknown> | null;
  ferpa_protected: boolean;
  active_entity_graph_revision_id: string | null;
  can_open: boolean;
  can_view_members: boolean;
  can_edit: boolean;
  can_delete: boolean;
}

export type SortKey =
  | "name"
  | "owner"
  | "member_count"
  | "active_asset_count"
  | "updated_at"
  | "last_activity_at";

export function useAdminProjects() {
  const [projects, setProjects] = useState<Project[]>([]);
  const [loading, setLoading] = useState(true);
  const [inventoryReady, setInventoryReady] = useState(false);
  const [inventoryLoading, setInventoryLoading] = useState(false);
  const [loadError, setLoadError] = useState<string | null>(null);
  const request = useRef<AbortController | null>(null);

  const load = useCallback(async () => {
    request.current?.abort();
    const controller = new AbortController();
    request.current = controller;
    setLoading(true);
    setInventoryLoading(false);
    setLoadError(null);
    let summaryLoaded = false;
    try {
      const summary = await apiFetch<Project[]>(
        "/admin/projects?view=summary",
        {
          signal: controller.signal,
        },
      );
      if (controller.signal.aborted) return;
      setProjects(summary);
      setInventoryReady(false);
      setLoading(false);
      summaryLoaded = true;
      if (summary.length === 0) {
        setInventoryReady(true);
        return;
      }
      setInventoryLoading(true);
      const full = await apiFetch<Project[]>("/admin/projects?view=full", {
        signal: controller.signal,
      });
      if (controller.signal.aborted) return;
      setProjects(full);
      setInventoryReady(true);
    } catch (err) {
      if (controller.signal.aborted) return;
      const message =
        err instanceof Error
          ? err.message
          : defineSourceText("Failed to load projects");
      setLoadError(
        summaryLoaded
          ? defineSourceText("Failed to load project counts: {value0}", {
              value0: message,
            })
          : message,
      );
    } finally {
      if (!controller.signal.aborted) {
        setLoading(false);
        setInventoryLoading(false);
      }
    }
  }, []);

  useEffect(() => {
    void load();
    return () => request.current?.abort();
  }, [load]);

  return {
    projects,
    loading,
    inventoryReady,
    inventoryLoading,
    loadError,
    load,
  };
}

export function compareProjects(
  a: Project,
  b: Project,
  key: SortKey,
  direction: DataTableSortDirection,
): number {
  const dir = direction === "asc" ? 1 : -1;
  if (key === "member_count") return (a.member_count - b.member_count) * dir;
  if (key === "active_asset_count") {
    return (a.active_asset_count - b.active_asset_count) * dir;
  }
  if (key === "updated_at" || key === "last_activity_at") {
    return (timestamp(a[key]) - timestamp(b[key])) * dir;
  }
  return sortText(a, key).localeCompare(sortText(b, key)) * dir;
}

function sortText(
  project: Project,
  key: Extract<SortKey, "name" | "owner">,
): string {
  if (key === "owner") {
    return (
      project.owner_display_name ?? project.owner_email ?? project.owner_id
    );
  }
  return project.name;
}

function timestamp(value: string | null): number {
  return value ? new Date(value).getTime() || 0 : 0;
}
