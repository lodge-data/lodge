import { useEffect, useState } from "react";
import { apiFetch } from "@/api/client";
import { Button } from "@/components/ui/button";
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog";
import { Input } from "@/components/ui/input";
import { defineSourceText, useI18n } from "@/lib/i18n";
import { APP_DOMAINS_SCOPE } from "@/lib/appPublishingScopes";

import { OPERATOR_SCOPES, PUBLIC_SCOPES, READ_SCOPES } from "./apiKeyScopePresets";

type Scope = { name: string; description: string };
type Project = { id: string; name: string };

export type ApiKeyDraft = {
  name: string;
  scopes: string[];
  project_ids: string[] | null;
  expires_in_days: number;
  rate_limit_per_minute: number;
};

const ALL_PROJECTS = "__all_projects__";

export function ApiKeyIssueDialog({
  open,
  issuing,
  onOpenChange,
  onIssue,
}: {
  open: boolean;
  issuing: boolean;
  onOpenChange: (open: boolean) => void;
  onIssue: (draft: ApiKeyDraft) => void;
}) {
  const { t: i18nT } = useI18n();
  const [name, setName] = useState("");
  const [projectId, setProjectId] = useState("");
  const [selectedScopes, setSelectedScopes] =
    useState<string[]>(OPERATOR_SCOPES);
  const [expiresInDays, setExpiresInDays] = useState(30);
  const [rateLimit, setRateLimit] = useState(600);
  const [scopes, setScopes] = useState<Scope[]>([]);
  const [projects, setProjects] = useState<Project[]>([]);
  const [loadError, setLoadError] = useState("");

  useEffect(() => {
    if (!open) return;
    setName("");
    setProjectId("");
    setSelectedScopes(OPERATOR_SCOPES);
    setExpiresInDays(30);
    setRateLimit(600);
    setLoadError("");
    const failed = (error: unknown) => {
      setLoadError(
        error instanceof Error
          ? error.message
          : defineSourceText("Failed to load options"),
      );
    };
    // Loaded apart, so a slow project list never holds back the permissions.
    void apiFetch<Scope[]>("/api-keys/scopes")
      .then((rows) =>
        setScopes(rows.filter((scope) => PUBLIC_SCOPES.has(scope.name))),
      )
      .catch(failed);
    void apiFetch<Project[]>("/admin/projects?view=summary")
      .then(setProjects)
      .catch(failed);
  }, [open]);

  const canIssue = Boolean(
    name.trim() &&
    projectId &&
    selectedScopes.length &&
    Number.isInteger(rateLimit) &&
    rateLimit >= 1 &&
    rateLimit <= 10000 &&
    !loadError,
  );

  function choosePreset(values: string[]) {
    const available = new Set(scopes.map((scope) => scope.name));
    setSelectedScopes(values.filter((scope) => available.has(scope)));
  }

  function toggleScope(scope: string) {
    setSelectedScopes((current) =>
      current.includes(scope)
        ? current.filter((value) => value !== scope)
        : [...current, scope],
    );
  }

  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent className="max-h-[85vh] max-w-2xl overflow-y-auto">
        <DialogHeader>
          <DialogTitle>{i18nT("Issue new API key")}</DialogTitle>
          <DialogDescription>
            {i18nT("It will not be shown again.")}
          </DialogDescription>
        </DialogHeader>

        <div className="grid gap-4">
          <label className="grid gap-1.5 text-xs font-medium">
            {i18nT("Name")}
            <Input
              value={name}
              onChange={(event) => setName(event.target.value)}
              placeholder={i18nT("e.g. ci-ingestion-runner")}
              maxLength={128}
              data-testid="new-key-name"
            />
          </label>

          <label className="grid gap-1.5 text-xs font-medium">
            {i18nT("Project")}
            <select
              value={projectId}
              onChange={(event) => {
                const value = event.target.value;
                setProjectId(value);
                if (value !== ALL_PROJECTS) {
                  setSelectedScopes((current) => current.filter((scope) => scope !== APP_DOMAINS_SCOPE));
                }
              }}
              className="h-9 rounded-md border border-input bg-background px-3 text-sm"
              data-testid="new-key-project"
            >
              <option value="">{i18nT("Select a project first.")}</option>
              <option value={ALL_PROJECTS}>{i18nT("All projects I can access")}</option>
              {projects.map((project) => (
                <option key={project.id} value={project.id}>
                  {project.name}
                </option>
              ))}
            </select>
          </label>

          <section className="grid gap-2">
            <div className="flex items-center justify-between gap-3">
              <span className="text-xs font-medium">{i18nT("Access")}</span>
              <div className="flex gap-1">
                <Button
                  type="button"
                  size="sm"
                  variant="outline"
                  disabled={scopes.length === 0}
                  onClick={() => choosePreset(READ_SCOPES)}
                >
                  {i18nT("Read-only")}
                </Button>
                <Button
                  type="button"
                  size="sm"
                  variant="outline"
                  disabled={scopes.length === 0}
                  onClick={() => choosePreset(OPERATOR_SCOPES)}
                >
                  {i18nT("Agent operator")}
                </Button>
              </div>
            </div>
            <div className="grid gap-px overflow-hidden rounded-md border bg-border sm:grid-cols-2">
              {scopes.map((scope) => (
                <label
                  key={scope.name}
                  className="flex gap-2 bg-background p-2.5 text-xs"
                >
                  <input
                    type="checkbox"
                    checked={selectedScopes.includes(scope.name)}
                    disabled={scope.name === APP_DOMAINS_SCOPE && projectId !== ALL_PROJECTS}
                    onChange={() => toggleScope(scope.name)}
                  />
                  <span>
                    <strong className="block font-medium">{scope.name}</strong>
                    <span className="text-muted-foreground">
                      {scope.description}
                      {scope.name === APP_DOMAINS_SCOPE && projectId !== ALL_PROJECTS
                        ? ` ${i18nT("Requires all projects.")}`
                        : null}
                    </span>
                  </span>
                </label>
              ))}
            </div>
          </section>

          <div className="grid gap-3 sm:grid-cols-2">
            <label className="grid gap-1.5 text-xs font-medium">
              {i18nT("Expires")}
              <select
                value={expiresInDays}
                onChange={(event) =>
                  setExpiresInDays(Number(event.target.value))
                }
                className="h-9 rounded-md border border-input bg-background px-3 text-sm"
              >
                <option value={7}>{i18nT("7 days")}</option>
                <option value={30}>{i18nT("30 days")}</option>
                <option value={90}>{i18nT("90 days")}</option>
                <option value={365}>{i18nT("1 year")}</option>
              </select>
            </label>
            <label className="grid gap-1.5 text-xs font-medium">
              {i18nT("Limit")}
              <Input
                type="number"
                min={1}
                max={10000}
                value={rateLimit}
                onChange={(event) => setRateLimit(Number(event.target.value))}
              />
            </label>
          </div>

          {loadError ? (
            <p className="text-xs text-destructive">{loadError}</p>
          ) : null}
        </div>

        <DialogFooter>
          <Button
            variant="outline"
            disabled={issuing}
            onClick={() => onOpenChange(false)}
          >
            {i18nT("Cancel")}
          </Button>
          <Button
            disabled={issuing || !canIssue}
            data-testid="issue-confirm"
            onClick={() =>
              onIssue({
                name: name.trim(),
                scopes: selectedScopes,
                project_ids: projectId === ALL_PROJECTS ? null : [projectId],
                expires_in_days: expiresInDays,
                rate_limit_per_minute: rateLimit,
              })
            }
          >
            {issuing ? i18nT("Saving…") : i18nT("Issue")}
          </Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  );
}
