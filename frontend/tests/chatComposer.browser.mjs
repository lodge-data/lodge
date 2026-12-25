/** Verify the actual composer when hidden, reopened, and resized. */
export default async function verifyChatComposer(page) {
  const origin = process.env.STUDIO_POLLING_URL;
  if (!origin)
    throw Error("STUDIO_POLLING_URL must name the task-owned frontend");
  try {
    await page.route("**/api/**", (route) =>
      new URL(route.request().url()).pathname.startsWith("/api/")
        ? route.fulfill({ json: [] })
        : route.continue(),
    );
    await page.goto(`${origin}/tests/fixtures/chat-composer.html`);
    const height = () =>
      page
        .locator("textarea")
        .evaluate((el) => el.getBoundingClientRect().height);
    await page.getByRole("button", { name: "Toggle chat" }).click();
    await page.waitForFunction(
      () =>
        document.querySelector("textarea")?.getBoundingClientRect().height ===
        40,
    );
    await page.getByRole("button", { name: "Toggle chat" }).click();
    await page.getByRole("button", { name: "Fill draft" }).click();
    await page.getByRole("button", { name: "Toggle chat" }).click();
    await page.waitForFunction(
      () =>
        document.querySelector("textarea")?.getBoundingClientRect().height ===
        160,
    );
    const narrow = await height();
    await page.getByRole("button", { name: "Widen chat" }).click();
    await page.waitForFunction(
      () =>
        document.querySelector("textarea")?.getBoundingClientRect().height <
        160,
    );
    const wide = await height();
    await page.getByRole("button", { name: "Clear draft" }).click();
    await page.waitForFunction(
      () =>
        document.querySelector("textarea")?.getBoundingClientRect().height ===
        40,
    );
    console.log(
      JSON.stringify({
        result: "PASS",
        surface: "actual ResearchComposer",
        empty: await height(),
        narrow,
        wide,
      }),
    );
  } finally {
    await page.unroute("**/api/**");
  }
}
