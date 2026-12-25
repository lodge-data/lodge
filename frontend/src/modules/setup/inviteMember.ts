import { apiFetch, ApiRequestError } from "@/api/client";
import { defineSourceText } from "@/lib/i18n";
import {
  addMember,
  listMembers,
  lookupMemberCandidates,
} from "@/modules/members/api";

export type InviteRole = "member" | "admin";

export interface InviteOutcome {
  email: string;
  role: InviteRole;
  /** The person already had a Lodge account in this workspace. */
  existingAccount: boolean;
  /** Setup link to hand over when it was not emailed. */
  setupUrl: string | null;
  emailSent: boolean;
}

interface CreatedUser {
  id: string;
  email: string;
  password_setup_path: string | null;
  setup_email_sent: boolean;
}

const EMAIL_PATTERN = /^[^\s@]+@[^\s@]+\.[^\s@]+$/;

export function isValidEmail(value: string): boolean {
  return EMAIL_PATTERN.test(value.trim());
}

/** Built-in role each product role is stored as. Mirrors
 * backend/modules/permissions/project_role_labels.py::storage_project_role. */
const STORAGE_ROLE: Record<InviteRole, string> = {
  member: "viewer",
  admin: "admin",
};

async function roleIdFor(projectId: string, role: InviteRole): Promise<string> {
  const { role_options } = await listMembers(projectId);
  const match = role_options.find(
    (option) =>
      option.builtin && option.name.toLowerCase() === STORAGE_ROLE[role],
  );
  if (!match) {
    throw new Error(
      defineSourceText("This project has no {value0} role to assign.", {
        value0: role,
      }),
    );
  }
  return match.id;
}

async function existingUserId(
  projectId: string,
  email: string,
): Promise<string> {
  const candidates = await lookupMemberCandidates(projectId, email);
  const match = candidates.find(
    (candidate) => candidate.email.toLowerCase() === email.toLowerCase(),
  );
  if (!match) {
    throw new Error(
      defineSourceText(
        "{value0} already has an account that is not available to this project.",
        { value0: email },
      ),
    );
  }
  return match.id;
}

/** Create the account when needed (setup link issued), then add the person to
 * the project with the chosen role. Each step is the same endpoint the Users
 * and Members pages use, so every limit and permission applies unchanged. */
export async function inviteToProject(
  projectId: string,
  rawEmail: string,
  role: InviteRole,
): Promise<InviteOutcome> {
  const email = rawEmail.trim();
  const roleId = await roleIdFor(projectId, role);
  let userId: string;
  let existingAccount = false;
  let setupUrl: string | null = null;
  let emailSent = false;
  try {
    const created = await apiFetch<CreatedUser>("/admin/users", {
      method: "POST",
      body: JSON.stringify({
        email,
        display_name: email.split("@")[0],
        issue_setup_link: true,
      }),
    });
    userId = created.id;
    emailSent = created.setup_email_sent;
    existingAccount = !emailSent && !created.password_setup_path;
    setupUrl = created.password_setup_path
      ? new URL(created.password_setup_path, window.location.origin).toString()
      : null;
  } catch (cause) {
    if (!(cause instanceof ApiRequestError) || cause.status !== 409) {
      throw cause;
    }
    existingAccount = true;
    userId = await existingUserId(projectId, email);
  }
  await addMember(projectId, userId, roleId);
  return { email, role, existingAccount, setupUrl, emailSent };
}

export function seatsRemaining(
  seatsUsed: number,
  seatsLimit: number | null,
): number | null {
  return seatsLimit === null ? null : Math.max(0, seatsLimit - seatsUsed);
}
