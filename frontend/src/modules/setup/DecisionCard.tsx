import { useState } from "react";

import { OpenBillingLink } from "@/components/PlanLimitNotice";
import { Button } from "@/components/ui/button";
import { defineText, useI18n, type LocalizedText } from "@/lib/i18n";
import { useAdminCan } from "@/hooks/useAdminAccess";
import { AccessChangeCard } from "./AccessChangeCard";
import { ConnectCard } from "@/modules/connections/ConnectCard";
import {
  answerInputRequest,
  dismissInputRequest,
  type InputRequest,
} from "./api";
import { cellText, defaultOptionIndex, exampleTable } from "./decisionAnswers";
import { FIELD_CLASS } from "./fieldStyles";
import { InviteForm } from "./InviteForm";
import type { InviteRole } from "./inviteMember";

const ASKED_BY: Record<InputRequest["requested_via"], LocalizedText> = {
  in_app_agent: defineText("Asked by Lodge's agent"),
  api_key: defineText("Asked by your coding agent"),
  mcp: defineText("Asked by your AI assistant"),
  session: defineText("Asked in Lodge"),
};

interface DecisionCardProps {
  projectId: string;
  request: InputRequest;
  highlighted: boolean;
  /** Seats left for new people, or null when the plan has no limit. */
  seatsLeft: number | null;
  /** Whether the viewer may answer or dismiss (agent.tool.write). Plain
   * members can read cards but the server refuses their answers. */
  canAnswer: boolean;
  /** Called after the server accepted an answer or a dismissal. */
  onResolved: (request: InputRequest) => void;
  /** Keep this card on screen after its decision, until onResolved. */
  onHold?: (request: InputRequest) => void;
}

function ExamplesTable({ payload }: { payload: InputRequest["payload"] }) {
  const table = exampleTable(payload);
  if (!table) return null;
  return (
    <div className="overflow-x-auto rounded border border-border/60">
      <table className="w-full min-w-0 border-collapse text-xs">
        <thead className="bg-muted/40 text-left text-muted-foreground">
          <tr>
            {table.columns.map((column) => (
              <th key={column.key} className="px-2 py-1 font-medium">
                {column.label}
              </th>
            ))}
          </tr>
        </thead>
        <tbody>
          {table.rows.map((row, index) => (
            <tr key={index} className="border-t border-border/60 align-top">
              {table.columns.map((column) => (
                <td key={column.key} className="min-w-0 break-words px-2 py-1">
                  {cellText(row[column.key])}
                </td>
              ))}
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}

/** One decision an agent is waiting on. The answer goes to the server as the
 * person's own session, never through the agent. */
export function DecisionCard({
  projectId,
  request,
  highlighted,
  seatsLeft,
  canAnswer,
  onResolved,
  onHold,
}: DecisionCardProps) {
  const { t: i18nT } = useI18n();
  const { can } = useAdminCan();
  const [choice, setChoice] = useState(() =>
    defaultOptionIndex(request.options, request.default_value),
  );
  const [text, setText] = useState(() =>
    typeof request.default_value === "string" ? request.default_value : "",
  );
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const connectionKey = `lodge.setup.connection.${projectId}.${request.id}`;
  const [connectedId, setConnectedId] = useState<string | null>(() => {
    try {
      return window.sessionStorage.getItem(connectionKey);
    } catch {
      return null;
    }
  });

  function rememberConnection(connectorId: string | null) {
    setConnectedId(connectorId);
    try {
      if (connectorId)
        window.sessionStorage.setItem(connectionKey, connectorId);
      else window.sessionStorage.removeItem(connectionKey);
    } catch {
      // The answer can still be retried while this card remains open.
    }
  }

  async function send(answer: unknown) {
    if (busy) return;
    setBusy(true);
    setError(null);
    try {
      const resolved = await answerInputRequest(projectId, request.id, answer);
      if (request.kind === "connect") rememberConnection(null);
      onResolved(resolved);
    } catch (cause) {
      setError(
        cause instanceof Error
          ? cause.message
          : i18nT("Your answer was not saved. Try again."),
      );
      setBusy(false);
    }
  }

  async function dismiss() {
    if (busy) return;
    setBusy(true);
    setError(null);
    try {
      const resolved = await dismissInputRequest(projectId, request.id);
      if (request.kind === "connect") rememberConnection(null);
      onResolved(resolved);
    } catch (cause) {
      setError(
        cause instanceof Error
          ? cause.message
          : i18nT("This was not dismissed. Try again."),
      );
      setBusy(false);
    }
  }

  const inviteRole: InviteRole =
    request.payload.role === "admin" ? "admin" : "member";
  const inviteEmail =
    typeof request.payload.email === "string" ? request.payload.email : "";
  const noSeats = seatsLeft !== null && seatsLeft <= 0;
  const accessChangeId =
    typeof request.payload.access_change_set_id === "string"
      ? request.payload.access_change_set_id
      : null;

  return (
    <section
      id={`input-request-${request.id}`}
      data-testid="decision-card"
      data-kind={request.kind}
      data-highlighted={highlighted ? "true" : "false"}
      aria-label={request.title}
      className={`flex min-w-0 flex-col gap-2.5 px-3.5 py-3 ${
        highlighted ? "selection-glass" : "bg-card"
      }`}
    >
      <div className="flex min-w-0 flex-wrap items-center gap-2">
        <h3 className="min-w-0 break-words text-[13px] font-semibold text-foreground">
          {request.title}
        </h3>
        <span className="inline-flex shrink-0 items-center rounded border selection-tint px-1.5 py-0.5 text-caption font-medium text-muted-foreground">
          {i18nT(ASKED_BY[request.requested_via])}
        </span>
      </div>
      {/* An access change's review shows its own summary, so the card body would repeat it. */}
      {request.body && accessChangeId === null ? (
        <p className="whitespace-pre-wrap break-words text-xs text-muted-foreground">
          {request.body}
        </p>
      ) : null}

      {accessChangeId !== null ? (
        <AccessChangeCard
          projectId={projectId}
          request={request}
          changeId={accessChangeId}
          onResolved={onResolved}
          onHold={onHold}
        />
      ) : canAnswer ? (
        <>
          {request.kind === "choose" ? (
            <fieldset className="flex min-w-0 flex-col gap-1.5">
              <legend className="sr-only">{request.title}</legend>
              {request.options.map((option, index) => (
                <label
                  key={index}
                  className={`flex min-w-0 cursor-pointer items-start gap-2.5 rounded-md border px-2.5 py-2 text-xs transition-all ${
                    choice === index
                      ? "selection-glass text-foreground"
                      : "border-border/70 bg-transparent hover:border-selection-border hover:bg-selection-fill"
                  }`}
                >
                  <input
                    type="radio"
                    name={`choice-${request.id}`}
                    checked={choice === index}
                    onChange={() => setChoice(index)}
                    className="mt-0.5"
                  />
                  <span className="min-w-0 break-words font-medium">
                    {option.label}
                    {option.description ? (
                      <span className="block text-xs font-normal text-muted-foreground">
                        {option.description}
                      </span>
                    ) : null}
                  </span>
                </label>
              ))}
            </fieldset>
          ) : null}

          {request.kind === "confirm" ? (
            <ExamplesTable payload={request.payload} />
          ) : null}

          {request.kind === "free_text" ? (
            <textarea
              rows={3}
              value={text}
              disabled={busy}
              onChange={(event) => setText(event.target.value)}
              aria-label={request.title}
              className={FIELD_CLASS}
            />
          ) : null}

          {request.kind === "invite" ? (
            can("tenant.user.manage") ? (
              <>
                {noSeats ? (
                  <p className="flex flex-col gap-1 text-xs text-muted-foreground">
                    {i18nT(
                      "Every seat on your plan is in use. Free one up or upgrade before inviting someone new.",
                    )}
                    <OpenBillingLink />
                  </p>
                ) : null}
                <InviteForm
                  projectId={projectId}
                  initialEmail={inviteEmail}
                  initialRole={inviteRole}
                  disabled={noSeats}
                  onInvited={(outcome) =>
                    send({ email: outcome.email, role: outcome.role })
                  }
                />
              </>
            ) : (
              <p className="text-xs text-muted-foreground">
                {i18nT(
                  "Only an organization administrator who can manage users can send this invite. Ask one to answer this card.",
                )}
              </p>
            )
          ) : null}

          {request.kind === "connect" && request.connector_type ? (
            <ConnectCard
              projectId={projectId}
              connectorType={request.connector_type}
              requireBackground={request.payload.require_background === true}
              onConnected={(connectorId) => {
                rememberConnection(connectorId);
                void send({
                  connected: true,
                  connector_type: request.connector_type,
                  connector_id: connectorId,
                });
              }}
            />
          ) : null}

          {error ? (
            <div role="alert" className="break-words text-xs text-destructive">
              {error}
            </div>
          ) : null}

          <div className="flex flex-wrap items-center gap-1.5 pt-0.5">
            {request.kind === "choose" ? (
              <Button
                size="sm"
                disabled={busy || choice < 0}
                onClick={() => void send(request.options[choice].value)}
                className="rounded-md"
              >
                {i18nT("Send answer")}
              </Button>
            ) : null}
            {request.kind === "confirm" ? (
              <>
                <Button
                  size="sm"
                  disabled={busy}
                  onClick={() => void send(true)}
                  className="rounded-md"
                >
                  {i18nT("Confirm")}
                </Button>
                <Button
                  size="sm"
                  variant="outline"
                  disabled={busy}
                  onClick={() => void send(false)}
                  className="rounded-md"
                >
                  {i18nT("Decline")}
                </Button>
              </>
            ) : null}
            {request.kind === "free_text" ? (
              <Button
                size="sm"
                disabled={busy || text.trim() === ""}
                onClick={() => void send(text.trim())}
                className="rounded-md"
              >
                {i18nT("Send answer")}
              </Button>
            ) : null}
            {request.kind === "connect" && connectedId ? (
              <Button
                size="sm"
                disabled={busy}
                onClick={() =>
                  void send({
                    connected: true,
                    connector_type: request.connector_type,
                    connector_id: connectedId,
                  })
                }
                className="rounded-md"
              >
                {i18nT("Finish connecting")}
              </Button>
            ) : null}
            <Button
              size="sm"
              variant="ghost"
              disabled={busy}
              onClick={() => void dismiss()}
              className="rounded-md text-muted-foreground"
            >
              {i18nT("Dismiss")}
            </Button>
          </div>
        </>
      ) : (
        <p className="text-xs text-muted-foreground">
          {i18nT("Only editors and admins can answer this.")}
        </p>
      )}
    </section>
  );
}
