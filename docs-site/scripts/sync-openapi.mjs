import {copyFileSync, mkdirSync, statSync} from 'node:fs';
import {dirname, resolve} from 'node:path';
import {fileURLToPath} from 'node:url';

const scriptDir = dirname(fileURLToPath(import.meta.url));
const siteRoot = resolve(scriptDir, '..');
const repoRoot = resolve(siteRoot, '..');
const source = resolve(repoRoot, 'docs', 'openapi.json');
const destination = resolve(siteRoot, 'static', 'openapi.json');

statSync(source);
mkdirSync(dirname(destination), {recursive: true});
copyFileSync(source, destination);

console.log(`Copied ${source} to ${destination}`);
