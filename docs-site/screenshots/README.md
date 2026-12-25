# Documentation screenshots

Screenshots for the course and recipes are captured from a seeded local Lodge
stack, never by hand. Callout positions are measured from the live page, so
re-running the capture after a UI change updates every image and callout.

## Run it

From the repository root, with the ports and private Redis this worktree's
stack uses:

```bash
export LODGE_API_PORT=8410 LODGE_FRONTEND_PORT=5410 LODGE_REALTIME_PORT=1410 FIRECRAWL_PORT=3410
export LODGE_LOCAL_REDIS_URL=redis://127.0.0.1:6410/0
docs-site/screenshots/rebuild-world.sh
cd docs-site && node screenshots/capture.mjs --app http://127.0.0.1:5410
```

`rebuild-world.sh` drops this worktree's local database, starts the stack with
the public basemap configured (the normal start path recreates, migrates and
base-seeds the database), runs `seed_world.py`, then runs `stage_scenes.py`.
It refuses any database that is not local or whose name does not start with
`lodge_`. The seed writes `.world.json` (gitignored, readable only by you) with
ids and freshly generated local test passwords.

`stage_scenes.py` acts the way the course's people and their AI would, through
the same API and MCP endpoint: it sets the setup goal, creates an API key and
uses it as an AI to ask a decision card and draft an access change, gives Theo
a branch with one committed and one open change, adds an action that needs
approval with a run waiting for it, a disarmed automation, a pipeline, and a
saved View as persona. It records the new ids in `.world.json`. Run it once per
rebuild: a second run creates duplicates.

`capture.mjs` refuses any app URL that is not on this machine. Pass
`--only id1,id2` to capture a subset; a shot that depends on an earlier one
(for example `guest-sign-in` needs `public-link` to publish first) must be
captured with it. When a shot fails, the page as it looked is saved in
`.failures/<id>.png` (gitignored).

## Add a shot

Add an entry to the lesson's file in `shots/`:

- `id`: the image name, used in pages as `<Screenshot id="..." caption="..." />`
- `persona`: `owner`, `editor`, `viewer`, or `anonymous`
- `route`: the page to open, built from `world`
- `steps`: what to click to reach the state
- `ready`: the element whose visibility proves the state is reached
- `scrollTo`: optional, an element below the fold to scroll into view first
- `callouts`: numbered boxes, each `{label, target}` where `target` returns a
  Playwright locator

Shots run in file order, and files run in name order, because some change the
world (lesson 9 publishes the app). Capture right after a rebuild.
