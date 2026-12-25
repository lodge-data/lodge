// Launches headless Chrome for the docs scripts, after the shared browser
// guard confirms this machine is not already running too many automation
// browsers. Playwright comes from the frontend's dependencies.
import {execFileSync} from 'node:child_process';
import {createRequire} from 'node:module';
import {homedir} from 'node:os';

// `args` adds Chrome switches, for example the video recorder's device scale.
export async function launchGuardedChrome({args = []} = {}) {
  execFileSync(`${homedir()}/.codex/bin/codex-browser-guard`, ['check'], {stdio: 'inherit'});
  const {chromium} = createRequire(new URL('../../../frontend/package.json', import.meta.url))('playwright');
  return chromium.launch({channel: 'chrome', headless: true, args});
}
