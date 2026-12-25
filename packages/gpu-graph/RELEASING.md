# Releasing @lodge-labs/gpu-graph

Releases go to npm from GitHub Actions through trusted publishing, so no npm
token is stored anywhere. The package also carries a provenance statement that
links each version to the commit and workflow run that built it.

## First release (once)

npm only lets a package trust a workflow after the package exists, so 0.1.0 is
published by hand from a clean clone of this repository:

```bash
npm login
npm ci
npm publish --access public
```

`prepack` builds `dist/` first. Then, on npmjs.com, open the package's
Settings, Trusted Publisher, choose GitHub Actions, and enter owner
`lodge-data`, repository `gpu-graph`, workflow `publish.yml`, environment
`npm`. In the GitHub repository settings, create the environment `npm` with a
required reviewer, and turn on private vulnerability reporting (Security,
Advisories), which `SECURITY.md` points to.

## Each later release

1. Bump `version` in `package.json` (`npm version <x.y.z> --no-git-tag-version`)
   and move the `Unreleased` entry in `CHANGELOG.md` under the new version with
   its date.
2. Merge to `main` once `ci` is green.
3. Publish a GitHub release tagged `v<version>` and approve the `npm`
   deployment. The `publish` workflow checks that the tag matches the version,
   then builds, tests and packs the tarball in one job. A second job, the only
   one that can mint an npm token, publishes that tarball with provenance. It
   never installs dependencies, so no install script runs next to the token.
4. Check it from a clean directory:

   ```bash
   npm view @lodge-labs/gpu-graph version
   ```
