/** Exercise the real host component against the editor's iframe protocol. */
export default async function verifyCollaboraSession(page) {
  await page.goto(new URL("/tests/fixtures/collabora-session.html", page.url()).href);
  const frame = () => page.frameLocator('iframe[title="Document editor"]');
  await frame().getByText("Document ready", { exact: true }).waitFor();
  await page.getByText("Opening document…", { exact: true }).waitFor({ state: "hidden" });
  await page.getByRole("button", { name: "Save document", exact: true }).click();
  await page.getByText("Saved", { exact: true }).waitFor();
  await page.getByRole("button", { name: "Open failing document", exact: true }).click();
  await page.getByText("Failed to open the document editor.", { exact: true }).waitFor();
  if (await page.locator('iframe[title="Document editor"]').count()) throw Error("A failed editor stayed blank on screen");
  await page.getByRole("button", { name: "Try again", exact: true }).click();
  await frame().getByText("Document ready", { exact: true }).waitFor();
  await page.getByText("Opening document…", { exact: true }).waitFor({ state: "hidden" });
  return { ready: "handshake completed", save: "acknowledged", error: "shown", retry: "fresh session loaded" };
}
