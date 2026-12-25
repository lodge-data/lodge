import { OpenBillingLink } from "@/components/PlanLimitNotice";
import { useAdminCan } from "@/hooks/useAdminAccess";
import { useI18n } from "@/lib/i18n";
import type { ProjectSetupState } from "./api";
import { InviteForm } from "./InviteForm";
import { seatsRemaining } from "./inviteMember";
import { seatsLine } from "./setupModel";

export function TeamStep({
  projectId,
  setup,
  onInvited,
}: {
  projectId: string;
  setup: ProjectSetupState;
  onInvited: () => void;
}) {
  const { t: i18nT } = useI18n();
  const { can } = useAdminCan();
  const left = seatsRemaining(setup.seats_used, setup.seats_limit);
  const noSeats = left !== null && left <= 0;
  const mayInvite = can("tenant.user.manage");

  return (
    <div className="flex min-w-0 flex-col gap-2">
      <p className="text-xs text-muted-foreground">
        {seatsLine(setup.seats_used, setup.seats_limit, i18nT)}
      </p>
      {noSeats ? (
        <p role="status" className="flex flex-col gap-1 text-xs">
          {i18nT(
            "Every seat on your plan is in use. Free one up or upgrade before inviting someone new.",
          )}
          <OpenBillingLink />
        </p>
      ) : null}
      {!mayInvite ? (
        <p className="text-xs text-muted-foreground">
          {i18nT(
            "Only an organization administrator who can manage users can send invites. Ask one to do this step.",
          )}
        </p>
      ) : null}
      <InviteForm
        projectId={projectId}
        disabled={noSeats || !mayInvite}
        onInvited={onInvited}
      />
    </div>
  );
}
