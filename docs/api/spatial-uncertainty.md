# Spatial transform uncertainty

Spatial transforms may carry a typed uncertainty distribution as part of the
immutable source claim. A scalar `confidence` is not a substitute for physical
error bounds and is never converted into one.

## Supported representations

Both representations use a left-invariant SE(3) perturbation ordered as
`[x_m, y_m, z_m, roll_rad, pitch_rad, yaw_rad]`.

- `gaussian_se3` supplies a row-major 6×6 covariance. Lodge rejects non-finite,
  asymmetric, or non-positive-semidefinite matrices.
- `bounded_se3` supplies six non-negative half-widths. Translation is measured
  in metres and rotation in radians.

```json
{
  "schema": "lodge.spatial-transform-uncertainty.v1",
  "distribution": "bounded_se3",
  "perturbation": "left_se3",
  "half_widths": [0.01, 0.01, 0.02, 0.0087, 0.0087, 0.0175]
}
```

Reconstruction revisions accept this object as the optional `uncertainty`
field of each entity specification. Source adapters can pass the same payload
with a spatial observation. The payload is validated before persistence and is
part of source-claim replay immutability checks.

## Propagation and refusal behavior

`GET /api/network/site-models/{model_id}/placements` returns an `uncertainty`
object for every placement. Lodge transports uncertainty along the complete
frame path with the SE(3) adjoint:

- Gaussian covariances use first-order independent covariance composition.
- Bounded errors use an absolute-adjoint interval transform and additive
  half-widths, which is conservative under the documented linearization.
- Missing uncertainty on any transform returns `status: unknown` with the
  missing transform IDs.
- Mixed Gaussian and bounded paths return `status: unknown` with
  `reason: incompatible_distributions`; Lodge does not invent a conversion.

The response includes the complete covariance or half-width vector, the
propagation method, every contributing transform ID, and readable per-axis
translation and rotation summaries. Spatial world snapshot schema version 8
freezes the same uncertainty result for replay and audit.

Multi-source spatial belief fusion does not inherit one candidate sensor's
uncertainty. Until a correlated estimator publishes its own covariance, the
derived belief remains explicitly unquantified.
