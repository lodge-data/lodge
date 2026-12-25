import { type FormEvent, useEffect, useState } from "react";
import { useLocation } from "react-router-dom";
import { ApiRequestError, apiFetch } from "@/api/client";
import { Brand } from "@/components/Brand";
import { Button } from "@/components/ui/button";
import { Skeleton } from "@/components/ui/skeleton";
import { defineSourceText, useI18n } from "@/lib/i18n";
import { APP_DOMAINS_SCOPE, APP_PUBLISHING_SCOPES } from "@/lib/appPublishingScopes";

interface ConsentScope {
  name: string;
  description: string;
}

interface ConsentProject {
  id: string;
  name: string;
}

export interface ConsentContext {
  client_name: string;
  redirect_host: string;
  account_email: string;
  /** The person's organization. Null when they belong to none and must pick a project. */
  tenant_name: string | null;
  scopes: ConsentScope[];
  projects: ConsentProject[];
  consent_token: string | null;
  redirect_to: string | null;
}

interface ConsentOutcome {
  redirect_to: string;
}

/** Leave Lodge for the app's registered return address (validated server side). */
function returnToApp(url: string) {
  window.location.assign(url);
}

export function OAuthConsentPage() {
  const { t: i18nT } = useI18n();
  const location = useLocation();
  const [context, setContext] = useState<ConsentContext | null>(null);
  const [limitToProject, setLimitToProject] = useState(false);
  const [projectId, setProjectId] = useState("");
  const [granted, setGranted] = useState<Set<string>>(new Set());
  const [error, setError] = useState<string | null>(null);
  const [submitting, setSubmitting] = useState(false);

  useEffect(() => {
    let cancelled = false;
    apiFetch<ConsentContext>(`/oauth/authorize/context${location.search}`)
      .then((loaded) => {
        if (cancelled) return;
        if (loaded.redirect_to) {
          returnToApp(loaded.redirect_to);
          return;
        }
        setContext(loaded);
        setProjectId(loaded.projects[0]?.id ?? "");
        setGranted(new Set(loaded.scopes.map((scope) => scope.name).filter(
          (name) => !APP_PUBLISHING_SCOPES.includes(name),
        )));
      })
      .catch((err: unknown) => {
        if (cancelled) return;
        setError(
          err instanceof ApiRequestError
            ? err.message
            : defineSourceText("Could not load this request."),
        );
      });
    return () => {
      cancelled = true;
    };
  }, [location.search]);

  async function decide(approve: boolean) {
    if (!context?.consent_token) return;
    setSubmitting(true);
    setError(null);
    try {
      const outcome = await apiFetch<ConsentOutcome>(
        "/oauth/authorize/decision",
        {
          method: "POST",
          body: JSON.stringify({
            consent_token: context.consent_token,
            approve,
            project_id: approve && needsProject ? projectId : null,
            scopes: approve ? [...granted] : null,
          }),
        },
      );
      returnToApp(outcome.redirect_to);
    } catch (err) {
      setSubmitting(false);
      setError(
        err instanceof ApiRequestError
          ? err.message
          : defineSourceText("Could not save your answer."),
      );
    }
  }

  function toggle(name: string) {
    setGranted((current) => {
      const next = new Set(current);
      if (next.has(name)) next.delete(name);
      else next.add(name);
      return next;
    });
  }

  function handleSubmit(event: FormEvent) {
    event.preventDefault();
    void decide(true);
  }

  // Without an organization a connection can only cover one chosen project.
  const needsProject = !!context && (!context.tenant_name || limitToProject);
  const canApprove =
    !!context &&
    granted.size > 0 &&
    !submitting &&
    (!needsProject || !!projectId);

  const projectPicker =
    context && context.projects.length === 0 ? (
      <p className="text-sm">
        {i18nT(
          "You do not have a project yet. Ask a Lodge admin to add you to one.",
        )}
      </p>
    ) : context ? (
      <label className="block space-y-1 text-sm">
        <span className="font-medium">{i18nT("Project")}</span>
        <select
          className="h-9 w-full rounded-md border bg-background px-2 text-sm"
          value={projectId}
          onChange={(event) => setProjectId(event.target.value)}
        >
          {context.projects.map((project) => (
            <option key={project.id} value={project.id}>
              {project.name}
            </option>
          ))}
        </select>
      </label>
    ) : null;

  return (
    <div className="flex min-h-screen items-start justify-center bg-background px-4 py-12">
      <form
        onSubmit={handleSubmit}
        className="w-full max-w-md space-y-4 rounded-md border bg-card p-5"
        aria-busy={!context && !error}
      >
        <Brand className="h-6 w-auto" />
        {!context && !error ? (
          <div className="space-y-2" data-testid="consent-loading">
            <Skeleton className="h-5 w-3/4" />
            <Skeleton className="h-9 w-full" />
            <Skeleton className="h-24 w-full" />
          </div>
        ) : null}
        {context ? (
          <>
            <div className="space-y-1">
              <h1 className="text-base font-semibold">
                {i18nT("Allow {client} to use Lodge?", {
                  client: context.client_name,
                })}
              </h1>
              <p
                className="text-sm font-medium"
                data-testid="consent-return-host"
              >
                {i18nT("Approving sends a key to {host}.", {
                  host: context.redirect_host,
                })}
              </p>
              <p className="text-sm" data-testid="consent-reach">
                {context.tenant_name
                  ? i18nT(
                      "Lodge will act as you, with your permissions, across your projects in {tenant}.",
                      { tenant: context.tenant_name },
                    )
                  : i18nT(
                      "Lodge will act as you, with your permissions, in the project you choose.",
                    )}
              </p>
              <p className="text-xs text-muted-foreground">
                {i18nT("Signed in as {email}.", {
                  email: context.account_email,
                })}
              </p>
            </div>
            {context.tenant_name ? null : projectPicker}
            <fieldset className="space-y-1 text-sm">
              <legend className="font-medium">{i18nT("Permissions")}</legend>
              <div className="max-h-64 space-y-1 overflow-y-auto rounded-md border p-2">
                {context.scopes.map((scope) => (
                  <label key={scope.name} className="flex items-start gap-2">
                    <input
                      type="checkbox"
                      className="mt-0.5"
                      checked={granted.has(scope.name)}
                      disabled={scope.name === APP_DOMAINS_SCOPE && needsProject}
                      onChange={() => toggle(scope.name)}
                    />
                    <span>
                      {scope.description}
                      {scope.name === APP_DOMAINS_SCOPE && needsProject
                        ? ` ${i18nT("Requires access to all projects.")}`
                        : null}
                    </span>
                  </label>
                ))}
              </div>
            </fieldset>
            {context.tenant_name ? (
              <details className="text-sm">
                <summary className="cursor-pointer font-medium">
                  {i18nT("Advanced")}
                </summary>
                <div className="mt-2 space-y-2">
                  <label className="flex items-start gap-2">
                    <input
                      type="checkbox"
                      className="mt-0.5"
                      checked={limitToProject}
                      onChange={(event) => {
                        const limited = event.target.checked;
                        setLimitToProject(limited);
                        if (limited) {
                          setGranted((current) => {
                            const next = new Set(current);
                            next.delete(APP_DOMAINS_SCOPE);
                            return next;
                          });
                        }
                      }}
                    />
                    <span>{i18nT("Limit this connection to one project")}</span>
                  </label>
                  {limitToProject ? projectPicker : null}
                </div>
              </details>
            ) : null}
            <p className="text-xs text-muted-foreground">
              {i18nT(
                "Only allow apps you started connecting yourself. Disconnect the app at any time, or ask a Lodge admin to revoke it under Admin, API Keys.",
              )}
            </p>
          </>
        ) : null}
        {error ? (
          <p role="alert" className="text-sm text-destructive">
            {error}
          </p>
        ) : null}
        {context ? (
          <div className="flex justify-end gap-2">
            <Button
              type="button"
              variant="outline"
              disabled={submitting}
              onClick={() => void decide(false)}
            >
              {i18nT("Deny")}
            </Button>
            <Button type="submit" disabled={!canApprove}>
              {i18nT("Approve")}
            </Button>
          </div>
        ) : null}
      </form>
    </div>
  );
}
