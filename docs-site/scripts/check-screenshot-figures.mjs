import {launchGuardedChrome} from './lib/browser.mjs';

const baseUrl = process.argv[2];
if (!baseUrl) throw new Error('Pass the URL of the built documentation site.');
const browser = await launchGuardedChrome();
try {
  const page = await browser.newPage({deviceScaleFactor: 2});
  for (const width of [1440, 390]) {
    await page.setViewportSize({width, height: 1000});
    for (const route of [
      '/getting-started/what-is-lodge', '/getting-started/logistics-control', '/getting-started/connect-your-data',
      '/getting-started/guided-walkthrough', '/getting-started/orientation',
      '/getting-started/create-free-workspace', '/getting-started/set-up-lodge', '/getting-started/overview',
      '/capabilities/applications', '/capabilities/ai-and-agents',
      '/capabilities/administration', '/capabilities/api', '/capabilities/automation',
      '/capabilities/branches-and-approvals', '/capabilities/data-integration',
      '/capabilities/models', '/capabilities/network-workspaces',
      '/capabilities/ontology', '/capabilities/ontology-studio',
      '/recipes/publish-app-to-outside-people',
      '/walkthroughs', '/walkthroughs/siop-review',
      '/course/what-lodge-is', '/course/connect-your-ai', '/course/bring-data-in',
      '/course/model-it-the-data-map', '/course/change-safely', '/course/find-the-source',
      '/course/automate', '/course/build-an-app', '/course/publish-and-share',
      '/course/decide-who-sees-what',
    ]) {
      const response = await page.goto(new URL(route, baseUrl).href);
      if (!response?.ok()) throw new Error(`${route}: HTTP ${response?.status()}`);
      const failures = await page.locator('article').evaluate(async article => {
        const images = [...article.querySelectorAll('img')];
        await Promise.all(images.map(async image => {
          image.loading = 'eager';
          await image.decode();
        }));
        await document.fonts.ready;
        const failures = [];
        if (document.documentElement.scrollWidth > innerWidth) failures.push('Page overflows horizontally');
        for (const image of images) {
          if (image.naturalWidth < image.width * 1.95) failures.push(`${image.src}: insufficient pixels for 2× display`);
        }
        for (const target of article.querySelectorAll('figure [aria-hidden="true"]')) {
          const box = target.getBoundingClientRect();
          const frame = target.parentElement.getBoundingClientRect();
          if (box.left < frame.left || box.top < frame.top || box.right > frame.right + 1 || box.bottom > frame.bottom + 1) {
            failures.push('Callout extends beyond its screenshot');
          }
          const marker = target.firstElementChild.getBoundingClientRect();
          if (getComputedStyle(target.parentElement).overflow !== 'visible' &&
              (marker.top < frame.top || marker.left < frame.left || marker.right > frame.right || marker.bottom > frame.bottom)) {
            failures.push('Numbered marker is clipped');
          }
        }
        return failures;
      });
      if (failures.length) throw new Error(`${route} at ${width}px:\n${failures.join('\n')}`);
      console.log(`PASS ${route} at ${width}px: density, image loading, callouts, markers, overflow`);
    }
  }
} finally {
  await browser.close();
}
