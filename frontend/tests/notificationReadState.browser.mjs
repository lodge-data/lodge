/** Run against the Vite fixture with Playwright's page (including browser_run_code). */
export default async function verifyNotificationReadState(page) {
  const fixtureUrl = page.url();
  const errors = [];
  page.on("pageerror", (error) => errors.push(error.message));
  await page.clock.install();
  const row = (id, delivered_at) => ({
    id, event_id: id, delivery: "in_app", project_id: null,
    asset_kind: null, asset_id: null, read_at: null, delivered_at,
    verb: "asset.tag.added", payload: { label: id },
    actor_id: null, actor_display_name: null,
  });
  let rows = [row("newer", "2026-01-03T00:00:00Z"), row("older", "2026-01-02T00:00:00Z")];
  let writeMode = "ok";
  let releaseWrite;
  let writeStarted;
  let releaseList;
  let listStarted;
  let holdList = false;
  let writes = 0;
  let lists = 0;
  let counts = 0;
  let failList = false;
  const unread = () => rows.filter((n) => !n.read_at).length;
  await page.route("**/api/notifications**", async (route) => {
    const request = route.request();
    const path = new URL(request.url()).pathname;
    if (!request.headers()["x-lodge-branch-id"]) throw new Error("Missing checkout header");
    if (path.endsWith("unread-count")) {
      counts++;
      await route.fulfill({ json: { unread_count: unread() } });
    } else if (request.method() === "GET") {
      lists++;
      if (failList) {
        await route.fulfill({ status: 503, json: { detail: "Inbox temporarily unavailable" } });
        return;
      }
      const snapshot = { notifications: structuredClone(rows), unread_count: unread() };
      if (holdList) {
        holdList = false;
        listStarted?.();
        await new Promise((resolve) => { releaseList = resolve; });
      }
      await route.fulfill({ json: snapshot });
    } else {
      writes++;
      if (writeMode === "hold") {
        writeStarted?.();
        await new Promise((resolve) => { releaseWrite = resolve; });
      }
      if (writeMode === "fail") {
        await route.fulfill({ status: 503, json: { detail: "Read state unavailable" } });
        return;
      }
      const body = request.postDataJSON();
      let updated = 0;
      if (writeMode !== "zero") {
        for (const item of rows) {
          if (!item.read_at && (!body.ids || body.ids.includes(item.id)) &&
              (!body.before || item.delivered_at <= body.before)) {
            item.read_at = "2026-01-04T00:00:00Z";
            updated++;
          }
        }
      }
      await route.fulfill({ json: { updated } });
    }
  });
  const badge = async (count) => {
    await page.waitForFunction((expected) => {
      const element = document.querySelector('[data-testid="notification-unread-badge"]');
      return expected ? element?.textContent === String(expected) : !element;
    }, count);
  };
  const bell = () => page.getByRole("button", { name: /^Notifications/ });
  const markAll = () => page.getByRole("button", { name: "Mark all as read", exact: true });
  const refresh = () => page.getByRole("button", { name: "Refresh inbox", exact: true }).click();
  await page.goto(fixtureUrl);
  await page.clock.runFor(1300);
  await badge(2);
  await bell().click();
  await markAll().waitFor();
  await page.getByRole("button", { name: /Unread:.*newer/ }).waitFor();
  // An older list response cannot race the confirmed write back to unread.
  holdList = true;
  const listPending = new Promise((resolve) => { listStarted = resolve; });
  await page.evaluate(() => window.dispatchEvent(new Event("lodge:notifications-refresh")));
  await listPending;
  writeMode = "hold";
  const writePending = new Promise((resolve) => { writeStarted = resolve; });
  await markAll().click();
  await writePending;
  await badge(0);
  await page.getByRole("button", { name: /Unread:/ }).waitFor({ state: "detached" });
  if (!await markAll().isDisabled()) throw new Error("Duplicate write allowed while saving");
  releaseWrite();
  await page.waitForFunction(() => !document.querySelector('[role="menu"] button[disabled]') || document.querySelectorAll('[role="menu"] button[disabled]').length === 1);
  releaseList();
  await bell().click();
  await page.clock.runFor(31_000);
  await badge(0);
  if (counts < 2) throw new Error("Polling was not exercised");
  await page.reload();
  await page.clock.runFor(1300);
  await badge(0);

  rows = [row("retry", "2026-01-05T00:00:00Z")];
  await refresh();
  await badge(1);
  await bell().click();
  await page.getByRole("button", { name: /Unread:.*retry/ }).waitFor();
  writeMode = "fail";
  await markAll().click();
  await page.getByRole("alert").filter({ hasText: "Read state unavailable" }).waitFor();
  await badge(1);
  // Zero updated rows are idempotent, not proof the inbox is empty.
  writeMode = "zero";
  const beforeLists = lists;
  await Promise.all([
    page.waitForResponse((response) => response.url().includes("notifications?") && response.status() === 200),
    markAll().click(),
  ]);
  if (lists <= beforeLists) throw new Error("No reconciliation after zero-row write");
  await badge(1);
  writeMode = "ok";
  await page.getByRole("button", { name: /Unread:.*retry/ }).click();
  await badge(0);
  // Reopening renders cached rows even when the refresh is held.
  await bell().click();
  holdList = true;
  const reopenPending = new Promise((resolve) => { listStarted = resolve; });
  await bell().click();
  await reopenPending;
  await page.getByRole("button", { name: /tagged.*retry/ }).waitFor();
  releaseList();
  // A delivery newer than the displayed snapshot must stay unread.
  rows = [row("snapshot", "2026-01-06T00:00:00Z")];
  await page.evaluate(() => window.dispatchEvent(new Event("lodge:notifications-refresh")));
  await page.getByRole("button", { name: /Unread:.*snapshot/ }).waitFor();
  rows.unshift(row("arrived-during-read", "2026-01-07T00:00:00Z"));
  await markAll().click();
  await badge(1);
  await page.getByRole("button", { name: /Unread:.*arrived-during-read/ }).waitFor();
  await markAll().click();
  await badge(0);
  failList = true;
  await page.evaluate(() => window.dispatchEvent(new Event("lodge:notifications-refresh")));
  await page.getByRole("alert").filter({ hasText: "Inbox temporarily unavailable" }).waitFor();
  failList = false;
  await page.evaluate(() => window.dispatchEvent(new Event("lodge:notifications-refresh")));
  await page.getByRole("alert").waitFor({ state: "detached" });
  // Closing the panel during a save still reconciles the bell, without late navigation.
  rows = [{ ...row("closing", "2026-01-08T00:00:00Z"),
    verb: "saved_search.alert", payload: { saved_search_id: "search", saved_search_name: "closing", new_hit_count: 1 } }];
  await page.evaluate(() => window.dispatchEvent(new Event("lodge:notifications-refresh")));
  await page.getByRole("button", { name: /Unread:.*closing/ }).waitFor();
  writeMode = "hold";
  const closingWrite = new Promise((resolve) => { writeStarted = resolve; });
  await page.getByRole("button", { name: /Unread:.*closing/ }).click();
  await closingWrite;
  await bell().click();
  await page.clock.runFor(31_000);
  await badge(0);
  releaseWrite();
  await badge(0);
  if (await page.getByLabel("Current route").textContent() !== "/") throw new Error("Closed panel navigated after save");
  if (errors.length) throw new Error(errors.join("\n"));
  await page.unroute("**/api/notifications**");
  return { writes, lists, counts, errors, result: "read, read-all, stale response, polling, reload, failure, recovery, zero update, new delivery and closed panel passed" };
}
