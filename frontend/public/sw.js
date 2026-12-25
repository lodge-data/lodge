const CACHE_PREFIXES = ["lodge-shell-", "lodge-read-"];

self.addEventListener("install", (event) => {
  event.waitUntil(self.skipWaiting());
});

self.addEventListener("activate", (event) => {
  event.waitUntil(
    caches
      .keys()
      .then((keys) =>
        Promise.all(
          keys
            .filter((key) =>
              CACHE_PREFIXES.some((prefix) => key.startsWith(prefix)),
            )
            .map((key) => caches.delete(key)),
        ),
      )
      .then(() => self.clients.claim())
      .then(() => self.registration.unregister())
      .then(() =>
        self.clients.matchAll({ type: "window", includeUncontrolled: true }),
      )
      .then((clients) =>
        Promise.all(
          clients.map((client) => {
            if ("navigate" in client && client.url) {
              return client.navigate(client.url);
            }
            return undefined;
          }),
        ),
      ),
  );
});
