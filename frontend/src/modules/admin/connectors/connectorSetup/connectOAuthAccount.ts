import { defineSourceText } from "@/lib/i18n";
import { apiFetch } from "@/api/client";

/** The provider callback returns only an account ID. Credentials stay on the server. */
export async function connectOAuthAccount(
  connectorType: string,
  body: Record<string, unknown>,
  signal: AbortSignal,
): Promise<string> {
  // Open synchronously in the click handler, before the network request.
  const popup = window.open(
    "about:blank",
    "_blank",
    "popup,width=640,height=760",
  );
  if (!popup)
    throw new Error(
      defineSourceText("Allow pop-ups for Lodge, then try signing in again."),
    );
  try {
    const start = await apiFetch<{
      authorize_url: string;
      account_id: string;
      callback_origin: string;
    }>(`/connectors/oauth/${encodeURIComponent(connectorType)}/start`, {
      method: "POST",
      body: JSON.stringify(body),
      signal,
    });
    return await new Promise<string>((resolve, reject) => {
      let checking = false;
      const cancel = () => {
        cleanup();
        reject(new Error(defineSourceText("Sign-in cancelled.")));
      };
      const cleanup = () => {
        signal.removeEventListener("abort", cancel);
        window.removeEventListener("message", receive);
        window.clearInterval(closed);
        window.clearTimeout(timeout);
      };
      const receive = (event: MessageEvent) => {
        if (
          event.source !== popup ||
          event.origin !== start.callback_origin ||
          event.data?.account_id !== start.account_id
        )
          return;
        if (event.data.type === "lodge.connector.failed") {
          cleanup();
          reject(new Error(String(event.data.message)));
          return;
        }
        if (event.data.type !== "lodge.connector.connected") return;
        cleanup();
        resolve(start.account_id);
      };
      // Some identity providers sever window.opener with COOP. Confirm completion
      // through our authenticated API as well as the fast postMessage path.
      const closed = window.setInterval(async () => {
        if (checking) return;
        checking = true;
        try {
          const status = await apiFetch<{ status: string }>(
            `/connectors/accounts/${start.account_id}/status?project_id=${encodeURIComponent(String(body.project_id))}`,
            { signal },
          );
          if (status.status === "configuring") {
            cleanup();
            resolve(start.account_id);
          } else if (status.status === "revoked") {
            cleanup();
            reject(new Error(defineSourceText("Connection was disconnected.")));
          }
        } catch (error) {
          cleanup();
          reject(error);
        } finally {
          checking = false;
        }
      }, 2000);
      const timeout = window.setTimeout(
        () => {
          cleanup();
          reject(
            new Error(
              defineSourceText(
                "Sign-in timed out. Try again to connect your account.",
              ),
            ),
          );
        },
        10 * 60 * 1000,
      );
      signal.addEventListener("abort", cancel, { once: true });
      if (signal.aborted) {
        cancel();
        return;
      }
      window.addEventListener("message", receive);
      popup.location.href = start.authorize_url;
    });
  } finally {
    if (!popup.closed) popup.close();
  }
}
