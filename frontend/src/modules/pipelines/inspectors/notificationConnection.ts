/** The connection a notification step sends through: the project's Slack app
 *  for a Slack destination, or a Gmail account for email sent through Gmail. */
export function notificationConnectionType(formValue: Record<string, unknown>): string | null {
  if (formValue.destination === "slack") return "slack";
  if (formValue.destination === "email" && formValue.provider === "gmail") return "gmail";
  return null;
}
