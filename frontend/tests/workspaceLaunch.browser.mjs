export default async function verifyWorkspaceLaunch(page) {
  await page.addInitScript(() => {
    window.chatWidths = [];
    const start = performance.now();
    const sample = () => {
      const chat = document.querySelector("[data-chat]");
      if (chat) window.chatWidths.push(chat.getBoundingClientRect().width);
      if (performance.now() - start < 1800) requestAnimationFrame(sample);
    };
    requestAnimationFrame(sample);
  });
  await page
    .getByRole("button", { name: "Create conversation", exact: true })
    .click();
  if (!page.url().includes("conversation=created&agent=closed"))
    throw new Error("Workspace intent was dropped");
  await page.reload();
  await page.getByText("Workspace ready", { exact: true }).waitFor();
  const result = await page.evaluate(() => ({
    samples: window.chatWidths.length,
    maximumChatWidth: Math.max(...window.chatWidths),
  }));
  if (result.maximumChatWidth > 1)
    throw new Error(`Chat flashed on reload: ${JSON.stringify(result)}`);
  return { url: page.url(), ...result };
}
