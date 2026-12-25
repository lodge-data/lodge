import { createRoot } from "react-dom/client";
import { useState } from "react";
import { MemoryRouter } from "react-router-dom";
import { ConfirmProvider } from "../../src/providers/ConfirmProvider";
import { NotificationPreferences } from "../../src/modules/notifications/NotificationPreferences";
import { NotificationSubscriptions } from "../../src/modules/notifications/NotificationSubscriptions";
import "../../src/index.css";

function Fixture() {
  const [admin, setAdmin] = useState(false);
  return (
    <MemoryRouter>
      <ConfirmProvider>
        <main className="mx-auto max-w-3xl p-4">
          <button onClick={() => setAdmin(!admin)}>
            Switch subscription owner
          </button>
          {!admin && <NotificationPreferences />}
          <NotificationSubscriptions
            key={String(admin)}
            targetUserId={admin ? "other-user" : null}
          />
        </main>
      </ConfirmProvider>
    </MemoryRouter>
  );
}
createRoot(document.getElementById("root")!).render(<Fixture />);
