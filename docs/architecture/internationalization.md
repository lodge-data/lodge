# Internationalization

Lodge supports English, Spanish, Brazilian Portuguese, French, Russian,
Simplified Chinese, and Traditional Chinese (`zh-TW`). A user can select a
language on the sign-in screen or in Preferences. Authenticated preferences are
stored on the user; anonymous preferences are stored in local browser storage.

Locale resolution is, in order: user preference, anonymous browser preference,
tenant branding default, browser language, then English. Chinese script and
region aliases are canonicalized: `zh-Hans` selects `zh-CN`, while `zh-Hant`,
`zh-HK`, and `zh-MO` select `zh-TW`.

The React application uses ICU messages through `useI18n`. React trees mounted
outside the primary provider subscribe to the active application locale rather
than silently falling back to English. Static copy must be
passed to `t`, `rich`, or `defineText`; dates and numbers must use an explicit
locale. The API client sends `Accept-Language` and translates literal FastAPI
error details at the response boundary. Univer loads its matching language
pack, including native Russian and `zh-TW` packs, and Collabora receives the
active locale in its iframe URL.

Run the required frontend checks after changing user-facing copy:

```bash
cd frontend
npm run i18n:extract
npm run i18n:check
npm run i18n:coverage
npm test -- tests/i18n.test.ts tests/i18nCatalog.test.ts
```

`i18n:extract` scans frontend message calls and literal FastAPI
`HTTPException.detail` values. `i18n:coverage` rejects raw Lodge copy in JSX,
component props, display registries, helper returns, validation setters,
deferred error objects, dialogs, notifications, and embedded ICU values. It
also rejects locale-sensitive metadata translated at module startup, because
that would freeze the startup locale, and rejects literal subject or body copy
passed directly to an outbound system-email sender. Lodge-authored onboarding,
digest, delivery-test, and personal-provider-test email uses the recipient or
tenant locale; user-authored operation and pipeline email remains verbatim.
The coverage gate also rejects source-equal English fallbacks in Russian and
Chinese catalogs except for explicit technical identifiers, brands, and
placeholder-only messages. Catalog tests require exact key parity,
matching ICU arguments and selectors, and successful ICU compilation in every
locale. Dynamic customer data, imported document content, model output, source
code, identifiers, and explicitly technical machine-data examples remain
verbatim.

The coverage scanner compares stable file/kind/text findings with
`frontend/scripts/i18n-coverage-baseline.json`, so existing migration debt does
not hide new violations. When a known finding is removed, the check reports it
as fixed; run `npm run i18n:coverage:record` to prune the baseline after
reviewing the remaining findings.

The non-English catalogs record their translation provenance in
`_meta.translation_status`. Machine-seeded strings must receive native-speaker
terminology and screen-fit review before Lodge represents a locale as
professionally reviewed.
