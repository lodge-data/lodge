import { defineSourceText as i18nT } from "@/lib/i18n";
import { useEffect, useState } from "react";
import { Button } from "@/components/ui/button";
import {
  accessRequest,
  messageOf,
  type AccessContext,
  type Options,
} from "./api";
import {
  CheckMatches,
  CheckVerdict,
  type Answer,
  type Match,
} from "./CheckResult";
import { running, useAccessJob } from "./jobState";
import { Field, fieldClass } from "@/components/ui/field";
import { Detail, Pane } from "@/components/ui/page-header";
import { ErrorNote, Section } from "@/components/ui/section";

export function AccessCheck({
  context,
  options,
  principalId,
  principalKind = "user",
  onPick,
  linkTarget = false,
}: {
  context: AccessContext;
  options: Options;
  principalId?: string;
  principalKind?: string;
  onPick?: (record: Match) => void;
  /** Search only live records a person can be linked to. */
  linkTarget?: boolean;
}) {
  const [recipientKind, setRecipientKind] = useState(principalKind);
  const recipients =
    options[
      recipientKind === "guest"
        ? "guests"
        : recipientKind === "service_account"
          ? "service_accounts"
          : "users"
    ];
  const [person, setPerson] = useState(
    principalId ?? options.users[0]?.id ?? "",
  );
  const [kind, setKind] = useState("entity");
  const [query, setQuery] = useState("");
  const [jobId, setJobId] = useState<string | null>(null);
  const [error, setError] = useState("");
  const { job, error: jobError } = useAccessJob(context, jobId);
  const answer = job?.result as unknown as Answer | undefined;
  useEffect(() => {
    if (principalId) setPerson(principalId);
  }, [principalId]);
  const [pickedName, setPickedName] = useState("");
  const check = async (record?: string, offset = 0) => {
    setError("");
    try {
      const data = await accessRequest<{ job_id: string }>(
        context,
        "/check",
        "POST",
        {
          principal_kind: recipientKind,
          principal_id: person,
          asset_kind: kind,
          ...(record
            ? { record_id: record }
            : { query, offset, link_target: linkTarget }),
        },
      );
      setJobId(data.job_id);
    } catch (e) {
      setError(messageOf(e));
    }
  };
  const embedded = onPick !== undefined;
  const recordField = (
    <Field
      label={i18nT("Record")}
      help={
        embedded
          ? undefined
          : i18nT("Type part of a name, then pick the record from the matches.")
      }
      className="min-w-0 flex-1"
    >
      <input
        className={fieldClass}
        aria-label={i18nT("Find record")}
        placeholder={i18nT("Find a record by name")}
        value={query}
        onChange={(e) => setQuery(e.target.value)}
        required
      />
    </Field>
  );
  const status = (
    <>
      <ErrorNote>{error || jobError}</ErrorNote>
      <ErrorNote>{job?.error}</ErrorNote>
      {job && running(job) && (
        <div className="flex items-center gap-2 text-xs text-muted-foreground">
          <span>
            {job.status === "queued"
              ? i18nT("Waiting to check access")
              : i18nT("Checking access")}
          </span>
          <Button
            type="button"
            size="sm"
            variant="ghost"
            onClick={async () => {
              try {
                await accessRequest(context, `/jobs/${job.id}/cancel`, "POST");
              } catch (e) {
                setError(messageOf(e));
              }
            }}
          >
            {i18nT("Cancel")}
          </Button>
        </div>
      )}
      {answer?.decision === "choose" && (
        <CheckMatches
          answer={answer}
          onPick={(record) => {
            if (onPick) return onPick(record);
            setPickedName(record.name);
            void check(record.id);
          }}
          onPage={(offset) => void check(undefined, offset)}
        />
      )}
    </>
  );
  if (embedded)
    return (
      <div className="grid gap-3">
        <form
          className="flex items-end gap-2"
          onSubmit={(event) => {
            event.preventDefault();
            void check();
          }}
        >
          {recordField}
          <Button size="sm" disabled={running(job)}>
            {i18nT("Search")}
          </Button>
        </form>
        {status}
      </div>
    );
  return (
    <Pane>
      <Detail>
        <Section
          title={i18nT("Can this person open this record?")}
          description={i18nT(
            "Pick a person and a record to see the answer and exactly which rules decided it.",
          )}
        >
          <form
            className="grid gap-4"
            onSubmit={(event) => {
              event.preventDefault();
              void check();
            }}
          >
            <div className="grid gap-3 sm:grid-cols-2">
              {!principalId && (
                <Field label={i18nT("Person type")}>
                  <select
                    className={fieldClass}
                    aria-label={i18nT("Check recipient type")}
                    value={recipientKind}
                    onChange={(event) => {
                      setRecipientKind(event.target.value);
                      setPerson("");
                    }}
                  >
                    <option value="user">{i18nT("Person")}</option>
                    <option value="guest">{i18nT("Guest")}</option>
                    <option value="service_account">
                      {i18nT("Service account")}
                    </option>
                  </select>
                </Field>
              )}
              {!principalId && (
                <Field label={i18nT("Person")}>
                  <select
                    className={fieldClass}
                    aria-label={i18nT("Check person")}
                    value={person}
                    onChange={(e) => setPerson(e.target.value)}
                    required
                  >
                    <option value="">{i18nT("Choose person")}</option>
                    {recipients.map((item) => (
                      <option key={item.id} value={item.id}>
                        {item.name}
                      </option>
                    ))}
                  </select>
                </Field>
              )}
              <Field label={i18nT("Kind of record")}>
                <select
                  className={fieldClass}
                  aria-label={i18nT("Check record kind")}
                  value={kind}
                  onChange={(e) => setKind(e.target.value)}
                >
                  {options.asset_kinds.map((item) => (
                    <option key={item.id} value={item.id}>
                      {item.name}
                    </option>
                  ))}
                </select>
              </Field>
              {recordField}
            </div>
            <div>
              <Button size="sm" disabled={running(job)}>
                {i18nT("Check")}
              </Button>
            </div>
          </form>
        </Section>
        {status}
        {answer && answer.decision !== "choose" && (
          <CheckVerdict answer={answer} recordName={pickedName} />
        )}
      </Detail>
    </Pane>
  );
}
