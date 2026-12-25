import { IconAlertTriangle, IconRefresh } from "@tabler/icons-react";

import type { ConnectorTypeSpec } from "@/api/types";
import { Button } from "@/components/ui/button";
import { defineSourceText } from "@/lib/i18n";
import type { ConnectedAccount } from "@/modules/admin/connectors/connectorSetup/types";
import { goToSignIn, signInAgainUrl } from "../signInAgain";
import { canSignInAgain } from "./loginProblem";

type Account = Pick<ConnectedAccount, "id" | "connector_type" | "is_owner" | "owner_name">;

/** Refreshes this login in place at the provider, then returns to `returnTo` and syncs. */
export function SignInAgainButton({
  account,
  spec,
  projectId,
  returnTo,
  variant = "outline",
  size,
}: {
  account: Account;
  spec: ConnectorTypeSpec | undefined;
  projectId: string;
  returnTo: string;
  variant?: "default" | "outline";
  size?: "sm";
}) {
  if (!canSignInAgain(account, spec)) return null;
  return (
    <Button
      variant={variant}
      size={size}
      onClick={(event) => {
        event.stopPropagation();
        goToSignIn(
          signInAgainUrl({
            connectorType: account.connector_type,
            accountId: account.id,
            projectId,
            returnTo,
          }),
        );
      }}
    >
      <IconRefresh className="size-4" />
      {defineSourceText("Sign in again")}
    </Button>
  );
}

/** What is wrong with a login, with its fix beside it: sign in again, or ask its owner to. */
export function LoginProblemBanner({
  problem,
  account,
  spec,
  projectId,
  returnTo,
}: {
  problem: string;
  account: Account;
  spec: ConnectorTypeSpec | undefined;
  projectId: string;
  returnTo: string;
}) {
  const fixable = canSignInAgain(account, spec);
  return (
    <div
      role="alert"
      className="flex flex-wrap items-center gap-3 rounded-lg border border-destructive/40 bg-destructive/5 p-3 text-sm"
    >
      <IconAlertTriangle className="size-4 shrink-0 text-destructive" />
      <span className="min-w-0 flex-1">
        {problem}{" "}
        {fixable
          ? defineSourceText("Signing in again fixes every connection on it.")
          : defineSourceText("Ask {value0} to sign in again.", {
              value0: account.owner_name ?? defineSourceText("its owner"),
            })}
      </span>
      <SignInAgainButton
        account={account}
        spec={spec}
        projectId={projectId}
        returnTo={returnTo}
        variant="default"
        size="sm"
      />
    </div>
  );
}
