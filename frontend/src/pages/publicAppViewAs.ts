/** An administrator viewing a published app as one of its viewers.
 *
 * Access control opens the app with the view-as secret in the address
 * fragment, which never reaches a server. It is moved into this tab's
 * sessionStorage, keyed by the app's link, and removed from the address at
 * once. Before the app runs, the session is read back as the signed-in
 * administrator: a fragment planted by someone else, or one whose session has
 * ended, is refused, and the banner names whoever the server says is viewed.
 * Every request the page and its app make then carries the secret, and the
 * server answers as the viewed person, read only. */

import { useEffect, useState } from "react";

import { VIEW_AS_HEADER, type ViewAsState } from "@/api/viewAs";
import { defineSourceText as i18nT } from "@/lib/i18n";
import { endViewAs, readSession } from "@/modules/viewAs/api";

/** The same state the main app keeps, held per app link instead of per tab. */
export type PublicViewAs = ViewAsState;

const key = (link: string) => `lodge.publicViewAs.${link}`;

/** The address fragment that opens ``link`` as the viewer of ``view``. */
export function publicViewAsFragment(view: PublicViewAs): string {
  return `#${new URLSearchParams({
    "view-as": view.token,
    session: view.sessionId,
    project: view.projectId,
    ...(view.tenantId ? { tenant: view.tenantId } : {}),
  })}`;
}

function fromFragment(): PublicViewAs | null {
  const params = new URLSearchParams(window.location.hash.slice(1));
  const token = params.get("view-as");
  const sessionId = params.get("session");
  const projectId = params.get("project");
  if (!token || !sessionId || !projectId) return null;
  return {
    token,
    sessionId,
    projectId,
    tenantId: params.get("tenant"),
    // Named by the server once the session is confirmed, never by the address.
    label: "",
    withheld: 0,
  };
}

/** The view this tab is in for ``link``, taking it from the address if it arrived there. */
export function readPublicViewAs(link: string): PublicViewAs | null {
  const arrived = fromFragment();
  try {
    if (arrived) {
      window.sessionStorage.setItem(key(link), JSON.stringify(arrived));
      window.history.replaceState(
        window.history.state,
        "",
        window.location.pathname + window.location.search,
      );
      return arrived;
    }
    const raw = window.sessionStorage.getItem(key(link));
    return raw ? (JSON.parse(raw) as PublicViewAs) : null;
  } catch {
    return arrived;
  }
}

export type PublicViewAsCheck =
  | { status: "none" }
  | { status: "checking" }
  | { status: "viewing"; view: PublicViewAs }
  | { status: "refused"; code: "view_as_unavailable"; message: string };

/** The view this tab is in for ``link``, once the signed-in administrator's
 * own session confirms it, and ending it. */
export function useConfirmedPublicViewAs(link: string | null): {
  check: PublicViewAsCheck;
  end: () => Promise<void>;
  ending: boolean;
  endError: string;
} {
  const [claimed] = useState(() => (link ? readPublicViewAs(link) : null));
  const [check, setCheck] = useState<PublicViewAsCheck>(() =>
    claimed ? { status: "checking" } : { status: "none" },
  );
  useEffect(() => {
    if (!claimed || !link) return;
    let live = true;
    const refuse = (message: string) => {
      clearPublicViewAs(link);
      if (live)
        setCheck({ status: "refused", code: "view_as_unavailable", message });
    };
    readSession(
      { projectId: claimed.projectId, tenantId: claimed.tenantId },
      claimed.sessionId,
    )
      .then((session) => {
        if (session.status !== "ready" || session.ended_at)
          refuse(i18nT("This view-as session has ended. Start it again."));
        else if (live)
          setCheck({
            status: "viewing",
            view: {
              ...claimed,
              label: session.label,
              withheld: session.withheld,
            },
          });
      })
      .catch(() =>
        refuse(
          i18nT(
            "This view-as session is not yours or no longer exists. Sign in as the administrator who started it.",
          ),
        ),
      );
    return () => {
      live = false;
    };
  }, [claimed, link]);
  const [ending, setEnding] = useState(false);
  const [endError, setEndError] = useState("");
  const end = async () => {
    if (check.status !== "viewing" || !link) return;
    setEnding(true);
    setEndError("");
    try {
      await endViewAs(check.view);
      clearPublicViewAs(link);
      setCheck({ status: "none" });
    } catch (e) {
      setEndError(e instanceof Error ? e.message : String(e));
    } finally {
      setEnding(false);
    }
  };
  return { check, end, ending, endError };
}

export function clearPublicViewAs(link: string): void {
  try {
    window.sessionStorage.removeItem(key(link));
  } catch {
    // Nothing was stored.
  }
}

export function publicViewAsHeaders(
  view: PublicViewAs | null,
): Record<string, string> {
  return view ? { [VIEW_AS_HEADER]: view.token } : {};
}
