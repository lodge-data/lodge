/** The organization's own deletion: what the danger zone reads and sends. */

export const ORGANIZATION_DELETION_PATH = "/billing/self/delete-organization";

/** Query value the sign-in page reads to confirm the deletion. */
export const ORGANIZATION_DELETED_NOTICE = "organization_deleted";

export interface OrganizationDeletion {
  /** The name to type, exactly. */
  name: string;
  /** Null when the organization can delete itself; otherwise why it cannot. */
  refusal: string | null;
  /** Member accounts the deletion removes. */
  member_count: number;
}

/** Where the browser lands once the organization is gone. */
export const SIGN_IN_AFTER_DELETION = `/login?notice=${ORGANIZATION_DELETED_NOTICE}`;
