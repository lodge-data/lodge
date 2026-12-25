# Discriminated response generation

`modelOneOf.mustache` extends the upstream `typescript-fetch` template from
OpenAPI Generator **7.14.0**, pinned in `openapitools.json`. The original
template SHA256 is
`d907bd7f51fb1709e17d5a4e5da7bd86c06169178ece9ddeee1555dd728d5006`.
Its branch without a discriminator remains unchanged.

The pinned generator drops closed-object and nullable-scalar information from
its template model. `scripts/check_sdk_discriminators.py` verifies exact
declared mappings to closed components and passes their original top-level
field rules through the generator configuration. The template validates those
rules, imports the declared component converters, and preserves their complete
normal response fields. Nested objects keep their existing component behavior.
Unsupported or open mappings stop generation rather than silently weakening it.

`models.mustache` also retains the pinned upstream dispatch, except that composed
`anyOf` aliases without object fields use `modelAnyOfAlias.mustache`. The upstream
models template SHA256 is `98fe5d9746251f20fba4d8876fa27da9493c643af57f7986ea0665afbbee4e95`.
Those aliases retain their declared primitive, nullable, date, object and literal
types and the existing converter exports. Previously opaque composed references
and containers retain complete raw wire objects and unknown elements; they do
not apply model converters, camel-case wire keys or convert dates inside raw
containers. Discriminated response types project only declared fields
and bind the exact wire tag, avoiding the generator's widened tag and root index
signature while preserving open nested metadata.

The existing normalizer remains enabled. Canonical free-object/null title
evidence repairs lost null members only when every occurrence has the same
free-object family. Ambiguous, closed and structured title reuse is excluded;
unresolved untyped aliases retain their prior opaque `{}` representation.

Run `npm run test:types` in `sdks/generated/typescript` after generation. It compiles
ordinary endpoint-return use and expected type errors; the runtime wire tests
separately verify complete normal results and committed receipts.
