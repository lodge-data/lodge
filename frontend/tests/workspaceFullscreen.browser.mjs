/** Run against the WorkspaceFullscreen browser fixture. */
export default async function verifyWorkspaceFullscreen(page) {
  const check = (ok, message) => {
    if (!ok) throw new Error(message);
  };
  const frame = page.locator(".workspace-fullscreen");
  const controls = page.locator(".workspace-fullscreen-chrome");
  const preview = page.frameLocator('iframe[title="Preview"]');
  await page
    .getByRole("textbox", { name: "Draft", exact: true })
    .fill("Unsaved edit");
  await preview.getByRole("button", { name: "0", exact: true }).click();
  await page
    .getByRole("button", { name: "Fullscreen workspace", exact: true })
    .click();
  await page.waitForFunction(
    () =>
      document.querySelector(".workspace-fullscreen").dataset.fullscreen ===
      "true",
  );
  await page.waitForFunction(
    () => document.fullscreenElement || !document.fullscreenEnabled,
  );
  await page.mouse.move(600, 400);
  await page.waitForFunction(
    () =>
      getComputedStyle(document.querySelector(".workspace-fullscreen-chrome"))
        .visibility === "hidden",
  );
  const box = await frame.boundingBox();
  const viewport = await page.evaluate(() => ({
    width: innerWidth,
    height: innerHeight,
  }));
  check(
    box.x === 0 &&
      box.y === 0 &&
      box.width === viewport.width &&
      box.height === viewport.height,
    "Workspace must fill viewport",
  );
  check(
    await page.locator("#outside").evaluate((e) => e.inert),
    "Outer navigation must be inert",
  );
  check(
    (await page
      .getByRole("textbox", { name: "Draft", exact: true })
      .inputValue()) === "Unsaved edit",
    "Editor state lost",
  );
  check(
    (await preview.getByRole("button", { name: "1", exact: true }).count()) ===
      1,
    "Frame remounted",
  );
  await page.mouse.move(200, 1);
  await controls.waitFor({ state: "visible" });
  check(
    await page.locator("[data-workspace-toolbar]").isVisible(),
    "App toolbar must reveal",
  );
  await page.getByRole("button", { name: "Open dialog", exact: true }).click();
  await page
    .getByRole("textbox", { name: "Dialog input" })
    .fill("Portal works");
  // WebKit reserves native Escape for browser fullscreen. Close the dialog
  // explicitly here; fallback-mode Escape is verified separately below.
  await page.getByRole("button", { name: "Close", exact: true }).click();
  await page.getByRole("dialog").waitFor({ state: "hidden" });
  await page.mouse.move(600, 400);
  await page.getByRole("textbox", { name: "Draft", exact: true }).click();
  await page.waitForFunction(
    () =>
      getComputedStyle(document.querySelector(".workspace-fullscreen-chrome"))
        .visibility === "hidden",
  );
  await page.getByRole("button", { name: "Show workspace controls" }).focus();
  await controls.waitFor({ state: "visible" });
  await page
    .getByRole("button", { name: "Exit fullscreen", exact: true })
    .click();
  await page.waitForFunction(() => !document.fullscreenElement);
  check(
    (await frame.getAttribute("data-fullscreen")) === "false",
    "Exit must restore layout",
  );
  check(
    !(await page.locator("#outside").evaluate((e) => e.inert)),
    "Outer navigation remained inert",
  );
  check(
    (await page
      .getByRole("textbox", { name: "Draft", exact: true })
      .inputValue()) === "Unsaved edit",
    "Exit lost state",
  );
  await page
    .getByRole("button", { name: "Fullscreen workspace", exact: true })
    .click();
  if (await page.evaluate(() => Boolean(document.fullscreenElement))) {
    await page.evaluate(() => document.exitFullscreen());
    await page.waitForFunction(
      () =>
        document.querySelector(".workspace-fullscreen").dataset.fullscreen ===
        "false",
    );
  } else {
    await page.keyboard.press("Escape");
  }
  await page
    .getByRole("button", { name: "Fullscreen workspace", exact: true })
    .click();
  await page.mouse.move(200, 1);
  await page.getByRole("button", { name: "Show chat", exact: true }).click();
  await page.waitForFunction(() => !document.fullscreenElement);
  check(
    (await frame.getAttribute("data-fullscreen")) === "false",
    "Show chat must restore shell",
  );
  // Browsers which cannot fullscreen still expose the same reversible layout.
  await page.evaluate(() =>
    Object.defineProperty(document, "fullscreenEnabled", {
      configurable: true,
      value: false,
    }),
  );
  await page
    .getByRole("button", { name: "Fullscreen workspace", exact: true })
    .click();
  await page.keyboard.press("Escape");
  check(
    (await frame.getAttribute("data-fullscreen")) === "false",
    "Fallback Escape must exit",
  );
  await page.evaluate(() => {
    Object.defineProperty(document, "fullscreenEnabled", {
      configurable: true,
      value: true,
    });
    document.documentElement.requestFullscreen = () =>
      Promise.reject(new Error("Denied"));
  });
  await page
    .getByRole("button", { name: "Fullscreen workspace", exact: true })
    .click();
  await page
    .getByText(
      "Browser fullscreen is unavailable. Workspace controls are hidden; move to the top to show them.",
    )
    .waitFor();
  await page
    .getByRole("button", { name: "Unmount workspace", exact: true })
    .click();
  check(
    !(await page.locator("#outside").evaluate((e) => e.inert)),
    "Unmount must restore navigation",
  );
}

if (
  import.meta.url ===
  (await import("node:url")).pathToFileURL(process.argv[1]).href
) {
  const { chromium, webkit } = await import("playwright");
  const origin = process.env.WORKSPACE_FULLSCREEN_TEST_URL;
  if (!origin)
    throw new Error(
      "Set WORKSPACE_FULLSCREEN_TEST_URL to the running frontend origin.",
    );
  const engine = process.env.WORKSPACE_FULLSCREEN_BROWSER ?? "chromium";
  if (!["chromium", "webkit"].includes(engine))
    throw new Error("Unsupported browser");
  const browser = await (engine === "webkit" ? webkit : chromium).launch({
    headless: true,
    ...(engine === "chromium" && process.env.WORKSPACE_FULLSCREEN_CHANNEL
      ? { channel: process.env.WORKSPACE_FULLSCREEN_CHANNEL }
      : {}),
  });
  try {
    const page = await browser.newPage({
      viewport: { width: 1280, height: 800 },
    });
    const errors = [];
    page.on("pageerror", (error) => errors.push(error.message));
    await page.goto(
      new URL("/tests/fixtures/workspace-fullscreen.html", origin).href,
    );
    await verifyWorkspaceFullscreen(page);
    if (errors.length) throw new Error(errors.join("\n"));
    console.log(
      `PASS: ${engine} fullscreen, reveal, keyboard, portals, state preservation, rejection and cleanup`,
    );
  } finally {
    await browser.close();
  }
}
