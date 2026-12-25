import type { ConnectorTypeSpec } from "@/api/types";
import { defineSourceText, localizeText } from "@/lib/i18n";
import { connectionActionLabel } from "@/modules/admin/connectors/connectorSetup/helpers";
import {
  CONNECTOR_PROFILES,
  CONNECTOR_WRITE_ACTION_LABELS,
  WRITE_ACTION_LABELS,
  type ConnectorCategory,
} from "../connectorProfiles";

/** A connector profile with its text already in the reader's language. */
export interface ConnectorSummary {
  category: ConnectorCategory;
  tagline: string;
  description: string;
  reads: string[];
  madeBy: string;
}

export type SignInKind = "oauth" | "key" | "none";

/** How a person signs in: their own provider login, a key they paste, or nothing. */
export function signInKind(spec: ConnectorTypeSpec): SignInKind {
  if (spec.supports_oauth) return "oauth";
  const required = spec.credentials_schema.required ?? [];
  const properties = Object.keys(spec.credentials_schema.properties ?? {});
  return spec.auth || required.length || properties.length ? "key" : "none";
}

export function signInLabel(spec: ConnectorTypeSpec): string {
  const kind = signInKind(spec);
  if (kind === "oauth")
    return defineSourceText("Sign in with {value0}", {
      value0: spec.display_name,
    });
  if (kind === "key") return defineSourceText("API key or token");
  return defineSourceText("No sign-in needed");
}

export const CATEGORY_LABELS: Record<ConnectorCategory, string> = {
  files: defineSourceText("Files & documents"),
  communication: defineSourceText("Email & messaging"),
  crm_sales: defineSourceText("CRM & sales"),
  work_management: defineSourceText("Projects & tasks"),
  enterprise: defineSourceText("Enterprise applications"),
  finance: defineSourceText("Finance & accounting"),
  signatures: defineSourceText("E-signatures"),
  data_engineering: defineSourceText("Databases & storage"),
  sports: defineSourceText("Sports"),
  public_data: defineSourceText("Public data"),
  markets: defineSourceText("Markets"),
  research: defineSourceText("Research"),
  lodge: defineSourceText("Lodge"),
};

/** The profile for a type, or one built from the spec so an unprofiled
 *  connector still reads plainly instead of disappearing. */
export function connectorProfile(spec: ConnectorTypeSpec): ConnectorSummary {
  const profile = CONNECTOR_PROFILES[spec.connector_type];
  if (!profile)
    return {
      category: "public_data",
      tagline: defineSourceText("Bring {value0} data into Lodge", {
        value0: spec.display_name,
      }),
      description: defineSourceText(
        "Connect {value0} to bring its data into this project.",
        { value0: spec.display_name },
      ),
      reads: [],
      madeBy: spec.display_name,
    };
  return {
    category: profile.category,
    tagline: localizeText(profile.tagline),
    description: localizeText(profile.description),
    reads: profile.reads.map(localizeText),
    madeBy: profile.madeBy,
  };
}

export interface ChangeCapability {
  /** Grant name, e.g. "google_drive.Row.create". */
  action: string;
  label: string;
}

/** Every change a connection of this type can make, in plain words. */
export function changeCapabilities(
  spec: ConnectorTypeSpec,
  supportedActions: string[],
): ChangeCapability[] {
  return supportedActions
    .filter((action) => action !== "read")
    .map((action) => {
      const [, record, operation] = action.split(".");
      const label =
        record && operation
          ? (CONNECTOR_WRITE_ACTION_LABELS[
              `${spec.connector_type}:${record}:${operation}`
            ] ?? WRITE_ACTION_LABELS[`${record}:${operation}`])
          : undefined;
      return {
        action,
        label: label ? localizeText(label) : connectionActionLabel(action, spec),
      };
    });
}
