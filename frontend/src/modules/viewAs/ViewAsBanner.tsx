import { useEffect, useState } from "react";

import { toast } from "sonner";

import {
  getViewAs,
  returnToProject,
  subscribeViewAs,
  takeEndedViewAsNotice,
} from "@/api/viewAs";
import { inputClass } from "@/components/ui/field";
import { useI18n } from "@/lib/i18n";
import { useOptionalProjectBranch } from "@/modules/branches/ProjectBranchContext";
import { messageOf } from "@/modules/admin/dataAccess/api";
import {
  endViewAs,
  enterSession,
  listPersonas,
  startReady,
  type Persona,
} from "./api";
import { ViewAsBar } from "./ViewAsBar";

/** Shown on every page while this tab views the project as someone else.
 *
 * Ending returns the tab to the administrator's own view. Switching starts a
 * session for another saved persona of the same project and ends this one. */
export function ViewAsBanner() {
  const { t: i18nT } = useI18n();
  const branch = useOptionalProjectBranch();
  const [view, setView] = useState(getViewAs);
  const [personas, setPersonas] = useState<Persona[]>([]);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  useEffect(() => subscribeViewAs(setView), []);
  useEffect(() => {
    const ended = takeEndedViewAsNotice();
    if (ended !== null)
      toast.info(
        i18nT("Your view-as session ended. You are back in your own view."),
        {
          description: ended || undefined,
        },
      );
  }, [i18nT]);
  const projectId = view?.projectId;
  const tenantId = view?.tenantId ?? null;
  useEffect(() => {
    if (!projectId) return;
    let live = true;
    listPersonas({ projectId, tenantId })
      .then((data) => {
        if (live) setPersonas(data.personas.filter((p) => !p.problem));
      })
      // Switching is a shortcut; without the list the banner still ends.
      .catch(() => undefined);
    return () => {
      live = false;
    };
  }, [projectId, tenantId]);
  if (!view) return null;
  // Branches this person may read, on pages of the viewed project.
  const branches =
    branch?.projectId === view.projectId ? branch.environments : [];
  const context = { projectId: view.projectId, tenantId: view.tenantId };

  const leave = async () => {
    setBusy(true);
    setError("");
    try {
      await endViewAs(view);
    } catch (e) {
      setError(messageOf(e));
      setBusy(false);
      return;
    }
    returnToProject(view);
  };

  const switchTo = async (personaId: string) => {
    if (!personaId) return;
    setBusy(true);
    setError("");
    try {
      const { started, ready } = await startReady(context, {
        persona_id: personaId,
      });
      // The new view replaces this one whether or not ending it succeeds.
      await endViewAs(view).catch(() => undefined);
      enterSession(context, started, ready);
    } catch (e) {
      setError(messageOf(e));
      setBusy(false);
    }
  };

  return (
    <ViewAsBar
      label={view.label}
      withheld={view.withheld}
      onEnd={leave}
      ending={busy}
      error={error}
      floating
    >
      {branch && branches.length > 0 ? (
        <select
          aria-label={i18nT("Branch to view")}
          className={`${inputClass} h-6 w-40 py-0 text-xs text-foreground`}
          value={branch.activeEnvironment?.id ?? ""}
          disabled={busy || branch.loading}
          onChange={(event) => branch.viewBranch(event.target.value || null)}
        >
          <option value="">{i18nT("Main")}</option>
          {branches.map((item) => (
            <option key={item.id} value={item.id}>
              {item.name}
            </option>
          ))}
        </select>
      ) : null}
      {personas.length > 0 ? (
        <select
          aria-label={i18nT("Switch to another persona")}
          className={`${inputClass} h-6 w-48 py-0 text-xs text-foreground`}
          value=""
          disabled={busy}
          onChange={(event) => void switchTo(event.target.value)}
        >
          <option value="">{i18nT("Switch to")}</option>
          {personas.map((persona) => (
            <option key={persona.id} value={persona.id}>
              {persona.name}
            </option>
          ))}
        </select>
      ) : null}
    </ViewAsBar>
  );
}
