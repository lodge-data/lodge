// Captures the documentation screenshots from a running local Lodge stack.
//
// Usage (from docs-site/):
//   node screenshots/capture.mjs --app http://127.0.0.1:5410 [--only id1,id2]
//
// Every shot is declared in screenshots/shots/*.mjs. The runner signs in as the
// shot's persona, drives the page to the declared state, measures each callout
// from its live DOM element, and writes:
//   static/img/course/<id>.png          the 2x screenshot
//   src/screenshot-manifest.json        src (with content hash), alt, callouts
// Pages render a shot with <Screenshot id="..." caption="..." />, so
// re-running this script refreshes every image and callout position at once.

import {createHash} from 'node:crypto';
import {readFileSync, writeFileSync, mkdirSync, readdirSync} from 'node:fs';
import {dirname, join} from 'node:path';
import {fileURLToPath, pathToFileURL} from 'node:url';
import {launchGuardedChrome} from '../scripts/lib/browser.mjs';

const HERE = dirname(fileURLToPath(import.meta.url));
const SITE = join(HERE, '..');
const IMAGE_DIR = join(SITE, 'static/img/course');
const MANIFEST_PATH = join(SITE, 'src/screenshot-manifest.json');
const WORLD_PATH = join(HERE, '.world.json');
const FAILURE_DIR = join(HERE, '.failures');
const VIEWPORT = {width: 1516, height: 784};
const CALLOUT_PADDING_PX = 4;

function parseArgs(argv) {
  const args = {app: null, only: null};
  for (let index = 0; index < argv.length; index += 1) {
    const flag = argv[index];
    const value = argv[index + 1];
    if (flag === '--app') {
      args.app = value;
      index += 1;
    } else if (flag === '--only') {
      args.only = new Set(value.split(',').map(item => item.trim()).filter(Boolean));
      index += 1;
    } else {
      throw new Error(`Unknown argument ${flag}`);
    }
  }
  if (!args.app) throw new Error('Pass --app with the local Lodge frontend URL, for example http://127.0.0.1:5410');
  const host = new URL(args.app).hostname;
  if (!['127.0.0.1', 'localhost', '[::1]'].includes(host)) {
    throw new Error(`Screenshots are captured only from a local stack, not ${host}`);
  }
  return args;
}

async function loadShots() {
  const directory = join(HERE, 'shots');
  const shots = [];
  for (const file of readdirSync(directory).filter(name => name.endsWith('.mjs')).sort()) {
    const module = await import(pathToFileURL(join(directory, file)).href);
    for (const shot of module.default) shots.push({...shot, module: file});
  }
  const seen = new Set();
  for (const shot of shots) {
    if (!/^[a-z0-9-]+$/.test(shot.id)) throw new Error(`${shot.module}: invalid shot id ${shot.id}`);
    if (seen.has(shot.id)) throw new Error(`Duplicate shot id ${shot.id}`);
    if (!shot.alt) throw new Error(`${shot.id}: alt text is required`);
    if (!shot.persona) throw new Error(`${shot.id}: persona is required`);
    seen.add(shot.id);
  }
  return shots;
}

function readJson(path, fallback) {
  try {
    return JSON.parse(readFileSync(path, 'utf8'));
  } catch (error) {
    if (error.code === 'ENOENT' && fallback !== undefined) return fallback;
    throw error;
  }
}

// Signs a persona in once per run and returns the session cookies, so each
// shot starts a fresh context without logging in again.
async function signedInState(browser, appUrl, persona) {
  const context = await browser.newContext();
  try {
    const response = await context.request.post(new URL('/api/auth/login', appUrl).href, {
      data: {email: persona.email, password: persona.password},
    });
    if (!response.ok()) {
      throw new Error(`Sign-in failed for ${persona.email}: HTTP ${response.status()} ${await response.text()}`);
    }
    return await context.storageState();
  } finally {
    await context.close();
  }
}

// Callout boxes are percentages of the viewport, padded and clamped to it.
function toPercent(box) {
  const round = value => Math.round(value * 1000) / 1000;
  const left = Math.max(box.x - CALLOUT_PADDING_PX, 0);
  const top = Math.max(box.y - CALLOUT_PADDING_PX, 0);
  const right = Math.min(box.x + box.width + CALLOUT_PADDING_PX, VIEWPORT.width);
  const bottom = Math.min(box.y + box.height + CALLOUT_PADDING_PX, VIEWPORT.height);
  return {
    x: round((left / VIEWPORT.width) * 100),
    y: round((top / VIEWPORT.height) * 100),
    width: round(((right - left) / VIEWPORT.width) * 100),
    height: round(((bottom - top) / VIEWPORT.height) * 100),
  };
}

async function measureCallouts(page, shot, world) {
  const callouts = [];
  for (const callout of shot.callouts ?? []) {
    const locator = callout.target({page, world});
    await locator.waitFor({state: 'visible'});
    const box = await locator.boundingBox();
    if (!box) throw new Error(`${shot.id}: callout "${callout.label}" has no bounding box`);
    const inside = box.x >= -1 && box.y >= -1 &&
      box.x + box.width <= VIEWPORT.width + 1 && box.y + box.height <= VIEWPORT.height + 1;
    if (!inside) throw new Error(`${shot.id}: callout "${callout.label}" is outside the viewport`);
    callouts.push({label: callout.label, ...toPercent(box)});
  }
  return callouts;
}

// "anonymous" captures what someone without any Lodge sign-in sees.
async function personaSession(browser, shot, world, sessions) {
  if (shot.persona === 'anonymous') return undefined;
  const persona = world.personas[shot.persona];
  if (!persona) throw new Error(`${shot.id}: world has no persona ${shot.persona}`);
  if (!sessions.has(shot.persona)) {
    sessions.set(shot.persona, await signedInState(browser, world.appUrl, persona));
  }
  return sessions.get(shot.persona);
}

async function captureShot(browser, shot, world, storageState) {
  // Light theme, matching every existing screenshot on the docs site.
  const context = await browser.newContext({
    viewport: VIEWPORT,
    deviceScaleFactor: 2,
    colorScheme: 'light',
    storageState,
  });
  try {
    // Only the top page: app previews are sandboxed frames without storage.
    await context.addInitScript(() => {
      if (window.top === window) window.localStorage.setItem('lodge_theme', 'light');
    });
    const page = await context.newPage();
    try {
      return await driveShot(page, shot, world);
    } catch (error) {
      // Keep what the page showed when the shot failed, for diagnosis.
      mkdirSync(FAILURE_DIR, {recursive: true});
      await page.screenshot({path: join(FAILURE_DIR, `${shot.id}.png`)}).catch(() => {});
      throw error;
    }
  } finally {
    await context.close();
  }
}

// Waits until no request has been in flight for SETTLE_QUIET_MS, so map tiles
// and late images are drawn. Long-lived streams are not counted. Lodge polls,
// so this is a quiet window between requests, not Playwright's networkidle.
const SETTLE_QUIET_MS = 1000;
const SETTLE_LIMIT_MS = 30_000;
const LONG_LIVED = /\/stream\/|\/attach$|\/events(\?|$)|\/@vite\//;

function trackRequests(page) {
  const pending = new Set();
  let lastChange = Date.now();
  const add = request => {
    if (LONG_LIVED.test(request.url()) || request.resourceType() === 'websocket') return;
    pending.add(request);
    lastChange = Date.now();
  };
  const remove = request => {
    if (pending.delete(request)) lastChange = Date.now();
  };
  page.on('request', add);
  // A response is enough: Playwright never reports some requests as
  // finished (bodies nobody reads), and those must not hold the shot.
  page.on('response', response => remove(response.request()));
  page.on('requestfailed', remove);
  return async function settle(shotId) {
    const started = Date.now();
    while (pending.size > 0 || Date.now() - lastChange < SETTLE_QUIET_MS) {
      if (Date.now() - started > SETTLE_LIMIT_MS) {
        const urls = [...pending].map(request => request.url()).join('\n');
        throw new Error(`${shotId}: network never settled; still pending:\n${urls}`);
      }
      await new Promise(resolve => setTimeout(resolve, 100));
    }
  };
}

async function driveShot(page, shot, world) {
  const pageErrors = [];
  page.on('pageerror', error => pageErrors.push(`${error.name}: ${error.message}\n${error.stack ?? ''}`));
  const settle = trackRequests(page);
  const response = await page.goto(new URL(shot.route({world}), world.appUrl).href, {waitUntil: 'load'});
  if (!response?.ok()) throw new Error(`${shot.id}: HTTP ${response?.status()} for ${shot.route({world})}`);
  if (shot.steps) await shot.steps({page, world});
  await shot.ready({page, world}).waitFor({state: 'visible', timeout: 90_000});
  // Brings a target below the fold into view, inside whatever pane scrolls.
  if (shot.scrollTo) await shot.scrollTo({page, world}).evaluate(element => element.scrollIntoView({block: 'center'}));
  await page.evaluate(() => document.fonts.ready);
  await settle(shot.id);
  if (pageErrors.length) throw new Error(`${shot.id}: page errors:\n${pageErrors.join('\n')}`);

  const callouts = await measureCallouts(page, shot, world);
  const image = await page.screenshot({animations: 'disabled', caret: 'hide'});
  const filename = `${shot.id}.png`;
  writeFileSync(join(IMAGE_DIR, filename), image);
  const version = createHash('sha256').update(image).digest('hex').slice(0, 12);
  return {src: `/img/course/${filename}?v=${version}`, alt: shot.alt, callouts};
}

async function main() {
  const args = parseArgs(process.argv.slice(2));
  const world = readJson(WORLD_PATH);
  const shots = (await loadShots()).filter(shot => !args.only || args.only.has(shot.id));
  if (args.only) {
    const missing = [...args.only].filter(id => !shots.some(shot => shot.id === id));
    if (missing.length) throw new Error(`Unknown shot ids: ${missing.join(', ')}`);
  }
  mkdirSync(IMAGE_DIR, {recursive: true});
  mkdirSync(dirname(MANIFEST_PATH), {recursive: true});

  // Shots read the app URL from the world, like every other id they use.
  world.appUrl = args.app;
  const browser = await launchGuardedChrome();
  const manifest = readJson(MANIFEST_PATH, {});
  const failures = [];
  const sessions = new Map();
  try {
    for (const shot of shots) {
      try {
        manifest[shot.id] = await captureShot(browser, shot, world, await personaSession(browser, shot, world, sessions));
        console.log(`PASS ${shot.id}`);
      } catch (error) {
        failures.push(`${shot.id}: ${error.message}`);
        console.error(`FAIL ${shot.id}: ${error.message}`);
      }
    }
  } finally {
    await browser.close();
  }
  const ordered = Object.fromEntries(Object.keys(manifest).sort().map(id => [id, manifest[id]]));
  writeFileSync(MANIFEST_PATH, `${JSON.stringify(ordered, null, 2)}\n`);
  if (failures.length) {
    throw new Error(`${failures.length} of ${shots.length} shots failed:\n${failures.join('\n')}`);
  }
  console.log(`Captured ${shots.length} shots.`);
}

await main();
