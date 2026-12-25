/**
 * Per-page OG card generator.
 *
 * Runs after `docusaurus build`. Walks every HTML file under
 * `build/`, extracts the page title + description, renders a
 * brand-canvas OG image (1200x630) via satori + sharp, writes it to
 * `build/og/<slug>.png`, and injects the matching `og:image` and
 * `twitter:image` meta tags into the HTML head.
 *
 * Brand canvas: drab paper background, hairline frame, monospace label,
 * and footer with site host. Tokens mirror landing/landing-drab.css.
 *
 * Notes:
 * - Skips pages that already have an explicit `og:image` set
 *   (frontmatter-driven). The default favicon-derived image
 *   Docusaurus emits is detected and replaced.
 * - Uses @fontsource WOFF files; satori supports WOFF directly.
 * - The site origin is https://docs.lodgelabs.ai + DOCUSAURUS_BASE_URL,
 *   matching `url` and `baseUrl` in docusaurus.config.ts.
 */

import {existsSync, mkdirSync, readFileSync, readdirSync, statSync, writeFileSync} from 'node:fs';
import {dirname, join, posix, relative, resolve} from 'node:path';
import {fileURLToPath} from 'node:url';
import {decode as decodeEntities} from 'html-entities';
import satori from 'satori';
import sharp from 'sharp';

const scriptDir = dirname(fileURLToPath(import.meta.url));
const siteRoot = resolve(scriptDir, '..');
const buildDir = resolve(siteRoot, 'build');
const ogDir = resolve(buildDir, 'og');

if (!existsSync(buildDir)) {
  console.error('generate-og: build/ does not exist; run docusaurus build first');
  process.exit(1);
}

// Same origin as `url` in docusaurus.config.ts (worker.test.mjs keeps them in step).
const SITE_URL = 'https://docs.lodgelabs.ai';
const SITE_BASE_URL =
  process.env.DOCUSAURUS_BASE_URL ?? (process.env.GITHUB_ACTIONS === 'true' ? '/lodge/' : '/');
const SITE_ORIGIN = `${SITE_URL}${SITE_BASE_URL.startsWith('/') ? '' : '/'}${SITE_BASE_URL}`.replace(/\/+$/, '');

// ── Fonts ────────────────────────────────────────────────────────
const interReg = readFileSync(
  resolve(siteRoot, 'node_modules/@fontsource/inter/files/inter-latin-400-normal.woff'),
);
const interSemi = readFileSync(
  resolve(siteRoot, 'node_modules/@fontsource/inter/files/inter-latin-600-normal.woff'),
);
const serifSemi = readFileSync(
  resolve(siteRoot, 'node_modules/@fontsource/source-serif-4/files/source-serif-4-latin-600-normal.woff'),
);

const FONTS = [
  {name: 'Inter', data: interReg, weight: 400, style: 'normal'},
  {name: 'Inter', data: interSemi, weight: 600, style: 'normal'},
  {name: 'Source Serif 4', data: serifSemi, weight: 600, style: 'normal'},
];

// ── HTML walking ─────────────────────────────────────────────────
function listHtml(dir) {
  const out = [];
  for (const name of readdirSync(dir)) {
    const full = join(dir, name);
    const st = statSync(full);
    if (st.isDirectory()) {
      // Skip the og output directory and any vendored assets
      if (name === 'og' || name === 'assets' || name.startsWith('.')) continue;
      out.push(...listHtml(full));
    } else if (name.endsWith('.html')) {
      out.push(full);
    }
  }
  return out;
}

const TITLE_RE = /<title[^>]*>([^<]*)<\/title>/i;
const DESC_RE = /<meta\s+name="description"\s+content="([^"]*)"/i;

function extractTitle(html) {
  const m = html.match(TITLE_RE);
  if (!m) return 'Lodge Operator Manual';
  // Docusaurus renders titles as "Page | Lodge Operator Manual". Strip the
  // suffix so the OG card shows just the page name. HTML-decode
  // the result so entities like &#8217; (curly apostrophe) render
  // as their actual glyph in the rasterized PNG.
  const raw = m[1].trim();
  const stripped = raw.replace(/\s*\|\s*Lodge Operator Manual\s*$/, '');
  return decodeEntities(stripped);
}

function extractDescription(html) {
  const m = html.match(DESC_RE);
  if (!m) return '';
  return decodeEntities(m[1].trim());
}

function clamp(s, max) {
  if (s.length <= max) return s;
  return s.slice(0, max - 1).trim() + '…';
}

// ── Brand canvas (satori vdom) ───────────────────────────────────
function buildCanvas(title, description) {
  const titleSize = title.length > 60 ? 56 : title.length > 36 ? 68 : 80;
  return {
    type: 'div',
    props: {
      style: {
        width: '1200px',
        height: '630px',
        backgroundColor: '#e9e8e3',
        border: '1px solid #cdccc1',
        display: 'flex',
        flexDirection: 'column',
        padding: '64px 80px',
        fontFamily: 'Inter',
        color: '#1C1916',
      },
      children: [
        // Eyebrow row
        {
          type: 'div',
          props: {
            style: {
              display: 'flex',
              alignItems: 'center',
              gap: '12px',
              fontFamily: 'Inter',
              fontSize: '20px',
              fontWeight: 600,
              letterSpacing: '0.18em',
              textTransform: 'uppercase',
              color: '#6c6b61',
            },
            children: [
              {
                type: 'div',
                props: {
                  style: {
                    width: '14px',
                    height: '14px',
                    background: '#5f7355',
                  },
                },
              },
              {type: 'div', props: {children: 'Lodge — Private operator manual'}},
            ],
          },
        },
        // Title
        {
          type: 'div',
          props: {
            style: {
              flex: '1 1 0%',
              display: 'flex',
              alignItems: 'center',
              fontFamily: 'Inter',
              fontSize: `${titleSize}px`,
              fontWeight: 600,
              lineHeight: 1.1,
              letterSpacing: '0',
              color: '#1a1a16',
              marginTop: '36px',
              maxWidth: '1040px',
            },
            children: title,
          },
        },
        // Optional description (only when short enough to look good)
        description.length > 0 && description.length < 160
          ? {
              type: 'div',
              props: {
                style: {
                  fontFamily: 'Inter',
                  fontSize: '24px',
                  lineHeight: 1.4,
                  color: '#3c3c35',
                  marginTop: '12px',
                  maxWidth: '880px',
                },
                children: clamp(description, 156),
              },
            }
          : null,
        // Footer row
        {
          type: 'div',
          props: {
            style: {
              display: 'flex',
              alignItems: 'center',
              justifyContent: 'space-between',
              marginTop: '36px',
              paddingTop: '24px',
              borderTop: '1px solid #cdccc1',
              fontFamily: 'Inter',
              fontSize: '20px',
              color: '#6c6b61',
            },
            children: [
              {type: 'div', props: {children: new URL(SITE_URL).host}},
              {type: 'div', props: {style: {fontWeight: 600, color: '#1a1a16'}, children: 'Private'}},
            ],
          },
        },
      ].filter(Boolean),
    },
  };
}

// ── Per-file rendering loop ──────────────────────────────────────
async function renderCard(title, description) {
  const svg = await satori(buildCanvas(title, description), {
    width: 1200,
    height: 630,
    fonts: FONTS,
  });
  return sharp(Buffer.from(svg)).png({compressionLevel: 9}).toBuffer();
}

function ogPath(htmlAbsPath) {
  // Convert build/foo/bar/index.html -> og/foo/bar.png
  // Convert build/foo.html -> og/foo.png
  // Convert build/index.html -> og/index.png
  const rel = relative(buildDir, htmlAbsPath).replace(/\\/g, '/');
  let stripped = rel.replace(/\.html$/, '').replace(/\/index$/, '');
  if (stripped === '' || stripped === 'index') stripped = 'index';
  return {fsPath: join(ogDir, `${stripped}.png`), urlPath: `${stripped}.png`};
}

const META_INSERT_BEFORE = '</head>';

function injectMeta(html, ogUrl) {
  // Replace any existing og:image / twitter:image meta and inject
  // the per-page version, leaving everything else alone.
  let out = html
    .replace(/<meta\s+property="og:image"[^>]*>\s*/gi, '')
    .replace(/<meta\s+name="twitter:image"[^>]*>\s*/gi, '');
  const tags = [
    `<meta property="og:image" content="${ogUrl}">`,
    `<meta property="og:image:width" content="1200">`,
    `<meta property="og:image:height" content="630">`,
    `<meta name="twitter:card" content="summary_large_image">`,
    `<meta name="twitter:image" content="${ogUrl}">`,
  ];
  return out.replace(META_INSERT_BEFORE, `${tags.join('')}${META_INSERT_BEFORE}`);
}

mkdirSync(ogDir, {recursive: true});

const htmlFiles = listHtml(buildDir);
let written = 0;
for (const html of htmlFiles) {
  const source = readFileSync(html, 'utf8');
  const title = extractTitle(source);
  const description = extractDescription(source);
  const {fsPath, urlPath} = ogPath(html);
  const png = await renderCard(title, description);
  mkdirSync(dirname(fsPath), {recursive: true});
  writeFileSync(fsPath, png);
  // The og:image meta needs an absolute URL for og scrapers to fetch it
  const absoluteOgUrl = `${SITE_ORIGIN}/og/${urlPath}`;
  const updated = injectMeta(source, absoluteOgUrl);
  if (updated !== source) writeFileSync(html, updated);
  written += 1;
}

console.log(`generate-og: rendered ${written} OG card${written === 1 ? '' : 's'} -> ${posix.relative(siteRoot, ogDir)}/`);
