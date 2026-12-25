import { useState } from "react";
import { IconCircleCheck, IconCircleDashed, IconLock } from "@tabler/icons-react";

import { Button } from "@/components/ui/button";
import { useIsSystemAdmin } from "@/hooks/useIsSystemAdmin";
import { useI18n } from "@/lib/i18n";
import { type AIRouteStatus } from "./aiSetupApi";
import { ConnectAIWalkthrough } from "./ConnectAIWalkthrough";
import { PlatformAISetup } from "./PlatformAISetup";
import { useWorkspaceAI } from "./useWorkspaceAI";

/** The workspace's own AI: which chat and search models it uses, on whose key. */
export function AdminAI() {
  const { t: i18nT } = useI18n();
  const { status, setStatus, error, connected } = useWorkspaceAI();
  const [connecting, setConnecting] = useState(false);

  // Each workspace connects its own AI here. The person who runs the
  // installation belongs to no workspace; they set the model it provides.
  const isSystemAdmin = useIsSystemAdmin();

  return (
    <div className="mx-auto max-w-3xl space-y-4 p-6" data-testid="admin-ai">
      <header className="flex flex-wrap items-start justify-between gap-3">
        <div className="min-w-0">
          <h1 className="text-lg font-semibold">{i18nT("AI")}</h1>
          {status ? (
            <p className="text-sm text-muted-foreground">
              {status.customer_only
                ? i18nT(
                    "This organization runs on AI you connect. Your provider bills you directly; Lodge never adds its own AI.",
                  )
                : status.lodge_ai_ready
                  ? i18nT("Lodge provides the AI for this organization.")
                  : i18nT(
                      "Lodge has not set up AI for this organization yet, so chat, search and document indexing are paused. Contact your Lodge administrator to turn it on.",
                    )}
            </p>
          ) : null}
        </div>
        {status?.customer_only ? (
          <Button
            type="button"
            size="sm"
            variant={connected ? "outline" : "default"}
            onClick={() => setConnecting(true)}
            data-testid="admin-ai-connect"
          >
            {connected ? i18nT("Change") : i18nT("Connect your AI")}
          </Button>
        ) : null}
      </header>
      {isSystemAdmin ? (
        <p className="text-sm text-muted-foreground" data-testid="admin-ai-operator">
          {i18nT(
            "Organizations without their own AI use this model. Keys for every provider are under Providers.",
          )}
        </p>
      ) : null}
      {isSystemAdmin ? <PlatformAISetup /> : null}
      {error ? (
        <p role="alert" className="text-sm text-destructive">
          {error}
        </p>
      ) : null}
      {status?.customer_only ? (
        <ul className="divide-y rounded-md border">
          <RouteRow
            title={i18nT("Chat model")}
            purpose={i18nT("Chat, extraction, matching review and agent tasks")}
            route={status.agent}
          />
          <RouteRow
            title={i18nT("Search model")}
            purpose={i18nT("Embeddings for document and record search")}
            route={status.embedding}
            locked={status.embedding.locked}
          />
        </ul>
      ) : null}
      {status && connecting ? (
        <ConnectAIWalkthrough
          status={status}
          onClose={() => setConnecting(false)}
          onSaved={setStatus}
        />
      ) : null}
    </div>
  );
}

function RouteRow({
  title,
  purpose,
  route,
  locked = false,
}: {
  title: string;
  purpose: string;
  route: AIRouteStatus;
  locked?: boolean;
}) {
  const { t: i18nT } = useI18n();
  return (
    <li className="flex items-start gap-3 p-3 text-sm">
      {route.connected ? (
        <IconCircleCheck className="mt-0.5 h-4 w-4 shrink-0 text-emerald-600" aria-hidden />
      ) : (
        <IconCircleDashed className="mt-0.5 h-4 w-4 shrink-0 text-muted-foreground" aria-hidden />
      )}
      <div className="min-w-0 flex-1">
        <p className="font-medium">{title}</p>
        <p className="text-muted-foreground">{purpose}</p>
      </div>
      <div className="min-w-0 text-right">
        <p className="break-words">
          {route.connected && route.model
            ? `${route.provider} ${route.model}`
            : i18nT("Not connected")}
        </p>
        {locked ? (
          <p className="inline-flex items-center gap-1 text-xs text-muted-foreground">
            <IconLock className="h-3 w-3" aria-hidden />
            {i18nT("Model fixed by existing vectors")}
          </p>
        ) : null}
      </div>
    </li>
  );
}
