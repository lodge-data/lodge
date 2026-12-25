# API stalls

An API process can stop serving while the host, PostgreSQL and Redis all stay
healthy. From nginx it looks like a burst of slow requests across unrelated
endpoints (many end as `499` when the browser gives up), about one replica's
share of traffic. Two causes look the same from outside:

- the process's event loop is blocked, so no async code runs, or
- every thread in the sync-handler pool is busy and requests queue for one.

`backend/core/observability/stall_watchdog.py` runs in every API process. A
heartbeat on the event loop records when the loop last ran and how busy the
thread pool is. A separate thread checks every second. When either stall
passes 5 seconds it logs one warning with every thread's stack, the event-loop
thread first. When the stall ends, it logs the stall's length. Stack dumps are
limited to one per minute per process. Stacks carry file, line and function
only, never variable values.

## Finding a stall

```bash
for c in $(sudo docker ps --format '{{.Names}}' | grep lodge-api-); do
  echo "== $c"
  sudo docker logs --since 2h "$c" 2>&1 | grep -A80 -E "API (event loop has not run|thread pool exhausted)"
done
```

- **Event loop has not run:** the `[event loop]` thread's innermost frames
  are the blocking code, usually synchronous I/O or CPU work inside an
  `async def` handler. Move it to `run_in_threadpool` or make the handler a
  plain `def`.
- **Thread pool exhausted:** read what the pool threads are waiting on. A
  shared lock, a slow upstream, or the database pool each show up as many
  threads parked on the same frame.

To time a stall from the edge, match the dump's timestamp against nginx:
`sudo docker logs --since 2h lodge-nginx` prints `rt=` (seconds) per request.

The admin endpoint `GET /api/admin/system/threads` returns the same snapshot
on demand, but a process whose event loop is blocked cannot answer it.
