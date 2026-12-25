/** Keep server-side dependency fetches on esm.sh, including redirects. */
export function restrictedCompilerFetch(upstream: typeof fetch): typeof fetch {
  return async (input, init) => {
    let url = new URL(String(input));
    for (let redirects = 0; redirects <= 5; redirects += 1) {
      if (url.origin !== "https://esm.sh" || url.username || url.password) {
        throw new Error("Dependency fetch is restricted to https://esm.sh.");
      }
      const response = await upstream(url, { ...init, redirect: "manual" });
      if (![301, 302, 303, 307, 308].includes(response.status)) return response;
      const location = response.headers.get("location");
      await response.body?.cancel();
      if (!location || redirects === 5) throw new Error("Dependency redirect limit reached.");
      url = new URL(location, url);
    }
    throw new Error("Dependency redirect limit reached.");
  };
}
