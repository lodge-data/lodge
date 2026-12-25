import { apiFetch } from "@/api/client";

export const TAG_COLOR_SWATCHES = [
  "#64748b",
  "#2563eb",
  "#0891b2",
  "#16a34a",
  "#d97706",
  "#dc2626",
  "#db2777",
  "#7c3aed",
] as const;

export async function renameProjectTag(
  projectId: string,
  oldLabel: string,
  newLabel: string,
): Promise<{ renamed: number; merged: number }> {
  return apiFetch<{ renamed: number; merged: number }>(
    `/projects/${projectId}/tags/rename`,
    {
      method: "POST",
      body: JSON.stringify({ old_label: oldLabel, new_label: newLabel }),
    },
  );
}

export async function recolorProjectTag(
  projectId: string,
  label: string,
  color: string | null,
): Promise<{ recolored_count: number }> {
  return apiFetch<{ recolored_count: number }>(
    `/projects/${projectId}/tags/labels/recolor`,
    {
      method: "POST",
      body: JSON.stringify({ label, color }),
    },
  );
}

export async function deleteProjectTagLabel(
  projectId: string,
  label: string,
): Promise<{ deleted_count: number }> {
  return apiFetch<{ deleted_count: number }>(
    `/projects/${projectId}/tags/labels/delete`,
    {
      method: "POST",
      body: JSON.stringify({ label }),
    },
  );
}
