import {
  IconAlertCircle,
  IconCheck,
  IconCopy,
  IconKey,
} from "@tabler/icons-react";
import { useState } from "react";
import { toast } from "sonner";
import { Button } from "@/components/ui/button";
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog";
import { useI18n } from "@/lib/i18n";
import { useConfirm } from "@/providers/ConfirmProvider";
import { ingestUrl, issueGatewayToken } from "./api";

/** Issue the gateway token for a machine telemetry connector. Any previous
 *  token stops working at once, so the action is confirmed first. The token
 *  lives only in this component's state and is shown exactly once, like an
 *  issued API key. */
export function IssueGatewayToken({
  connectorId,
  connectorName,
  onIssued,
}: {
  connectorId: string;
  connectorName: string;
  onIssued: () => void;
}) {
  const { t: i18nT, rich: i18nRich } = useI18n();
  const confirm = useConfirm();
  const [issuing, setIssuing] = useState(false);
  const [issued, setIssued] = useState<{ token: string; url: string } | null>(
    null,
  );
  const [copied, setCopied] = useState(false);

  async function issue() {
    const ok = await confirm({
      title: i18nT("Issue a new gateway token for {name}?", {
        name: connectorName,
      }),
      description: i18nT(
        "Any current token stops working immediately. Update the gateway with the new token right after you copy it.",
      ),
      confirmLabel: i18nT("Issue new token"),
      variant: "destructive",
    });
    if (!ok) return;
    setIssuing(true);
    try {
      const result = await issueGatewayToken(connectorId);
      setIssued({ token: result.token, url: ingestUrl(result.ingest_path) });
      setCopied(false);
      onIssued();
    } catch (err) {
      toast.error(
        err instanceof Error
          ? err.message
          : i18nT("Could not issue a new token."),
      );
    } finally {
      setIssuing(false);
    }
  }

  async function copy(value: string) {
    try {
      await navigator.clipboard.writeText(value);
      setCopied(true);
      window.setTimeout(() => setCopied(false), 2000);
    } catch {
      toast.error(i18nT("Copy failed. Select the value manually."));
    }
  }

  return (
    <>
      <Button
        size="sm"
        variant="outline"
        onClick={() => void issue()}
        disabled={issuing}
        data-testid="issue-gateway-token"
      >
        <IconKey className="h-3.5 w-3.5" />
        {i18nT("Issue gateway token")}
      </Button>
      <Dialog
        open={issued !== null}
        onOpenChange={(open) => {
          if (!open) setIssued(null);
        }}
      >
        <DialogContent data-testid="issued-gateway-token-dialog">
          <DialogHeader>
            <DialogTitle>{i18nT("Save this token now")}</DialogTitle>
            <DialogDescription>
              {i18nT("It will not be shown again.")}
            </DialogDescription>
          </DialogHeader>
          <div className="flex items-start gap-2 rounded border border-amber-500/40 bg-amber-500/10 p-3 text-xs text-amber-700 dark:text-amber-300">
            <IconAlertCircle className="mt-0.5 h-4 w-4 shrink-0" />
            <span>
              {i18nRich(
                "This is the <tag0>{value0}</tag0> the full token is shown. Lodge stores a hash, not the token. If you lose it, issue a new one.",
                {
                  value0: i18nT("only time"),
                  tag0: (chunks) => <strong key="only-time">{chunks}</strong>,
                },
              )}
            </span>
          </div>
          {issued ? (
            <div className="space-y-2">
              <div className="text-xs text-muted-foreground">
                {i18nT("Gateway posts to")}{" "}
                <code className="break-all text-foreground">{issued.url}</code>
              </div>
              <div className="flex items-center gap-2">
                <code
                  className="flex-1 break-all rounded bg-muted px-2 py-1.5 font-mono text-xs"
                  data-testid="issued-gateway-token"
                >
                  {issued.token}
                </code>
                <Button
                  size="sm"
                  variant="outline"
                  onClick={() => void copy(issued.token)}
                >
                  {copied ? (
                    <IconCheck className="h-3.5 w-3.5" />
                  ) : (
                    <IconCopy className="h-3.5 w-3.5" />
                  )}
                  {copied ? i18nT("Copied") : i18nT("Copy")}
                </Button>
              </div>
            </div>
          ) : null}
          <DialogFooter>
            <Button
              onClick={() => setIssued(null)}
              data-testid="dismiss-gateway-token"
            >
              {i18nT("I've saved it")}
            </Button>
          </DialogFooter>
        </DialogContent>
      </Dialog>
    </>
  );
}
