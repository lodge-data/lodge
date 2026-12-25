import type { ConnectorTypeSpec } from "@/api/types";
import { Pill } from "@/components/ui/pill";
import { defineSourceText } from "@/lib/i18n";
import { ConnectorLogo } from "@/modules/admin/connectors/ConnectorLogo";
import { connectionsHref } from "../connectionLinks";
import { ScopeBadge } from "./connectionScope";
import { loginProblem } from "./loginProblem";
import { scopeSummary } from "./scopeSummary";
import { SignedInAs } from "./SignedInAs";
import { SignInAgainButton } from "./SignInAgain";
import { loginStatus } from "./sourceStatus";
import type { LoginGroup } from "./syncInventory";

/**
 * Who a group of connections signs in as, and who may use that login. A login
 * the viewer can open links to it; connections holding their own key say so.
 */
export function LoginHeader({
  group,
  provider,
  spec,
  projectId,
  projectNames,
  syncing,
  onOpenAccount,
}: {
  group: LoginGroup;
  provider: string;
  spec: ConnectorTypeSpec | undefined;
  projectId: string;
  projectNames: Map<string, string>;
  /** How many of its connections are syncing after signing in again. */
  syncing: number;
  onOpenAccount: (accountId: string) => void;
}) {
  const { account } = group;
  const status = account ? loginStatus(account) : undefined;
  const broken =
    account !== undefined &&
    loginProblem(account, provider, [...group.synced, ...group.idle]) !== null;
  return (
    <div className="flex flex-wrap items-center gap-x-4 gap-y-1.5 border-b bg-surface-raised px-3 py-2 text-sm">
      <span className="flex min-w-0 items-center gap-2">
        <ConnectorLogo connectorType={group.connectorType} size={18} />
        {account ? (
          <button
            className="min-w-0 break-words text-left font-semibold hover:underline focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring"
            onClick={() => onOpenAccount(account.id)}
          >
            {account.display_name === provider
              ? provider
              : defineSourceText("{value0} · {value1}", {
                  value0: provider,
                  value1: account.display_name,
                })}
          </button>
        ) : (
          <span className="font-semibold">{provider}</span>
        )}
      </span>
      {account ? (
        <SignedInAs
          name={account.owner_name}
          login={account.provider_login}
          provider={provider}
          isYou={account.is_owner}
        />
      ) : group.accountId ? (
        <SignedInAs name={null} provider={provider} />
      ) : (
        <span className="text-xs text-muted-foreground">
          {defineSourceText("Each connection holds its own sign-in")}
        </span>
      )}
      {account && (
        <ScopeBadge
          scope={scopeSummary(account, {
            ownerName: account.owner_name,
            isOwner: account.is_owner,
            projectNames,
          })}
        />
      )}
      {status && <Pill tone={status.tone}>{status.label}</Pill>}
      {syncing > 0 && (
        <Pill tone="accent">
          {syncing === 1
            ? defineSourceText("Syncing 1 connection")
            : defineSourceText("Syncing {value0} connections", { value0: syncing })}
        </Pill>
      )}
      {account && (
        <span className="ml-auto">
          <SignInAgainButton
            account={account}
            spec={spec}
            projectId={projectId}
            returnTo={connectionsHref(projectId)}
            variant={broken ? "default" : "outline"}
            size="sm"
          />
        </span>
      )}
    </div>
  );
}
