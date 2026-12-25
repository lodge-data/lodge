import { useState } from "react";
import { IconCircleCheck, IconLoader2 } from "@tabler/icons-react";

import { Button } from "@/components/ui/button";
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog";
import { CopyBlock } from "@/modules/setup/CopyBlock";
import { useI18n } from "@/lib/i18n";
import { usePolledFetch } from "@/hooks/usePolledFetch";
import {
  listRunners,
  runnerInstallCommand,
  type IssuedModelRunner,
  type ModelRunnerRow,
} from "./modelComputeAdminApi";

const POLL_MS = 3_000;

/** Polls the runner until it reports in. Replacing a token clears its presence on the
 * server, so "online" here always means the machine used the token shown now. */
function useRunnerConnection(
  tenantId: string,
  runnerId: string | null,
): { row: ModelRunnerRow | null; failed: boolean } {
  const key = runnerId ? `${tenantId}:${runnerId}` : null;
  // The key whose runner is online and has reported its version; polling stops there.
  const [settledKey, setSettledKey] = useState<string | null>(null);
  const { data, error } = usePolledFetch(
    key,
    async (signal) => {
      const found = (await listRunners(tenantId, signal)).find((item) => item.id === runnerId) ?? null;
      if (found?.online && found.last_seen_version) setSettledKey(key);
      return found;
    },
    key !== null && settledKey === key ? null : POLL_MS,
  );
  return { row: data, failed: error !== null };
}

/** Shows a new runner token once, the command that installs the runner, and whether it has connected. */
export function InstallRunnerDialog({
  tenantId,
  issued,
  onClose,
}: {
  tenantId: string;
  issued: IssuedModelRunner | null;
  onClose: () => void;
}) {
  const { t: i18nT } = useI18n();
  const { row: connection, failed } = useRunnerConnection(tenantId, issued?.id ?? null);
  const online = Boolean(connection?.online);
  return (
    <Dialog open={issued !== null} onOpenChange={(open) => !open && onClose()}>
      <DialogContent className="sm:max-w-2xl" data-testid="install-runner-dialog">
        <DialogHeader>
          <DialogTitle>{i18nT("Install the runner on {value0}", { value0: issued?.name ?? "" })}</DialogTitle>
          <DialogDescription>
            {i18nT("Copy the token now. Lodge stores only a fingerprint of it and cannot show it again.")}
          </DialogDescription>
        </DialogHeader>
        {issued ? (
          <ol className="grid list-decimal gap-3 pl-5 text-xs">
            <li className="grid gap-1.5" data-testid="issued-runner-token">
              <span>{i18nT("Copy the runner token.")}</span>
              <CopyBlock label={i18nT("Runner token")} text={issued.token} />
            </li>
            <li className="grid gap-1.5" data-testid="runner-install-command">
              <span>
                {i18nT(
                  "On the machine, run this command and paste the token when it asks. It needs Linux with systemd, Python 3.11 or later, and sudo.",
                )}
              </span>
              <CopyBlock
                label={i18nT("Install command")}
                text={runnerInstallCommand(window.location.origin, issued.labels)}
              />
            </li>
            <li className="flex min-w-0 items-center gap-2" role="status" data-testid="runner-connection-status">
              {online ? (
                <>
                  <IconCircleCheck className="h-4 w-4 shrink-0 text-emerald-600 dark:text-emerald-400" aria-hidden />
                  <span>
                    {connection?.last_seen_version
                      ? i18nT("Connected. Runner version {value0}.", { value0: connection.last_seen_version })
                      : i18nT("Connected.")}
                  </span>
                </>
              ) : (
                <>
                  <IconLoader2 className="h-4 w-4 shrink-0 animate-spin text-muted-foreground" aria-hidden />
                  <span className="text-muted-foreground">
                    {failed
                      ? i18nT("Could not check the connection. Retrying.")
                      : i18nT("Waiting for the machine to connect. You can close this; the machine list shows when it does.")}
                  </span>
                </>
              )}
            </li>
          </ol>
        ) : null}
        <DialogFooter>
          <Button onClick={onClose} data-testid="install-runner-done">
            {i18nT("Done")}
          </Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  );
}
