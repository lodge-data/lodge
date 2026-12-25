---
name: Bug report
about: Something in Lodge doesn't work the way it should
labels: bug
---

## Summary

<!-- One-sentence description of what's wrong. -->

## Expected behavior

<!-- What you expected to happen. -->

## Actual behavior

<!-- What actually happened. Include error messages, screenshots, or log excerpts if relevant. -->

## Steps to reproduce

1.
2.
3.

## Environment

- Lodge version or git SHA:
- Deployment type: (docker-compose / bare-metal / other)
- Postgres version:
- Browser (if frontend bug):
- OIDC provider (if auth bug):

## Relevant logs

<!--
Please include a correlation ID if you can find one. Every API response
includes an `X-Correlation-Id` header and every log line for a request
has a `correlation_id` field (when LODGE_LOG_FORMAT=json).

docker compose logs api --since 10m | grep <correlation_id>
-->

```
<paste here>
```

## Additional context

<!-- Anything else that might help us reproduce or diagnose. -->
