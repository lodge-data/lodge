import { useCallback, useState } from "react";

import { defineSourceText as i18nT } from "@/lib/i18n";
import { messageOf, type AccessContext } from "@/modules/admin/dataAccess/api";
import { publicViewAsFragment } from "@/pages/publicAppViewAs";
import { enterSession, startReady, viewStateOf, type Subject } from "./api";
import {
  showFailure,
  showOpening,
  showWaiting,
  type Opening,
} from "./launchTab";

type LaunchBody = { subject: Subject } | { persona_id: string };

/** Start viewing as someone and go there.
 *
 * A session through a published app opens that app in a new tab, as its
 * viewer; ``opening`` names the app and the person for that tab. Any other
 * session turns this tab into the viewed person's view.
 *
 * The app's tab is opened at the click, before the session is prepared, and
 * sent to the app once it is ready: a browser blocks a tab opened after that
 * wait as a pop-up, because the click no longer started it. Until then the tab
 * says what is opening and how the wait is going, and if it fails, why. */
export function useViewAsLauncher(context: AccessContext) {
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const launch = useCallback(
    async (body: LaunchBody, opening: Opening | null = null) => {
      setBusy(true);
      setError("");
      const tab = opening ? window.open("about:blank", "_blank") : null;
      // The viewed app must not reach back into this administrator's tab.
      if (tab) tab.opener = null;
      if (tab && opening) showOpening(tab, opening);
      const fail = (message: string) => {
        if (tab && opening) showFailure(tab, opening, message);
        setError(message);
      };
      try {
        const { started, ready } = await startReady(
          context,
          body,
          tab && opening
            ? (session, elapsedMs) =>
                showWaiting(tab, opening, session.preparation, elapsedMs)
            : undefined,
        );
        if (started.subject.publication_id) {
          if (!ready.app_path) {
            fail(i18nT("That app is no longer published."));
            return;
          }
          const url =
            ready.app_path +
            publicViewAsFragment(viewStateOf(context, started, ready));
          if (tab) tab.location.href = url;
          else if (opening)
            // The tab opened at the click was refused.
            setError(
              i18nT(
                "Your browser blocked the app's tab. Allow pop-ups for this site and try again.",
              ),
            );
          else window.open(url, "_blank", "noopener");
          return;
        }
        tab?.close();
        enterSession(context, started, ready);
      } catch (e) {
        fail(messageOf(e));
      } finally {
        setBusy(false);
      }
    },
    [context],
  );
  return { launch, busy, error };
}
