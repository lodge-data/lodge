import { IconMail } from "@tabler/icons-react";
import { useEffect, useState } from "react";
import { toast } from "sonner";
import { extractErrorMessage } from "@/api/response";
import { Button } from "@/components/ui/button";
import {
  Dialog,
  DialogContent,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog";
import { Input } from "@/components/ui/input";
import { Separator } from "@/components/ui/separator";
import { useAdminCan } from "@/hooks/useAdminAccess";
import { useI18n } from "@/lib/i18n";
import { SetupLinkBanner } from "@/modules/admin/UserManagementComponents";
import { setupLinkUrl, useCopySetupLink } from "@/modules/admin/setupLink";
import type { SetupLinkState } from "@/modules/admin/userManagementTypes";
import { nativeSelectCls } from "@/modules/custom-fields/styles";
import {
  addMember,
  inviteNewMember,
  lookupMemberCandidates,
  type ProjectMemberUserLookup,
  type ProjectRole,
} from "@/modules/members/api";
import { isValidEmail } from "@/modules/setup/inviteMember";
import { useAuth } from "@/providers/AuthProvider";

/** Who the dialog will add: someone with an account, or a new person to
 * invite by email. */
type Pick =
  | { kind: "existing"; user: ProjectMemberUserLookup }
  | { kind: "invite"; email: string };

/** The debounced user search: which term it answered, and with what. */
type Lookup =
  | { term: string; rows: ProjectMemberUserLookup[] }
  | { error: string };

interface AddMemberDialogProps {
  open: boolean;
  onClose: () => void;
  projectId: string;
  /** Tenant the project belongs to; null while the project is unknown. */
  projectTenantId: string | null;
  roles: ProjectRole[];
  /** Lower-cased emails already on the project, so typing one does not
   * offer an invite that the server would reject as a duplicate. */
  memberEmails: ReadonlySet<string>;
  /** Membership changed; the page reloads its list. */
  onMembersChanged: () => void;
}

export function AddMemberDialog({ open, onClose, ...formProps }: AddMemberDialogProps) {
  // DialogContent mounts its children only while open, so every opening
  // starts the form from fresh state and a member-list reload behind an
  // open dialog never resets it.
  return (
    <Dialog open={open} onOpenChange={(o) => !o && onClose()}>
      <DialogContent>
        <AddMemberForm onClose={onClose} {...formProps} />
      </DialogContent>
    </Dialog>
  );
}

function AddMemberForm({
  onClose,
  projectId,
  projectTenantId,
  roles,
  memberEmails,
  onMembersChanged,
}: Omit<AddMemberDialogProps, "open">) {
  const { t: i18nT } = useI18n();
  const canInvite = useCanInviteInto(projectTenantId);
  const copySetupLink = useCopySetupLink();
  const [userSearch, setUserSearch] = useState("");
  const [lookup, setLookup] = useState<Lookup | null>(null);
  const [pick, setPick] = useState<Pick | null>(null);
  const [inviteName, setInviteName] = useState("");
  const [chosenRoleId, setChosenRoleId] = useState("");
  const [submitting, setSubmitting] = useState(false);
  const [setupLink, setSetupLink] = useState<SetupLinkState | null>(null);
  const roleId = roles.some((role) => role.id === chosenRoleId)
    ? chosenRoleId
    : (roles[0]?.id ?? "");

  useEffect(() => {
    if (pick) return;
    const term = userSearch.trim();
    if (term.length < 2) {
      setLookup(null);
      return;
    }
    let cancelled = false;
    const timer = window.setTimeout(() => {
      void (async () => {
        try {
          const rows = await lookupMemberCandidates(projectId, term);
          if (!cancelled) setLookup({ term, rows });
        } catch (e) {
          if (!cancelled)
            setLookup({ error: extractErrorMessage(e, "Unable to search users") });
        }
      })();
    }, 250);
    return () => {
      cancelled = true;
      window.clearTimeout(timer);
    };
  }, [pick, projectId, userSearch]);

  const term = userSearch.trim();
  const termEmail = term.toLowerCase();
  // Rows answer the typed term only once the debounced lookup for it has
  // returned; until then no invite is offered for someone who may already
  // have an account.
  const settled = lookup && "term" in lookup && lookup.term === term ? lookup : null;
  const matches = settled?.rows ?? [];
  const searchIsEmail = isValidEmail(term);
  const alreadyMember = searchIsEmail && memberEmails.has(termEmail);
  const offerInvite =
    canInvite &&
    searchIsEmail &&
    !alreadyMember &&
    settled !== null &&
    !matches.some((user) => user.email.toLowerCase() === termEmail);

  const clearPick = () => {
    setPick(null);
    setUserSearch("");
    setInviteName("");
  };

  const submitExisting = async (user: ProjectMemberUserLookup) => {
    await addMember(projectId, user.id, roleId);
    toast.success(i18nT("Added {value0}", { value0: user.email }));
    onMembersChanged();
    onClose();
  };

  const submitInvite = async (email: string) => {
    const result = await inviteNewMember(projectId, {
      email,
      displayName: inviteName.trim() || email.split("@")[0],
      roleId,
    });
    onMembersChanged();
    if (result.setup_email_sent) {
      toast.success(i18nT("Invite emailed to {value0}", { value0: result.email }));
      onClose();
      return;
    }
    if (!result.password_setup_path && !result.setup_email_error) {
      toast.success(i18nT("Added {value0}", { value0: result.email }));
      onClose();
      return;
    }
    // No email went out: stay open on the setup link so the admin can hand
    // it over, and say why when a send was attempted.
    if (result.setup_email_error) {
      toast.error(
        i18nT("Setup email failed: {value0}", { value0: result.setup_email_error }),
      );
    }
    const url = result.password_setup_path
      ? setupLinkUrl(result.password_setup_path)
      : null;
    setSetupLink({
      email: result.email,
      url,
      expires_at: result.password_setup_expires_at ?? "",
      emailSent: false,
    });
    if (url) await copySetupLink(url);
  };

  const submit = async () => {
    if (!pick) return;
    setSubmitting(true);
    try {
      if (pick.kind === "existing") await submitExisting(pick.user);
      else await submitInvite(pick.email);
    } catch (e) {
      toast.error(
        extractErrorMessage(
          e,
          pick.kind === "invite" ? "Failed to invite user" : "Failed to add member",
        ),
      );
    } finally {
      setSubmitting(false);
    }
  };

  if (setupLink) {
    return (
      <>
        <DialogHeader>
          <DialogTitle>{i18nT("Invite created")}</DialogTitle>
        </DialogHeader>
        <p className="text-sm text-muted-foreground">
          {i18nT(
            "{value0} was added to this project. Send them this link so they can set a password and sign in.",
            { value0: setupLink.email },
          )}
        </p>
        <SetupLinkBanner link={setupLink} onCopy={copySetupLink} />
        <DialogFooter>
          <Button onClick={onClose}>{i18nT("Done")}</Button>
        </DialogFooter>
      </>
    );
  }

  const [idleLabel, busyLabel] =
    pick?.kind === "invite"
      ? [i18nT("Send invite"), i18nT("Inviting…")]
      : [i18nT("Add"), i18nT("Adding…")];
  let hint: { text: string; error?: boolean } | null = null;
  if (lookup && "error" in lookup) {
    hint = { text: lookup.error, error: true };
  } else if (alreadyMember) {
    hint = { text: i18nT("That person is already a member of this project.") };
  } else if (settled && matches.length === 0 && !offerInvite) {
    hint = {
      text: !canInvite
        ? i18nT(
            "No available users match that search. An organization admin can invite new people.",
          )
        : !searchIsEmail
          ? i18nT(
              "No available users match that search. Enter a full email address to invite someone new.",
            )
          : i18nT("No available users match that search."),
    };
  }

  return (
    <>
      <DialogHeader>
        <DialogTitle>{i18nT("Add member")}</DialogTitle>
      </DialogHeader>
      <div className="space-y-3">
        <div>
          <label
            className="mb-1 block text-xs font-medium"
            htmlFor="member-user-search"
          >
            {i18nT("User")}
          </label>
          {pick ? (
            <div className="flex items-center justify-between gap-3 rounded border border-border bg-muted/20 px-3 py-2 text-sm">
              <div className="min-w-0">
                <div className="truncate font-medium">
                  {pick.kind === "existing"
                    ? (pick.user.display_name ?? pick.user.email)
                    : pick.email}
                </div>
                <div className="truncate text-xs text-muted-foreground">
                  {pick.kind === "existing"
                    ? pick.user.email
                    : i18nT("New user. They will get a link to set a password.")}
                </div>
              </div>
              <Button size="sm" variant="ghost" onClick={clearPick}>
                {i18nT("Change")}
              </Button>
            </div>
          ) : (
            <div className="relative">
              <Input
                id="member-user-search"
                value={userSearch}
                onChange={(e) => setUserSearch(e.target.value)}
                placeholder={
                  canInvite
                    ? i18nT("Search by name, or enter an email to invite")
                    : i18nT("Search by name or email")
                }
                autoFocus
              />
              {(matches.length > 0 || offerInvite) && (
                <ul className="absolute left-0 right-0 z-20 mt-1 max-h-56 overflow-auto rounded border border-border bg-card text-sm shadow">
                  {matches.map((user) => (
                    <li key={user.id}>
                      <button
                        type="button"
                        onClick={() => setPick({ kind: "existing", user })}
                        className="block w-full px-3 py-2 text-left hover:bg-surface-hover"
                      >
                        <span className="font-medium">
                          {user.display_name ?? user.email}
                        </span>
                        {user.display_name && (
                          <span className="ml-2 text-xs text-muted-foreground">
                            {user.email}
                          </span>
                        )}
                      </button>
                    </li>
                  ))}
                  {offerInvite && (
                    <li className={matches.length > 0 ? "border-t border-border" : ""}>
                      <button
                        type="button"
                        onClick={() => setPick({ kind: "invite", email: term })}
                        className="flex w-full items-center gap-2 px-3 py-2 text-left hover:bg-surface-hover"
                      >
                        <IconMail size={14} className="shrink-0 text-muted-foreground" />
                        <span className="min-w-0 truncate">
                          {i18nT("Invite {value0} as a new user", { value0: term })}
                        </span>
                      </button>
                    </li>
                  )}
                </ul>
              )}
              {hint && (
                <div
                  className={`mt-1 text-xs ${hint.error ? "text-destructive" : "text-muted-foreground"}`}
                >
                  {hint.text}
                </div>
              )}
            </div>
          )}
        </div>
        {pick?.kind === "invite" && (
          <div>
            <label
              className="mb-1 block text-xs font-medium"
              htmlFor="member-invite-name"
            >
              {i18nT("Display name")}
            </label>
            <Input
              id="member-invite-name"
              value={inviteName}
              placeholder={pick.email.split("@")[0]}
              onChange={(e) => setInviteName(e.target.value)}
            />
          </div>
        )}
        <div>
          <label className="mb-1 block text-xs font-medium" htmlFor="member-role">
            {i18nT("Role")}
          </label>
          <select
            id="member-role"
            className={nativeSelectCls}
            value={roleId}
            onChange={(e) => setChosenRoleId(e.target.value)}
          >
            {roles.map((role) => (
              <option key={role.id} value={role.id}>
                {role.name}
              </option>
            ))}
          </select>
        </div>
      </div>
      <Separator />
      <DialogFooter>
        <Button variant="ghost" onClick={onClose}>
          {i18nT("Cancel")}
        </Button>
        <Button onClick={submit} disabled={submitting || !pick || !roleId}>
          {submitting ? busyLabel : idleLabel}
        </Button>
      </DialogFooter>
    </>
  );
}

/** Whether POST /admin/users would create an account in this project's
 * tenant for the caller. It needs tenant.user.manage, and the account lands
 * in the caller's home tenant unless they are a system admin (who scopes to
 * the project's tenant), so a guest administering another tenant's project
 * is not offered an invite the server would refuse. */
function useCanInviteInto(projectTenantId: string | null): boolean {
  const { user } = useAuth();
  const admin = useAdminCan();
  if (!projectTenantId || !admin.can("tenant.user.manage")) return false;
  return admin.systemAdmin || (user?.tenant_id ?? null) === projectTenantId;
}
