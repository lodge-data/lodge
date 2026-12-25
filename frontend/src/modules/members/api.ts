import { apiFetch } from "@/api/client";

export interface ProjectRole {
  id: string;
  name: string;
  builtin: boolean;
}

export interface ProjectMember {
  id: string | null;
  user_id: string;
  email: string | null;
  display_name: string | null;
  role: "member" | "admin";
  role_id: string | null;
  role_name: string;
  is_owner: boolean;
  added_by: string | null;
  added_at: string | null;
}

export interface ProjectMemberList {
  members: ProjectMember[];
  roles: Array<"member" | "admin">;
  role_options: ProjectRole[];
}

export interface ProjectMemberUserLookup {
  id: string;
  email: string;
  display_name: string | null;
}

export async function listMembers(
  projectId: string,
): Promise<ProjectMemberList> {
  return apiFetch<ProjectMemberList>(`/projects/${projectId}/members`);
}

/** Outcome of inviting someone who has no account yet. The setup path is
 * present only when the link was not emailed (copy-the-link flow). */
export interface InvitedMember {
  email: string;
  password_setup_path: string | null;
  password_setup_expires_at: string | null;
  setup_email_sent: boolean;
  setup_email_error: string | null;
}

/** Create the account and grant it this project role in one request, so a
 * person is never left with an account but no project. The account lands in
 * the project's tenant (the ambient X-Tenant-Id on project pages). Needs the
 * tenant.user.manage capability as well as project.member.manage. */
export async function inviteNewMember(
  projectId: string,
  invite: { email: string; displayName: string; roleId: string },
): Promise<InvitedMember> {
  return apiFetch<InvitedMember>("/admin/users", {
    method: "POST",
    body: JSON.stringify({
      email: invite.email,
      display_name: invite.displayName,
      projects: [{ project_id: projectId, role_id: invite.roleId }],
    }),
  });
}

export async function lookupMemberCandidates(
  projectId: string,
  search: string,
): Promise<ProjectMemberUserLookup[]> {
  return apiFetch<ProjectMemberUserLookup[]>(
    `/projects/${projectId}/members/user-lookup?search=${encodeURIComponent(search)}`,
  );
}

export async function addMember(
  projectId: string,
  userId: string,
  roleId: string,
): Promise<ProjectMember> {
  return apiFetch<ProjectMember>(`/projects/${projectId}/members`, {
    method: "POST",
    body: JSON.stringify({ user_id: userId, role_id: roleId }),
  });
}

export async function setMemberRole(
  projectId: string,
  userId: string,
  roleId: string,
): Promise<ProjectMember> {
  return apiFetch<ProjectMember>(`/projects/${projectId}/members/${userId}`, {
    method: "PATCH",
    body: JSON.stringify({ role_id: roleId }),
  });
}

export async function removeMember(
  projectId: string,
  userId: string,
): Promise<void> {
  await apiFetch<void>(`/projects/${projectId}/members/${userId}`, {
    method: "DELETE",
  });
}
