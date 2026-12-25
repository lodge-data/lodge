# Bounded numeric formatting

Fork of `sprintf-js@1.0.3` for GHSA-hp3w-g68c-fv3c. Upstream has no patched successor as of 2026-10-09. Numeric precision outside the ECMAScript range saturates to 0–100 for `e`/`f` and 1–100 for `g`; ordinary precision and string formatting are unchanged. This prevents native `RangeError` from oversized or zero significant-digit formats. Frontend texture-compressor and docs gray-matter use this fork through argparse.

Upstream tarball: https://registry.npmjs.org/sprintf-js/-/sprintf-js-1.0.3.tgz
SHA-512 (base64): D9cPgkvLlV3t3IzL0D0YLvGA9Ahk4PcvVwUbN0dSGr1aP0Nrt4AEnTUbuGvquEC0mA64Gqt1fzirlRs5ibXx8g==

Monitor the original upstream identity and advisory; the local package name is not proof of a fix. Replace only after verifying an upstream fix and rerunning the call-site tests in both packages.
