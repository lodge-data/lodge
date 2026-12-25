# Security policy

## Supported versions

Security fixes go into the latest release. There is one supported line at a
time.

## Reporting a vulnerability

Please report privately, through GitHub's
[private vulnerability reporting](https://github.com/lodge-data/gpu-graph/security/advisories/new)
for this repository. Include what you ran, what you expected, and what
happened. We acknowledge reports within three working days and agree a
disclosure date with you once a fix is ready.

`decodeGraph` reads `.ggraph` files, and viewport streaming takes windows of
nodes and edges from whatever backend `fetchWindow` calls. A crafted `.ggraph`
file or window that crashes or hangs the page, or makes the decoder read
outside its buffers, is in scope.
