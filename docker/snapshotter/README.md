# Workspace thumbnail capture

The worker fetches pending captures every five minutes and renders one workspace
at a time in observer mode. A pending item marked `region` (an app, rendered on its run
page) is photographed as the page's `data-snapshot-target` region alone, without
Lodge's chrome, after `data-snapshot-ready` appears in it (up to 30 seconds). A
page that shows no region within 15 seconds fails instead of being captured. Each capture logs in with the configured snapshot
account and launches a fresh browser in its own process group. The parent closes
its polling session before rendering.

A capture has a 90-second wall-clock deadline, including login, browser startup,
rendering, upload, and cleanup. Three seconds of cumulative cgroup **full** memory
pressure also aborts it. This catches file-backed page reclamation thrashing even
when swap is disabled. On success or failure the supervisor kills any remaining
processes in that capture's process group. A failed capture ends the current batch;
the next polling cycle retries pending work. Failed captures never replace the
last successful thumbnail.

On the managed VM, every capture runs inside the snapshotter's own child of the
runtime memory slice. The kernel limits reads on Docker's backing disk to 8 MB/s
and 256 operations/s across the supervisor and all browser descendants, including
during memory reclaim. Deployment checks the effective limits before cutover.

To verify the supervisor locally:

```sh
python3 -m unittest discover -s docker/snapshotter -p 'test_*.py' -v
```

Run `smoke.py` inside the snapshotter image with the source directory mounted at
`/app`. It uses a local HTTP fixture and checks authentication, branch selection,
observer mode, iframe isolation, JPEG upload, failure handling, and the supervised
subprocess capture, and that an app is captured as its run page's
`data-snapshot-target` region only after the app reports mounted. It requires no
production credentials.

If capture causes production resource contention, stop only `lodge-snapshotter`.
Existing thumbnails and user reviews remain available. Restore the service after
validating the capture limits; do not restart API or database services to clear a
thumbnail-worker stall.
