# Docs build dependency patches

These local packages retain the upstream implementations and licenses. They use
explicit `-lodge.1` versions to identify patched forks; these are not upstream
security releases. The docs-site overrides resolve from each dependency's
package directory to this vendor directory. `npm ci` must reproduce that graph.

- `braces` is based on npm 3.0.3. The parser rejects actual brace or parenthesis
  nesting above 127 levels before recursive compilation/expansion. Escapes,
  quoted strings and bracket literals keep their ordinary behavior. This
  addresses GHSA-vfj7-8cjw-p6xm; a caller option cannot raise the limit.
- `http-cache-semantics` is based on npm 4.2.0. A cache hit must first satisfy
  storage and mandatory revalidation constraints, including shared cookies
  without explicit public/immutable permission and shared proxy revalidation.
  `max-stale` and asynchronous stale revalidation cannot override them. Ordinary
  stale caching and private cookie caches remain supported. This addresses
  GHSA-ch52-4w7c-c8xp.

The original npm tarballs were SHA512-verified against registry metadata.
Run `npm run test:security-deps`, `npm audit`, `npm run typecheck` and
`npm run build` from `docs-site`. The security tests resolve each package through
its actual caller and exercise ordinary behavior as well as both attacks.
Retain this provenance when updating. Replace a fork with a verified upstream
fix when one is published; remove the corresponding override and vendor tree
only after these checks pass against that release.

The sprintf-js fork is shared from `frontend/vendor/sprintf-js` and used by
argparse beneath gray-matter and texture-compressor. GHSA-hp3w-g68c-fv3c has no
fixed upstream release as of 2026-10-09. See that fork's README for its verified
tarball hash and bounded numeric precision policy. Both packages run the same
call-site regression tests through `npm run test:security-deps`; keep the
original npm identity in the security monitoring inventory.
