import { RESOURCE_PICKERS } from "./resourcePickers";
import type { AdminConnector, SchemaFormValue } from "@/api/types";

interface AdminProject {
  id: string;
  name: string;
}

export interface AddConnectorDialogProps {
  projects: AdminProject[];
  initialProjectId?: string;
  initialConnectorType?: string | null;
  /** An account the person just connected: setup opens on choosing what to
   *  bring in from it instead of asking them to sign in again. */
  initialAccountId?: string;
  /** Connect with the connector's API key instead of its sign-in. */
  useApiKey?: boolean;
  /** The provider account email to suggest on the sign-in screen. */
  loginHint?: string;
  /** Number of project connections already using each connected account id. */
  accountUsageCounts?: ReadonlyMap<string, number>;
  /** Existing connections that can't read their files; after a fresh sign-in
   *  the wizard offers one click to switch matching ones to the new login. */
  brokenConnections?: { id: string; display_name: string; connector_type?: string }[];
  /** Called when the user chose to apply a new login to broken connections. */
  onRebound?: () => void;
  initialConfig?: SchemaFormValue;
  requiredActions?: string[];
  requireBackground?: boolean;
  lockProjectId?: boolean;
  mode?: "admin" | "pipeline_node" | "project";
  /** Route the OAuth callback returns the browser to after
   *  authorization — the caller's own surface (e.g. the automation
   *  workspace that opened this dialog). Required: there is no
   *  meaningful global default. */
  oauthNext: string;
  createConnector?: (
    payload: AddConnectorCreatePayload,
  ) => Promise<AdminConnector>;
  onClose: () => void;
  /** Called after the wizard saves either an OAuth or credential-based binding. */
  onCreated: (connector: AdminConnector) => void | Promise<void>;
}

export interface AddConnectorCreatePayload {
  project_id: string;
  connector_type: string;
  display_name: string;
  config: SchemaFormValue;
  credentials: SchemaFormValue;
  reuse_credentials_from_connector_id?: string | null;
  account_id?: string;
  access?: ConnectionAccess;
}

export interface ConnectedAccount extends ConnectionAccess {
  id: string;
  display_name: string;
  connector_type: string;
  status: string;
  is_owner: boolean;
  /** The person whose login this is. */
  owner_user_id?: string | null;
  /** Display name of the person whose login this is. */
  owner_name?: string | null;
  /** The provider account the login signs in as (the Google account, the
   *  Slack workspace), once Lodge has learned it. */
  provider_login?: string | null;
  /** The account it signed in as before someone switched it to another one. */
  previous_provider_login?: string | null;
  resource_config: SchemaFormValue;
  /** Connections the viewer can see that use this login in other projects.
   *  Sent by the project account list only. */
  used_elsewhere?: AccountUseElsewhere[];
}

export interface AccountUseElsewhere {
  name: string;
  project_name: string;
}

export interface ConnectionAccess {
  audience: "personal" | "projects" | "tenant";
  project_ids: string[];
  allowed_actions: string[];
  background_enabled: boolean;
}

/** Whether scheduled pipelines can sync through this login. A personal login
 *  always runs its owner's own pipelines (only its owner ever sees it); a
 *  shared one needs its owner to allow unattended use. */
export function runsScheduledPipelines(
  access: Pick<ConnectionAccess, "audience" | "background_enabled">,
): boolean {
  return access.background_enabled || access.audience === "personal";
}

export const PRIVATE_ACCESS: ConnectionAccess = {
  audience: "personal",
  project_ids: [],
  allowed_actions: ["read"],
  background_enabled: false,
};

export interface ConnectionPolicy {
  allow_personal: boolean;
  allow_sharing: boolean;
  allow_writes: boolean;
  allow_background: boolean;
}
export const OPEN_POLICY: ConnectionPolicy = {
  allow_personal: true,
  allow_sharing: true,
  allow_writes: true,
  allow_background: true,
};
export function initialConnectionAccess(): ConnectionAccess {
  return { ...PRIVATE_ACCESS, project_ids: [], allowed_actions: ["read"] };
}

/** Config keys holding what a source syncs, per provider (from the pickers). */
export const RESOURCE_FIELDS: Record<string, string[]> = Object.fromEntries(
  Object.entries(RESOURCE_PICKERS).map(([provider, picker]) => [
    provider,
    [picker.itemField, ...(picker.fileField ? [picker.fileField] : [])],
  ]),
);
