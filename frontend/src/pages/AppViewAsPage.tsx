import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { Link, useParams, useSearchParams } from "react-router-dom";

import { getViewAs } from "@/api/viewAs";
import { FullScreenLoader } from "@/components/layout/FullScreenLoader";
import { Button } from "@/components/ui/button";
import { useActiveProject } from "@/hooks/useActiveProject";
import { useIsSystemAdmin } from "@/hooks/useIsSystemAdmin";
import { useI18n } from "@/lib/i18n";
import { messageOf } from "@/modules/admin/dataAccess/api";
import {
  emptySubject,
  endViewAs,
  enterSession,
  startReady,
  viewStateOf,
} from "@/modules/viewAs/api";
import {
  findNamedPerson,
  type NamedPerson,
  type PublishedApp,
} from "@/modules/viewAs/namedPerson";
import { publicViewAsFragment } from "./publicAppViewAs";

type Step =
  | { at: "opening" }
  | {
      at: "choose";
      people: NamedPerson[];
      published: PublishedApp | null;
      matched: boolean;
    }
  | { at: "guest"; person: NamedPerson; published: PublishedApp }
  | { at: "failed"; message: string };

/** Opens an app as the person its link names: ``?as=`` a name or id, ``?branch=``.
 *
 * The link itself carries no access. The signed-in person starts the session,
 * so the server refuses anyone who may not view as others, and the session is
 * read only and recorded like one started from Access control. */
export function AppViewAsPage() {
  const { t: i18nT } = useI18n();
  const { projectId = "", workspaceId = "" } = useParams();
  const [params] = useSearchParams();
  const named = params.get("as")?.trim() ?? "";
  const branch = params.get("branch") || "main";
  const { projects, projectsLoaded } = useActiveProject();
  const systemAdmin = useIsSystemAdmin();
  const tenantId = systemAdmin
    ? (projects.find((project) => project.id === projectId)?.tenant_id ?? null)
    : null;
  const context = useMemo(
    () => ({ projectId, tenantId }),
    [projectId, tenantId],
  );
  const [step, setStep] = useState<Step>({ at: "opening" });

  const open = useCallback(
    async (person: NamedPerson, published: PublishedApp | null) => {
      setStep({ at: "opening" });
      try {
        const before = getViewAs();
        const { started, ready } = await startReady(context, {
          subject: {
            ...emptySubject(person.kind),
            subject_id: person.id,
            publication_id:
              person.kind === "guest" ? (published?.id ?? null) : null,
          },
        });
        if (person.kind === "guest") {
          if (!ready.app_path)
            throw new Error(i18nT("That app is no longer published."));
          window.location.replace(
            ready.app_path +
              publicViewAsFragment(viewStateOf(context, started, ready)),
          );
          return;
        }
        // The new view replaces the tab's old one whether or not ending it succeeds.
        if (before) await endViewAs(before).catch(() => undefined);
        enterSession(
          context,
          started,
          ready,
          `/projects/${projectId}/apps/${workspaceId}/run?${new URLSearchParams({ branch })}`,
        );
      } catch (error) {
        setStep({ at: "failed", message: messageOf(error) });
      }
    },
    [branch, context, i18nT, projectId, workspaceId],
  );

  const choose = useCallback(
    (person: NamedPerson, published: PublishedApp | null) => {
      if (person.kind === "user") return void open(person, published);
      if (!published)
        return setStep({
          at: "failed",
          message: i18nT(
            "Guests only use published apps, and this app is not published.",
          ),
        });
      if (branch !== "main")
        return setStep({ at: "guest", person, published });
      void open(person, published);
    },
    [branch, i18nT, open],
  );

  // One link starts one session, however often the page renders.
  const begun = useRef(false);
  useEffect(() => {
    if (!projectsLoaded || begun.current) return;
    begun.current = true;
    if (!named) {
      setStep({ at: "failed", message: i18nT("This link names nobody.") });
      return;
    }
    findNamedPerson(context, named, workspaceId)
      .then(({ people, published, matched }) => {
        if (matched && people.length === 1) choose(people[0], published);
        else if (people.length === 0)
          setStep({
            at: "failed",
            message: i18nT("Nobody here matches “{name}”.", { name: named }),
          });
        else setStep({ at: "choose", people, published, matched });
      })
      .catch((error) => setStep({ at: "failed", message: messageOf(error) }));
  }, [choose, context, i18nT, named, projectsLoaded, workspaceId]);

  if (step.at === "opening") return <FullScreenLoader />;
  return (
    <main className="flex min-h-dvh items-center justify-center bg-background p-4">
      <div className="flex w-full max-w-sm flex-col gap-3">
        {step.at === "choose" ? (
          <>
            <h1 className="text-base font-semibold text-foreground">
              {step.matched
                ? i18nT("Who do you mean by “{name}”?", { name: named })
                : i18nT("Nobody here is called “{name}”. Who do you mean?", {
                    name: named,
                  })}
            </h1>
            <ul className="flex max-h-[60dvh] flex-col gap-1 overflow-y-auto">
              {step.people.map((person) => (
                <li key={`${person.kind}:${person.id}`}>
                  <Button
                    variant="outline"
                    className="h-auto w-full flex-col items-start gap-0 whitespace-normal py-2 text-left"
                    onClick={() => choose(person, step.published)}
                  >
                    <span className="break-words">{person.name}</span>
                    <span className="break-words text-xs text-muted-foreground">
                      {person.detail}
                    </span>
                  </Button>
                </li>
              ))}
            </ul>
          </>
        ) : step.at === "guest" ? (
          <>
            <h1 className="text-base font-semibold text-foreground">
              {i18nT("{name} is a guest", {
                name: step.person.name || i18nT("This person"),
              })}
            </h1>
            <p className="text-sm text-muted-foreground">
              {i18nT(
                "Guests only use the published app, so they do not see the test version yet.",
              )}
            </p>
            <Button onClick={() => void open(step.person, step.published)}>
              {i18nT("Open the published app as them")}
            </Button>
          </>
        ) : (
          <>
            <h1 className="text-base font-semibold text-foreground">
              {i18nT("Could not open this view")}
            </h1>
            <p role="alert" className="text-sm text-muted-foreground">
              {step.message}
            </p>
            <Button asChild variant="outline">
              <Link
                to={`/projects/${projectId}/apps/${workspaceId}/run?${new URLSearchParams({ branch })}`}
              >
                {i18nT("Open the app as yourself")}
              </Link>
            </Button>
          </>
        )}
      </div>
    </main>
  );
}
