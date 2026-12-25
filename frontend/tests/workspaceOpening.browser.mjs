export default async function verifyOpening(page) {
  const url = new URL("/tests/fixtures/workspace-opening.html", page.url())
    .href;
  for (const first of ["transcript", "workspace"]) {
    await page.goto(url);
    await page.getByText("Opening workspace…", { exact: true }).waitFor();
    const before = await page.getByTestId("tabs").boundingBox();
    await page
      .getByRole("button", { name: `Release ${first}`, exact: true })
      .click();
    if ((await page.getByLabel("Active workspace").textContent()) !== ":none")
      throw Error("A partial restore activated a workspace");
    await page
      .getByRole("button", {
        name: `Release ${first === "workspace" ? "transcript" : "workspace"}`,
        exact: true,
      })
      .click();
    await page.waitForFunction(
      () =>
        document.querySelector('[aria-label="Active workspace"]')
          .textContent === "conversation:selected",
    );
    const after = await page.getByTestId("tabs").boundingBox();
    if (before.y !== after.y || before.height !== after.height)
      throw Error("Tab chrome jumped while the workspace opened");
    const tabs = page.getByRole("tab");
    if (
      (await tabs.allTextContents()).join("|") !== "Library|Selected workspace"
    )
      throw Error("Tab order changed while opening");
  }
  return {
    opening: "one atomic activation, both response orders",
    chrome: "stable height and Library first",
  };
}
