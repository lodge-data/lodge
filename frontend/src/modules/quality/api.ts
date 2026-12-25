import { apiFetch } from "@/api/client";
import type { AssetKind } from "@/modules/workspace/api";

export interface QualityRule {
  id: string;
  name: string;
  rule_type: string;
  config: Record<string, unknown> | null;
  description: string | null;
  enabled: boolean;
  required: boolean;
}

export interface QualityRun {
  id: string;
  rule_id: string | null;
  rule_name: string;
  rule_type: string;
  outcome: "pass" | "fail" | "error";
  metric: Record<string, unknown> | null;
  message: string | null;
  ran_at: string;
}

export interface AssetQualityResponse {
  rules: QualityRule[];
  runs: QualityRun[];
  latest_by_rule: Record<string, QualityRun>;
}

export async function fetchAssetQuality(
  kind: AssetKind,
  assetId: string,
): Promise<AssetQualityResponse> {
  return apiFetch<AssetQualityResponse>(`/assets/${kind}/${assetId}/quality`);
}

export async function runAssetQuality(
  kind: AssetKind,
  assetId: string,
): Promise<AssetQualityResponse> {
  return apiFetch<AssetQualityResponse>(
    `/assets/${kind}/${assetId}/quality/run`,
    { method: "POST" },
  );
}
