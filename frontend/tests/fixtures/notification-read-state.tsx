import { createRoot } from "react-dom/client";
import { MemoryRouter, useLocation } from "react-router-dom";
import { setApiEnvironmentContext } from "../../src/api/client";
import { NotificationBell } from "../../src/modules/notifications/NotificationBell";
import { NOTIFICATIONS_REFRESH_EVENT } from "../../src/modules/notifications/events";
import { ScopedAuthProvider } from "../../src/providers/AuthProvider";
import "../../src/index.css";

setApiEnvironmentContext({
  projectId: "00000000-0000-4000-8000-000000000001",
  environmentId: "00000000-0000-4000-8000-000000000002",
});

export function RouteState() {
  const location = useLocation();
  return <output aria-label="Current route">{location.pathname + location.search}</output>;
}

createRoot(document.getElementById("root")!).render(
  <MemoryRouter>
    <ScopedAuthProvider user={null}>
      <main className="flex justify-end gap-4 p-8">
        <RouteState />
        <button onClick={() => window.dispatchEvent(new Event(NOTIFICATIONS_REFRESH_EVENT))}>
          Refresh inbox
        </button>
        <NotificationBell />
      </main>
    </ScopedAuthProvider>
  </MemoryRouter>,
);
