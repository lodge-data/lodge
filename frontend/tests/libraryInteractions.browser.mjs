/** Exercise real pointer capture, virtual scrolling, native drag, and select CSS. */
export default async function verifyLibraryInteractions(page) {
  await page.goto(
    new URL("/tests/fixtures/library-interactions.html", page.url()).href,
  );
  const grid = page.getByRole("grid", { name: "Library items" });
  await grid.getByRole("gridcell").first().waitFor();
  const bounds = await grid.boundingBox();
  const select = page.getByLabel("Selection");
  const drag = async (from, to) => {
    await page.mouse.move(...from);
    await page.mouse.down();
    await page.mouse.move(...to, { steps: 12 });
    await page.mouse.up();
  };
  const header = await page.getByTestId("selection-header").boundingBox();
  await drag(
    [bounds.x + bounds.width * 0.8, header.y + 10],
    [bounds.x + bounds.width * 0.65, bounds.y + 135],
  );
  if (
    (await select.textContent()) !==
    "app_workspace:0,app_workspace:1,app_workspace:2"
  )
    throw Error("Header marquee missed rows");
  await drag(
    [bounds.x - 10, bounds.y + 24],
    [bounds.x + bounds.width * 0.65, bounds.y + 135],
  );
  if (
    (await select.textContent()) !==
    "app_workspace:0,app_workspace:1,app_workspace:2"
  )
    throw Error("Left gutter marquee missed rows");
  await drag(
    [bounds.x + bounds.width * 0.8, bounds.y + 24],
    [bounds.x + bounds.width * 0.65, bounds.y + 135],
  );
  if (
    (await select.textContent()) !==
    "app_workspace:0,app_workspace:1,app_workspace:2"
  )
    throw Error(
      `Row marquee lost its selection: ${await select.textContent()}`,
    );
  if ((await page.getByLabel("Item drags").textContent()) !== "0")
    throw Error("Marquee triggered native item dragging");
  await page.keyboard.down("Meta");
  await drag(
    [bounds.x + bounds.width * 0.8, bounds.y + 4 * 48 + 24],
    [bounds.x + bounds.width * 0.65, bounds.y + 5 * 48 + 25],
  );
  await page.keyboard.up("Meta");
  if (
    (await select.textContent()) !==
    "app_workspace:0,app_workspace:1,app_workspace:2,app_workspace:4,app_workspace:5"
  )
    throw Error("Additive marquee discarded the existing selection");
  await grid.getByRole("gridcell").first().locator("time").click();
  if ((await select.textContent()) !== "app_workspace:0")
    throw Error("Metadata click stopped selecting");
  const name = await grid
    .getByRole("gridcell")
    .first()
    .locator("[data-library-drag-handle]")
    .boundingBox();
  await drag([name.x + 70, name.y + 15], [name.x + 90, name.y + 100]);
  if ((await page.getByLabel("Item drags").textContent()) !== "1")
    throw Error("Name drag stopped moving items");
  await drag(
    [bounds.x + bounds.width * 0.8, bounds.y + 24],
    [bounds.x + bounds.width * 0.65, bounds.y + bounds.height - 5],
  );
  // Hold at the edge until content outside the initial virtual window is selected.
  await page.mouse.move(bounds.x + bounds.width * 0.8, bounds.y + 24);
  await page.mouse.down();
  await page.mouse.move(
    bounds.x + bounds.width * 0.65,
    bounds.y + bounds.height - 5,
    { steps: 8 },
  );
  await page.waitForFunction(
    () => document.querySelector("[role=grid]").scrollTop > 200,
  );
  await page.mouse.up();
  if (!(await select.textContent()).includes("app_workspace:15"))
    throw Error("Auto-scroll missed virtual rows");
  await page.getByRole("button", { name: "Toggle grid" }).click();
  await grid.evaluate((el) => {
    el.scrollTop = 0;
  });
  await drag(
    [bounds.x + 3, bounds.y + 15],
    [bounds.x + bounds.width / 2, bounds.y + 260],
  );
  if (!(await select.textContent()).includes("app_workspace:0"))
    throw Error("Grid marquee missed cards");
  for (const label of ["Recipient type", "Choose recipient"]) {
    const style = await page.getByLabel(label).evaluate((el) => {
      const value = getComputedStyle(el);
      return {
        padding: value.paddingInlineEnd,
        caret: value.backgroundPosition,
        appearance: value.appearance,
      };
    });
    if (
      style.padding !== "32px" ||
      style.caret !== "calc(100% - 8px) 50%" ||
      style.appearance !== "none"
    )
      throw Error(`Select caret spacing regressed: ${JSON.stringify(style)}`);
  }
  await page.getByRole("button", { name: "Toggle trash" }).click();
  await page.getByRole("button", { name: "Toggle grid" }).click();
  await grid
    .getByRole("gridcell")
    .first()
    .locator("[data-library-drag-handle]")
    .dragTo(page.getByRole("button", { name: "Destination folder" }));
  await page.waitForFunction(
    () =>
      document.querySelector('[aria-label="Restore destination"]')
        .textContent === "destination",
  );
  return {
    marquee: "header, left gutter, list, additive, grid, virtual auto-scroll",
    drag: "name drag preserved",
    trash: "native drag restores into the destination",
    caret: "8px inset, 32px text reserve",
  };
}
