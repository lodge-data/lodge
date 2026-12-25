# Lodge docs site

This package renders the public Lodge product documentation from `docs/`. The Markdown files remain the source of
truth; `docs-site` owns the Docusaurus shell, task-oriented sidebar, API reference, search metadata, and deployment.

Operator runbooks can remain in `docs/` without appearing in the public sidebar. Do not add deployment secrets,
customer details, internal planning notes, or confidential operational evidence to any route included by Docusaurus.

## Visual theme

The docs shell imports a shared brand token file with the warm dark palette and Archivo/Azeret Mono
font families used by the Lodge website. That file is not in the public repository, so the site currently builds only
in Lodge's private one. Change shared colors and font families there; keep article,
sidebar, and API-reference layout rules in `src/css/custom.css` and the corresponding components.
The docs load the same Google Fonts stylesheet as the landing site and use a fixed dark theme.

## Local development

```bash
cd docs-site
npm install
npm run start
```

The start and build scripts copy `../docs/openapi.json` into `static/openapi.json`. Do not edit the copied file.

## Build and verify

```bash
npm run typecheck
npm run build
```

The build generates a sitemap and one Open Graph image for each rendered route. Broken links fail the build.

The build also writes the files AI assistants read (`plugins/llms-txt.ts`): `llms.txt`, `llms-full.txt`,
and every page as Markdown next to its HTML route (`/capabilities/ontology.md`). `npm run test:llms-txt`
tests the conversion. `worker.js` serves the built static assets.

## Screenshots

Image URLs under `/img/` are cached for 30 days. When replacing a capture, update every reference with a new
content-hash query (`?v=<sha256-prefix>`) so returning readers receive the new pixels.

Capture the running application at a device scale factor of at least 2. Check the device pixel ratio inside embedded
frames as well as the outer page; a high-resolution outer screenshot can still contain a low-resolution canvas.
Wait for fonts, map tiles, and images to finish loading before capturing.

Frame the surface the instruction discusses. Use separate map and inspector details when a full workspace makes
labels too small at the article's normal width. Preserve map-provider attribution in the image or adjacent caption.
Review every figure in the built site at desktop and mobile widths, including the actual label text.

Measure annotation rectangles from the live controls. Subtract the capture crop's origin before converting each
rectangle to percentages of the crop width and height. Check that borders enclose the intended control and numbered
markers do not obscure its text. Keep narrow inspector figures at an explicit display width.

With the built site served locally, run `node scripts/check-screenshot-figures.mjs <base-url>` from `docs-site/`.
It uses the frontend's Playwright installation to check image density, loading, callout bounds, clipped markers,
and page overflow at desktop and mobile widths. Visual review is still required for framing and text readability.

## Deployment

Lodge deploys `docs-site/build/` to Cloudflare Workers at
`docs.lodgelabs.ai`. The old host, `docs.joinlodge.com`, is still attached to the worker, and `worker.js`
answers every page there with a 301 to the same path on `docs.lodgelabs.ai`. Bundles, images and OG cards skip the
worker (`run_worker_first`), so pages already cached on the old host still load them from it. The public origin is fixed in `docusaurus.config.ts`. Configure this production variable:

- `DOCUSAURUS_BASE_URL=/`

The GitHub `Docs Site` workflow validates the build on pull requests and `main`.
Cloudflare Workers Builds deploys changes from `main`.

The documentation is public. Do not place Cloudflare Access in front of the custom domain. Static security and cache
headers live in `static/_headers`; crawler policy lives in `static/robots.txt`.
