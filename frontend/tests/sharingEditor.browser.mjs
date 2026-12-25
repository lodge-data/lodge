export default async function verifySharing(page) {
  await page.goto(
    new URL("/tests/fixtures/sharing-editor.html", page.url()).href,
  );
  const save = page.getByRole("button", { name: "Save", exact: true });
  await page.getByRole("combobox", { name: "General access" }).waitFor();
  if (await save.isEnabled()) throw Error("Unchanged sharing offers a save");
  const add = page.getByRole("combobox", { name: "Add people or groups" });
  await add.fill("Avery");
  await page.getByRole("option", { name: "Avery Person" }).waitFor();
  await add.press("ArrowDown");
  await add.press("Enter");
  await page
    .getByRole("button", { name: "Remove Avery", exact: true })
    .waitFor();
  await add.fill("Operations");
  await page.getByRole("option", { name: "Operations team Group" }).click();
  await save.click();
  await page.waitForFunction(
    () =>
      document.querySelector('[aria-label="Saved recipient count"]')
        .textContent === "3",
  );
  await page
    .getByRole("combobox", { name: "General access" })
    .selectOption("project");
  if (await add.count())
    throw Error("Project access still requires a recipient");
  await save.click();
  await page.waitForFunction(
    () =>
      document.querySelector('[aria-label="Saved recipient count"]')
        .textContent === "0",
  );
  return {
    people: "keyboard selection",
    groups: "direct selection",
    generalAccess: "project audience saved",
  };
}
