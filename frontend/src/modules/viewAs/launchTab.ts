/** The page an app's tab shows while a view-as session is prepared.
 *
 * The tab is opened at the click as ``about:blank`` so the browser does not
 * block it, and stays on that address until the session is ready. Instead of
 * a blank page it says what is opening, how the wait is going, and why it
 * failed. Every name is written as text, never as markup. */

import { defineSourceText as i18nT } from "@/lib/i18n";

export interface Opening {
  app: string;
  person: string;
}

type Tone = "waiting" | "failed";

const STYLE = `
  :root { color-scheme: light; }
  body { margin: 0; min-height: 100vh; display: flex; align-items: center;
    justify-content: center; background: #f8f8f7; color: #1c1c1a;
    font: 14px/1.5 -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, sans-serif; }
  main { width: min(420px, calc(100vw - 32px)); text-align: center; }
  img { width: 32px; height: 32px; margin-bottom: 20px; }
  h1 { font-size: 16px; font-weight: 600; margin: 0 0 6px; overflow-wrap: anywhere; }
  p { margin: 0; color: #6b6b66; overflow-wrap: anywhere; }
  .spinner { width: 18px; height: 18px; margin: 20px auto 0; border-radius: 50%;
    border: 2px solid #deded9; border-top-color: #1c1c1a;
    animation: spin 0.8s linear infinite; }
  .failed h1 { color: #a3261b; }
  button { margin-top: 20px; padding: 6px 14px; border: 1px solid #d4d4cf;
    border-radius: 6px; background: #fff; color: inherit; font: inherit; cursor: pointer; }
  @keyframes spin { to { transform: rotate(360deg); } }
  @media (prefers-reduced-motion: reduce) { .spinner { animation-duration: 2.4s; } }
`;

function render(
  tab: Window,
  tone: Tone,
  heading: string,
  detail: string,
): void {
  if (tab.closed) return;
  const doc = tab.document;
  doc.title = heading;
  if (!doc.getElementById("lodge-view-as-style")) {
    const style = doc.createElement("style");
    style.id = "lodge-view-as-style";
    style.textContent = STYLE;
    doc.head.append(style);
  }
  const main = doc.createElement("main");
  main.className = tone;
  main.setAttribute("role", tone === "failed" ? "alert" : "status");
  main.setAttribute("aria-live", "polite");
  const logo = doc.createElement("img");
  logo.src = `${window.location.origin}/branding/lodge-icon.svg`;
  logo.alt = "Lodge";
  const title = doc.createElement("h1");
  title.textContent = heading;
  const line = doc.createElement("p");
  line.textContent = detail;
  main.append(logo, title, line);
  if (tone === "waiting") {
    const spinner = doc.createElement("div");
    spinner.className = "spinner";
    spinner.setAttribute("aria-hidden", "true");
    main.append(spinner);
  } else {
    const close = doc.createElement("button");
    close.type = "button";
    close.textContent = i18nT("Close this tab");
    close.addEventListener("click", () => tab.close());
    main.append(close);
  }
  doc.body.replaceChildren(main);
}

const headingOf = (opening: Opening) =>
  i18nT("Opening {app} as {person}…", {
    app: opening.app,
    person: opening.person,
  });

/** Say what is opening, at once, before anything is asked of the server. */
export function showOpening(tab: Window, opening: Opening): void {
  render(tab, "waiting", headingOf(opening), i18nT("Preparing their view."));
}

/** Say how the wait is going: queued behind other work, or being prepared. */
export function showWaiting(
  tab: Window,
  opening: Opening,
  preparation: string | null | undefined,
  elapsedMs: number,
): void {
  const seconds = Math.round(elapsedMs / 1000);
  const detail =
    preparation === "queued"
      ? i18nT(
          "Waiting for a worker to prepare their view. {seconds} s so far.",
          { seconds },
        )
      : preparation === "running"
        ? i18nT("Preparing what they can see. {seconds} s so far.", {
            seconds,
          })
        : i18nT("Preparing their view.");
  render(tab, "waiting", headingOf(opening), detail);
}

/** Say why the app could not be opened, where the person is looking. */
export function showFailure(
  tab: Window,
  opening: Opening,
  message: string,
): void {
  render(
    tab,
    "failed",
    i18nT("Could not open {app} as {person}", {
      app: opening.app,
      person: opening.person,
    }),
    message,
  );
}
