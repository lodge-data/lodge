import { useCallback, useEffect, useMemo, useState } from "react";

import { apiFetch } from "@/api/client";
import { readIdentityKey } from "@/api/environmentContext";
import { subscribeAuthBoundary } from "@/lib/authBoundary";
import { defineSourceText } from "@/lib/i18n";

interface ProjectEntitlementsResponse {
  project_id: string;
  capabilities: string[];
  role_keys: string[];
  source: string;
}

/** The last answer for each exact request identity (principal, view-as
 *  session, branch, organization, project). A reader that mounts after
 *  another has loaded starts from it instead of an empty "checking" state,
 *  then revalidates. A different identity never matches a stored answer. */
const answers = new Map<string, ProjectEntitlementsResponse>();
subscribeAuthBoundary(() => answers.clear());

function entitlementsPath(projectId: string) {
  return `/projects/${projectId}/entitlements`;
}

export function useProjectEntitlements(projectId: string | null | undefined) {
  const [response, setResponse] = useState<ProjectEntitlementsResponse | null>(
    null,
  );
  const known = projectId
    ? answers.get(readIdentityKey(entitlementsPath(projectId)))
    : undefined;
  const [error, setError] = useState<Error | null>(null);
  const [attempt, setAttempt] = useState(0);

  const retry = useCallback(() => {
    setResponse(null);
    setError(null);
    setAttempt((value) => value + 1);
  }, []);

  useEffect(() => {
    if (!projectId) {
      setResponse(null);
      setError(null);
      return;
    }
    setResponse(null);
    setError(null);
    let cancelled = false;
    const path = entitlementsPath(projectId);
    const identity = readIdentityKey(path);
    apiFetch<ProjectEntitlementsResponse>(path)
      .then((next) => {
        answers.set(identity, next);
        if (!cancelled) setResponse(next);
      })
      .catch((cause: unknown) => {
        // A revoked or failed check must not keep granting later readers.
        answers.delete(identity);
        if (!cancelled) {
          setError(
            cause instanceof Error && cause.message
              ? cause
              : new Error(defineSourceText("Access check failed")),
          );
        }
      });
    return () => {
      cancelled = true;
    };
  }, [projectId, attempt]);

  // A failed check grants nothing, even when an earlier answer is known.
  const current = error
    ? null
    : response?.project_id === projectId
      ? response
      : (known ?? null);
  const capabilities = useMemo(
    () => new Set(current?.capabilities ?? []),
    [current],
  );
  return {
    capabilities,
    has: (capability: string) => capabilities.has(capability),
    loading: Boolean(projectId) && !current && !error,
    error,
    retry,
  };
}
