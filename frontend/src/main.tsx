import { StrictMode } from "react";
import { createRoot } from "react-dom/client";
import "./index.css";
import App from "./App";
import { I18nProvider } from "@/providers/I18nProvider";

// When a deploy ships, the previous build's hashed chunks are
// deleted from the static volume. Open tabs from the old build
// trigger lazy imports that 404; Vite emits vite:preloadError. We
// reload so the user gets the new index.html and fresh chunk URLs.
// The timestamp guard prevents an infinite reload loop if the
// failure is a real bug (e.g. CDN outage) rather than a stale-build
// mismatch — if the page has been alive for less than 10 seconds
// since the last reload-on-preload-error, we bail.
const PRELOAD_RELOAD_TIMESTAMP_KEY = "lodge:preload-error-reload-at";
const PRELOAD_RELOAD_COOLDOWN_MS = 10_000;
window.addEventListener("vite:preloadError", () => {
  const lastReloadAt = Number(
    sessionStorage.getItem(PRELOAD_RELOAD_TIMESTAMP_KEY) || "0",
  );
  if (lastReloadAt && Date.now() - lastReloadAt < PRELOAD_RELOAD_COOLDOWN_MS) {
    return;
  }
  sessionStorage.setItem(PRELOAD_RELOAD_TIMESTAMP_KEY, String(Date.now()));
  window.location.reload();
});

createRoot(document.getElementById("root")!).render(
  <StrictMode>
    <I18nProvider>
      <App />
    </I18nProvider>
  </StrictMode>,
);
