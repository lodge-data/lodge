/**
 * Runs inside the isolated app. The frame has no `allow-modals`, so the
 * browser's alert, confirm and prompt never open: they return at once and a
 * button guarded by one silently does nothing. The frame keeps that, because
 * a native dialog from an app could pose as Lodge or the browser, but each
 * call now reports an app error naming the call, so the author sees why the
 * button did nothing. Return values match the blocked dialogs exactly.
 */
function installDialogNotices() {
  const notice =
    <T>(name: string, result: T) =>
    (): T => {
      const error = new Error(
        `window.${name}() does not open inside a Lodge app and returned ${String(result)}. Ask in an in-app dialog instead.`,
      );
      if (typeof window.reportError === "function") window.reportError(error);
      else console.error(error);
      return result;
    };
  window.alert = notice("alert", undefined);
  window.confirm = notice("confirm", false);
  window.prompt = notice("prompt", null);
}

export function dialogNoticesBootstrap(): string {
  return `;(${installDialogNotices.toString()})();\n`;
}
