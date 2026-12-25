import { defineSourceText } from "@/lib/i18n";
import { exchangeOrganizationSession } from "./publicOrganizationSignIn";
import type { PublicAppOperationCredentials } from "./publicAppBridge";
import { AppApiFailureError } from "./appApiErrors";

/** Only the first-party Lodge exchange supplies operation credentials. The
 * reader's IdP token is deliberately absent from this boundary. */
export function publicAppOperationSession(
  link: string,
  token: { current: string | null },
  exchange = exchangeOrganizationSession,
): PublicAppOperationCredentials {
  let generation = 0;
  let pending: Promise<string | null> | null = null;
  return {
    acquire() {
      if (token.current) return Promise.resolve(token.current);
      if (pending) return pending;
      const expected = generation;
      const request = exchange(link).then((result) => {
        if (generation !== expected) return null;
        if (result.status === "failed" || result.status === "unavailable") {
          throw new AppApiFailureError(result.status === "failed"
            ? defineSourceText("Lodge sign-in could not be checked. Try again.")
            : defineSourceText("This action is not available to your Lodge account."), {
            status: result.status === "failed" ? 502 : 403,
            code: "operation_sign_in_unavailable", reportAsPreviewError: false,
          });
        }
        token.current = result.status === "issued" ? result.credential : null;
        return token.current;
      }).finally(() => {
        if (pending === request) pending = null;
      });
      pending = request;
      return request;
    },
    invalidate() {
      generation += 1;
      token.current = null;
      pending = null;
    },
  };
}
