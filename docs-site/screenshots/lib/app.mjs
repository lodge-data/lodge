// Helpers for shots of the Logistics Control app, shared by lessons 8 and 9.

export const appRoute = ({world}) =>
  `/projects/${world.projectId}/research?workspace_kind=app&workspace_id=${world.appWorkspaceId}`;

// The app builds in the browser and then draws its map. It is ready once the
// preview shows its alert summary, the map has loaded its basemap style, and
// the map's projection of the records is fresh.
export async function waitForApp(page) {
  await frameText(page, 'app-preview-host', 'Active alerts');
  await frameText(page, 'app-network-embed-host', 'OpenFreeMap');
  await frameText(page, 'app-network-embed-host', 'Projection fresh');
}

// The preview and its embedded map are separate frames whose nesting is an
// implementation detail, so find each by its host page wherever it sits.
// Returns the frame that shows the text, for clicking inside it.
export async function frameText(page, hostPage, text) {
  const deadline = Date.now() + 90_000;
  while (Date.now() < deadline) {
    for (const frame of page.frames()) {
      if (!frame.url().includes(hostPage)) continue;
      if (await frame.getByText(text).first().isVisible().catch(() => false)) return frame;
    }
    await page.waitForTimeout(250);
  }
  throw new Error(`"${text}" never appeared in the ${hostPage} frame`);
}
