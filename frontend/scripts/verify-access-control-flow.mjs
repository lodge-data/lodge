import assert from "node:assert/strict";
import { fileURLToPath, pathToFileURL } from "node:url";
import path from "node:path";
import { createServer, transformWithOxc } from "vite";

const frontendRoot = path.resolve(
  path.dirname(fileURLToPath(import.meta.url)),
  "..",
);
const entry = `
import React from 'react';
import {createRoot} from 'react-dom/client';
import {AccessControlSubjects} from '/src/modules/admin/AccessControlSubjects.tsx';
import {TooltipProvider} from '/src/components/ui/tooltip.tsx';
import '/src/index.css';
createRoot(document.getElementById('root')).render(<TooltipProvider><div style={{height:'100vh',display:'flex',flexDirection:'column'}}><AccessControlSubjects
 projects={[{id:'project-one',name:'Operations'},{id:'project-two',name:'Second project'}]}
 roles={[{id:'role-editor',name:'Editor',scope:'project',project_id:null},{id:'role-other',name:'Other project role',scope:'project',project_id:'project-two'}]}
 principals={[{id:'user-dana',label:'Dana',kind:'user'}]} tenantId="tenant-test" /></div></TooltipProvider>);
`;

/** Exercise the shipped component, with API fixtures rather than production writes. */
export async function verifyAccessControlFlow(page, origin, evidenceDirectory) {
  const writes = [];
  const rules = [];
  const bindings = [];
  const policies = [];
  let rejectNext = false;
  let runStatus = null;
  const catalog = {
    entity_types: [
      {
        name: "delivery",
        display_name: "Delivery",
        properties: [{ name: "rep", display_name: "Representative" }],
      },
    ],
    namespaces: [
      {
        id: "identity-rep",
        name: "rep_internal",
        display_name: "Representative identity",
      },
    ],
  };
  await page.route("**/api/admin/subject-scopes/**", async (route) => {
    const request = route.request();
    assert.equal(request.headers()["x-tenant-id"], "tenant-test");
    const url = new URL(request.url());
    const resource = url.pathname.split("/subject-scopes/")[1];
    const method = request.method();
    const body = method === "GET" ? null : request.postDataJSON();
    if (method !== "GET") {
      writes.push({ resource, method, body });
      if (rejectNext) {
        rejectNext = false;
        return route.fulfill({
          status: 409,
          json: { detail: "That matching rule already exists" },
        });
      }
    }
    const projectTwo =
      url.searchParams.get("project_id") === "project-two" ||
      resource.endsWith("project-two");
    let result;
    if (resource.startsWith("catalog/")) result = catalog;
    else if (resource.startsWith("health/"))
      result = {
        ready: false,
        mixed_scope_count: 0,
        rules: [],
        latest_run: projectTwo ? null : runStatus,
      };
    else if (resource.startsWith("runs/")) {
      runStatus = resource.endsWith("/cancel")
        ? { ...runStatus, status: "cancelling" }
        : {
            id: "run-one",
            status: "queued",
            progress_completed: 0,
            progress_total: 5,
            progress_phase: "matching",
          };
      result = runStatus;
    } else {
      const collection = resource.startsWith("rules")
        ? rules
        : resource.startsWith("bindings")
          ? bindings
          : policies;
      if (method === "POST") {
        result = {
          id: `saved-${collection.length}`,
          ...body,
          active: true,
          namespace_name: "rep_internal",
          normalized_value: body.value,
        };
        collection.push(result);
      } else if (method === "PATCH") {
        result = collection.find((item) => item.id === resource.split("/")[1]);
        Object.assign(result, body);
      } else result = projectTwo && collection !== bindings ? [] : collection;
    }
    await route.fulfill({ json: result });
  });
  const visible = async (locator) => {
    await locator.waitFor({ state: "visible" });
    assert.equal(await locator.isVisible(), true);
  };
  const click = async (name) =>
    page.getByRole("button", { name, exact: true }).click();
  const next = () => click("Continue");
  const dialog = page.getByRole("dialog");
  await page.goto(`${origin}/__verify/access-control`);
  await visible(page.getByText("No record matching rules. Start with step 1."));
  assert.equal(
    await page.getByRole("combobox").count(),
    1,
    "Workbench must not show a wall of creation inputs",
  );
  await click("Add matching rule");
  await visible(dialog.getByText("Which records? · 1 of 4"));
  await dialog
    .getByLabel("Record type", { exact: true })
    .selectOption("delivery");
  await next();
  assert.equal(
    await dialog
      .getByRole("button", { name: "Continue", exact: true })
      .isDisabled(),
    true,
  );
  await dialog
    .getByLabel("Matching field", { exact: true })
    .selectOption("rep");
  await next();
  assert.equal(
    await dialog.getByRole("combobox").count(),
    1,
    "Identity type gets its own decision",
  );
  await dialog
    .getByLabel("Identity type", { exact: true })
    .selectOption("identity-rep");
  await next();
  await visible(
    dialog.getByText(
      "This creates a matching rule only. Verify people's identities and add a role restriction to limit access.",
    ),
  );
  assert.equal(
    writes.length,
    0,
    "Walkthrough must not write until review is saved",
  );
  rejectNext = true;
  await click("Save");
  await visible(dialog.getByText("That matching rule already exists"));
  assert.equal(
    await dialog.isVisible(),
    true,
    "Failed save keeps choices and review open",
  );
  await click("Save");
  await dialog.waitFor({ state: "hidden" });
  assert.deepEqual(writes.at(-1).body, {
    project_id: "project-one",
    entity_type: "delivery",
    source_kind: "property",
    property_name: "rep",
    namespace_id: "identity-rep",
  });
  await page.getByRole("button", { name: /2\. Verify people/ }).click();
  await click("Verify identity");
  assert.equal(
    await dialog
      .getByRole("button", { name: "Continue", exact: true })
      .isDisabled(),
    true,
  );
  await dialog.getByLabel("Person", { exact: true }).selectOption("user-dana");
  await next();
  await visible(
    dialog.getByText(
      "Verified identities apply across this tenant's projects.",
    ),
  );
  await dialog
    .getByLabel("Identity type", { exact: true })
    .selectOption("identity-rep");
  await next();
  await dialog.getByLabel("Verified value", { exact: true }).fill("rep-42");
  await next();
  await visible(
    dialog.getByText(
      "This verifies an identity; it does not assign a role or grant additional actions.",
    ),
  );
  await click("Save");
  await dialog.waitFor({ state: "hidden" });
  assert.equal(writes.at(-1).body.value, "rep-42");
  await page.getByRole("button", { name: /3\. Restrict roles/ }).click();
  await click("Add role restriction");
  assert.equal(
    await dialog
      .getByLabel("Role", { exact: true })
      .locator("option")
      .allTextContents()
      .then((items) => items.includes("Other project role")),
    false,
  );
  await dialog.getByLabel("Role", { exact: true }).selectOption("role-editor");
  await next();
  await dialog
    .getByLabel("Record matching rule", { exact: true })
    .selectOption(rules[0].id);
  await next();
  assert.equal(await dialog.getByRole("checkbox").count(), 6);
  for (const checkbox of await dialog.getByRole("checkbox").all())
    assert.equal(await checkbox.isChecked(), true);
  await dialog.getByLabel("Export", { exact: true }).uncheck();
  await next();
  await visible(
    dialog.getByText(
      "When enabled, no matching verified identity means access is denied for these actions. This restriction does not grant permissions or override other access controls.",
    ),
  );
  await visible(
    dialog.getByText("This rule does not require a match for: Export"),
  );
  if (evidenceDirectory)
    await page.screenshot({
      path: path.join(evidenceDirectory, "restriction-review.png"),
      animations: "disabled",
    });
  await click("Save");
  await dialog.waitFor({ state: "hidden" });
  assert.equal(writes.at(-1).body.blocks_export, false);
  assert.equal(writes.at(-1).body.blocks_agent, true);
  if (evidenceDirectory)
    await page.screenshot({
      path: path.join(evidenceDirectory, "restriction-workbench.png"),
      animations: "disabled",
    });
  await click("Edit");
  await next();
  await next();
  assert.equal(
    await dialog.getByLabel("Export", { exact: true }).isChecked(),
    false,
  );
  for (const checkbox of await dialog.getByRole("checkbox").all())
    await checkbox.uncheck();
  assert.equal(
    await dialog
      .getByRole("button", { name: "Continue", exact: true })
      .isDisabled(),
    true,
  );
  await dialog.getByLabel("View records", { exact: true }).check();
  await next();
  await dialog.getByLabel("Restriction enabled", { exact: true }).uncheck();
  await visible(
    dialog.getByText(
      "Disabling this restriction removes its record matching requirement. Other permissions still apply.",
    ),
  );
  await click("Save");
  await dialog.waitFor({ state: "hidden" });
  assert.equal(writes.at(-1).method, "PATCH");
  assert.equal(writes.at(-1).body.active, false);
  await visible(
    page.getByText("Disabled — this rule does not restrict access"),
  );
  await click("Refresh record identities");
  await visible(page.getByText(/Identity refresh: queued/));
  await click("Cancel");
  await visible(page.getByText(/Identity refresh: cancelling/));
  await page.getByLabel("Project", { exact: true }).selectOption("project-two");
  await visible(page.getByText("No record matching rules. Start with step 1."));
  assert.equal(await page.getByText(/Identity refresh: cancelling/).count(), 0);
  await page.getByRole("button", { name: /3\. Restrict roles/ }).click();
  assert.equal(
    await page
      .getByRole("button", { name: "Add role restriction" })
      .isDisabled(),
    true,
  );
  await page.setViewportSize({ width: 420, height: 720 });
  assert.equal(
    await page.evaluate(
      () => document.documentElement.scrollWidth <= innerWidth,
    ),
    true,
    "Narrow panes must not overflow the page",
  );
  await page.getByRole("button", { name: /1\. Match records/ }).click();
  await click("Add matching rule");
  if (evidenceDirectory)
    await page.screenshot({
      path: path.join(evidenceDirectory, "narrow-walkthrough.png"),
      animations: "disabled",
    });
  await page.keyboard.press("Escape");
  await dialog.waitFor({ state: "hidden" });
  await click("Add matching rule");
  await dialog
    .getByLabel("Record type", { exact: true })
    .selectOption("delivery");
  await next();
  await dialog
    .getByLabel("Identity comes from", { exact: true })
    .selectOption("identifier_claim");
  assert.equal(
    await dialog.getByLabel("Matching field", { exact: true }).count(),
    0,
  );
  await next();
  await dialog
    .getByLabel("Identity type", { exact: true })
    .selectOption("identity-rep");
  await next();
  await click("Save");
  await dialog.waitFor({ state: "hidden" });
  assert.equal(writes.at(-1).body.project_id, "project-two");
  assert.equal(writes.at(-1).body.property_name, null);
  assert.equal(writes.at(-1).body.source_kind, "identifier_claim");
  await page.unroute("**/api/admin/subject-scopes/**");
  return {
    writes: writes.length,
    checks:
      "record matching, identity verification, role restrictions, review, failed save, defaults, edit, cancellation, project isolation, narrow pane, keyboard dismissal",
  };
}

export async function serveAccessControlVerification(port) {
  assert.ok(port, "Source .lodge-workspace.env to supply LODGE_FRONTEND_PORT");
  const virtualId = "/__verify/access-control.tsx";
  const server = await createServer({
    root: frontendRoot,
    server: { host: "127.0.0.1", port: Number(port), strictPort: true },
    plugins: [
      {
        name: "access-control-verification",
        resolveId(id) {
          if (id === virtualId) return `\0${virtualId}`;
        },
        async load(id) {
          if (id === `\0${virtualId}`)
            return (
              await transformWithOxc(entry, "scope-test.tsx", {
                lang: "tsx",
                jsx: { runtime: "automatic" },
              })
            ).code;
        },
        configureServer(vite) {
          vite.middlewares.use(async (req, res, next) => {
            if (req.url !== "/__verify/access-control") return next();
            res.setHeader("Content-Type", "text/html");
            res.end(
              await vite.transformIndexHtml(
                req.url,
                `<html><body><div id="root"></div><script type="module" src="${virtualId}"></script></body></html>`,
              ),
            );
          });
        },
      },
    ],
  });
  await server.listen();
  return server;
}

if (
  process.argv[1] &&
  import.meta.url === pathToFileURL(path.resolve(process.argv[1])).href
) {
  const server = await serveAccessControlVerification(
    process.env.LODGE_FRONTEND_PORT,
  );
  const origin = `http://127.0.0.1:${process.env.LODGE_FRONTEND_PORT}`;
  if (process.argv.includes("--serve")) {
    console.log(`Verification server ${process.pid}: ${origin}`);
    for (const signal of ["SIGINT", "SIGTERM"])
      process.on(signal, async () => {
        await server.close();
        process.exit();
      });
  } else {
    const { chromium } = await import("playwright");
    let browser;
    try {
      browser = await chromium.launch({ headless: true });
      console.log(
        await verifyAccessControlFlow(await browser.newPage(), origin),
      );
    } finally {
      await browser?.close();
      await server.close();
    }
  }
}
