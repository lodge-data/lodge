export interface EditableSetting {
  key: string;
  value: string | number | boolean | Record<string, unknown> | null;
  type: "str" | "int" | "float" | "bool" | "dict";
  secret: boolean;
  is_set: boolean;
}

export interface ConfigResponse {
  system: Record<string, unknown>;
  editable: EditableSetting[];
  resource_readiness?: { tenant_storage: boolean; realtime_service: boolean };
  resource_usage?: {
    metric: string;
    period: string;
    used: number | null;
    limit: number | null;
    pending: number;
    remaining: number | null;
  }[];
}

export interface SettingInfo {
  label: LocalizedText;
  description: LocalizedText;
  example?: string;
}
import type { LocalizedText } from "@/lib/i18n";
