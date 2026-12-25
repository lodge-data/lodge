import { defineSourceText } from "@/lib/i18n";

/**
 * Text only an internal error carries: a Python traceback or server path, a
 * database driver exception with its SQL and parameters, or a provider's raw
 * error object. The API replaces these before they leave the server
 * (backend/core/public_errors.py). This is the browser's second line, for
 * text that never went through the API. Keep it in step with ``_RAW_TEXT``
 * there.
 */
const RAW_ERROR_TEXT =
  /Traceback \(most recent call last\):|\bFile ["'][^"']+["'], line \d+|\n\s+at .+:\d+:\d+|\/(?:app\/backend|usr\/local\/lib\/python|opt\/venv)\/|site-packages\/|psycopg2?\.|sqlalchemy\.(?:exc|orm|engine)|\[SQL:|\[parameters:|CONTEXT:\s+(?:PL\/pgSQL|SQL statement)|<HttpError \d{3}|Details: "\[\{'/i;

/** Keep server implementation details out of messages shown to users. */
export function safeErrorMessage(message: string): string {
  if (RAW_ERROR_TEXT.test(message)) {
    return defineSourceText("Something went wrong. Please try again.");
  }
  return message;
}
