import { apiFetch } from "@/api/client";
import type { AssetKind } from "@/modules/workspace/api";

export type CustomFieldType = "text" | "number" | "boolean" | "select";

export interface CustomFieldSchema {
  id: string;
  asset_kind: AssetKind;
  field_name: string;
  field_type: CustomFieldType;
  required: boolean;
  options: string[] | null;
  display_order: number;
  created_by: string | null;
  created_at: string;
  updated_at: string;
}

export interface CustomFieldValue {
  id: string;
  project_id: string;
  asset_kind: AssetKind;
  asset_id: string;
  field_name: string;
  value: unknown;
  updated_by: string | null;
  created_at: string;
  updated_at: string;
}

export interface CustomFieldBundle {
  fields: CustomFieldSchema[];
  values: CustomFieldValue[];
}

export interface CreateCustomFieldBody {
  asset_kind: AssetKind;
  field_name: string;
  field_type: CustomFieldType;
  required?: boolean;
  options?: string[];
  display_order?: number;
}

// Admin CRUD

export async function listCustomFieldSchemas(
  assetKind?: AssetKind,
): Promise<CustomFieldSchema[]> {
  const qs = assetKind
    ? `?${new URLSearchParams({ asset_kind: assetKind })}`
    : "";
  return apiFetch<CustomFieldSchema[]>(`/admin/asset-custom-fields${qs}`);
}

export async function createCustomFieldSchema(
  body: CreateCustomFieldBody,
): Promise<CustomFieldSchema> {
  return apiFetch<CustomFieldSchema>(`/admin/asset-custom-fields`, {
    method: "POST",
    body: JSON.stringify(body),
  });
}

export async function deleteCustomFieldSchema(id: string): Promise<void> {
  await apiFetch<void>(`/admin/asset-custom-fields/${id}`, {
    method: "DELETE",
  });
}

// Project / value CRUD

export async function fetchCustomFieldBundle(
  projectId: string,
  kind: AssetKind,
  assetId: string,
): Promise<CustomFieldBundle> {
  const qs = new URLSearchParams({
    asset_kind: kind,
    asset_id: assetId,
  }).toString();
  return apiFetch<CustomFieldBundle>(
    `/projects/${projectId}/custom-fields?${qs}`,
  );
}

export async function upsertCustomFieldValue(
  projectId: string,
  kind: AssetKind,
  assetId: string,
  fieldName: string,
  value: unknown,
): Promise<CustomFieldValue> {
  return apiFetch<CustomFieldValue>(`/projects/${projectId}/custom-fields`, {
    method: "PUT",
    body: JSON.stringify({
      asset_kind: kind,
      asset_id: assetId,
      field_name: fieldName,
      value,
    }),
  });
}
