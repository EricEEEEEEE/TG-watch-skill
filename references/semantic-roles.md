# Semantic roles and VisualIntent

Normalize arbitrary script output into visual roles before selecting a chart or layout.
Roles describe how a value participates in a visual relationship, not its business domain.

## Contents

- Carrier, RepresentationRole, and atomic roles
- Claim roles and relationship signatures
- Allowed presentation transforms
- Missingness, VisualSpec evidence, and role-resolution checks

## Carrier and RepresentationRole

Keep transport and epistemic meaning separate.

- `carrier` answers **how Telegram carries the result**: `text`, `image`, or `video`.
- `representation_role` answers **what relationship the representation has to reality**:
  `evidence`, `editorial`, `hybrid`, or `documentary`.

Use these canonical meanings:

| RepresentationRole | Meaning | Permitted source |
| --- | --- | --- |
| `evidence` | marks, labels, geometry, or frames encode supplied facts | deterministic text/chart/map/diagram/motion |
| `editorial` | an openly interpretive illustration, comic, or metaphor explains a sourced idea without claiming to show the event | generated or human-authored illustration |
| `hybrid` | deterministic evidence and an editorial scene have separate, explicit layers | generated illustration plus source-bound overlay/chart |
| `documentary` | media is presented as a record of an actual person, place, object, or event | verified source photo/video only |

An AI-generated or materially generative-edited artifact can never be `documentary`. Cropping,
resizing, compression, redaction, and deterministic annotation may preserve documentary status
only when the source, digest, and transformations are recorded. Inpainting, scene extension,
object replacement, face generation, or synthetic relighting changes the role to `editorial` or
`hybrid`.
Record transformations as typed allowlisted records with SHA-256 input,
output, and canonical-parameter hashes. The chain begins with unchanged
`original-bytes` and ends at the receipt's exact media digest; free-text logs
are not proof.

Choose `representation_role` before `carrier`. Do not infer role from file type: both an image and
a video may be evidence, editorial, hybrid, or documentary. A text-only answer normally uses
`evidence`.

## Atomic roles

Use only these canonical values in `VisualSpec.semantic_roles` and
`VisualSpec.evidence[].role`:

| Role | Meaning | Examples |
| --- | --- | --- |
| `scalar` | one observed/current/previous numeric value | 98.2%, `$3,210` |
| `delta` | signed absolute or percentage difference | `-51 USD`, `-1.56%` |
| `anchor` | supplied reference or fair value | NAV, oracle, target |
| `threshold` | supplied decision boundary | limit, SLO, trigger line |
| `interval` | range endpoints or bounded window | confidence/expected range |
| `series` | ordered comparable observations | hourly latency samples |
| `category` | discrete grouping or item identity | region, class, ranked item |
| `geo_point` | latitude/longitude or known place | station, incident |
| `geo_path` | ordered coordinates or supplied route | vehicle track |
| `geo_region` | polygon, radius, bounding box | affected area |
| `network` | nodes and edges as one relationship set | dependency graph |
| `sequence` | ordered events, steps, or frames | timeline, process |
| `uncertainty` | confidence, error, quality, or missingness | p10–p90 |
| `status` | caller-supplied discrete state | online, delayed, P1 |
| `source` | evidence origin or supplied method | API, venue, TWAP |
| `time` | observation, event, or generation time | ISO 8601 time |
| `unit` | measurement unit | ms, km, USD |

Treat a label like `P1`, `high`, `safe`, or `cheap` as display data only when it already
exists in the script output. Never derive it from colors or thresholds.

Use labels and context to retain finer qualifiers:

```text
subject                    → headline/context, not an evidence role
current / previous         → scalar
absolute / percent change  → delta
range_low / range_high     → interval
ranked item                → category + scalar
event / step / frame       → sequence + time
node / edge                → network
method                     → source
```

## Relationship signatures

Convert atomic roles into one primary signature:

```text
scalar                                       → state
scalar(previous) + scalar(current)            → state_change
category[] + scalar[]                        → comparison
category[] + scalar[] + supplied/sorted order → ranking
series + time                                → trend
category(parts) + scalar(total)              → composition
scalar(current) + threshold                  → threshold_distance
scalar(current) + anchor                     → value_anchor
scalar(current) + anchor + delta             → discount_premium
scalar(estimate) + interval                  → uncertainty
sequence(events) + time                      → timeline
geo_point                                    → geo_location
geo_point + geo_region                       → geo_location
geo_path or geo_point(origin/destination)    → distance_route
network                                      → network
sequence(timestamped events)                 → timeline
sequence(schedule/agenda entries)            → timeline
sequence(initial/final states)               → before_after
category[] + independent evidence groups     → digest
```

Use a secondary signature only when it supports the primary question. Example: a
`value_anchor` card may include a short `trend` sparkline, but the ruler remains dominant.

## Claim roles

For generated editorial or hybrid work, normalize source assertions into the claim ledger at
`TruthContract.claims` before writing a prompt. Claim roles are not additional
`VisualSpec.semantic_roles`; they control how a claim may participate in generation:

| Claim role | Meaning | Default depiction |
| --- | --- | --- |
| `fact` | sourced factual statement | native text/overlay; metaphor only when explicitly permitted |
| `identity` | person, organization, product, or other identity | normally text-only unless a safe generic metaphor is authorized |
| `location` | place or spatial identity | text/map evidence; never let generation invent geography |
| `metric` | exact number, unit, estimate, or range | deterministic evidence/overlay only |
| `status` | supplied state or transition | native text/overlay plus bounded metaphor when authorized |

Every claim needs an ID, one or more source paths, `risk` (`exact`, `descriptive`, `identity`, or
`location`), sensitivity (`standard`, `sensitive`, or `high-risk`), depiction permission, allowed
entities, and prohibited inferences. Use only `text-only` or `metaphor-source` as depiction
permissions. A `Metaphor` binds permitted source claim IDs and records `must_not_imply`; absence
from the ledger is not permission to invent.

## Allowed presentation transforms

Apply only deterministic transforms whose inputs are present:

- sort comparable items
- format numbers, units, timestamps, and signs
- calculate a display delta from two supplied compatible values
- normalize values to a supplied total
- calculate pixel positions from supplied values
- downsample a series while preserving first, last, extrema, and annotated events
- derive viewport bounds from supplied coordinates

Record every derived display field in `RenderSpec.source_bindings` with its input JSONPaths
and registered executable operation. Keep the source evidence items and their `source_path`
in `VisualSpec`; validation must recompute and compare the exact `verified_result`.

Do not:

- invent missing values
- choose an anchor or threshold
- turn a continuous value into severity without a supplied rule
- infer causality from temporal order
- hide outliers, missing periods, or negative values
- mix currencies, units, or incompatible time windows
- convert a script observation into a recommendation

## Missingness and uncertainty

Represent missingness explicitly:

| Input state | Visual treatment |
| --- | --- |
| field absent | omit the component; do not show zero |
| field unknown | show `Unknown` / `未知` |
| source unavailable | show a muted source-unavailable note |
| stale value | preserve the supplied timestamp and stale label |
| interval supplied | show the interval, not only its midpoint |
| estimated value | label `Estimate` / `估算` and show method if supplied |
| incomparable units | separate panels or text fallback |

Use visual confidence only if confidence is provided. Do not use opacity to imply
uncertainty unless a legend explains it.

## VisualSpec evidence

Compile semantic evidence into `VisualSpec`; do not treat it as renderer input:

```json
{
  "schema_version": "2.0",
  "primary_question": "How far is current value from the stated anchor?",
  "intents": ["value_anchor"],
  "representation_role": "evidence",
  "selected_modality": "image",
  "grammar": "value-band",
  "evidence": [
    {
      "label": "Current",
      "value": "3210",
      "unit": "USD",
      "role": "scalar",
      "source_path": "$.current_price",
      "source_value_json": "3210",
      "representation_authority": "source"
    },
    {
      "label": "Anchor",
      "value": "3261",
      "unit": "USD",
      "role": "anchor",
      "source_path": "$.fair_anchor_price",
      "source_value_json": "3261",
      "representation_authority": "source"
    }
  ]
}
```

`VisualSpec` is the semantic/representation/carrier intermediate representation. For text, the text
compiler/adapter consumes it directly and emits Rich Message plus HTML fallback. For deterministic
evidence image or video, the AI/agent compiles it into a source-bound `RenderSpec`; the
pixel/frame renderer consumes only the latter. Package deterministic work as
`{visual_spec, render_spec}` so validation can reproduce every displayed field.

`selected_modality` is the canonical carrier field; its legacy name is retained for compatibility.
For generated editorial or static hybrid visuals, package `VisualSpec` with a `TruthContract` whose
`claims` field is the claim ledger, plus `GenerationSpec`, instead of pretending stochastic pixels
have deterministic `RenderSpec.source_bindings`. Any deterministic overlay inside a hybrid still
requires normal source bindings.

## Binding rules

- Give every new VisualSpec 2.0 evidence item a canonical `source_path`, canonical
  typed `source_value_json`, and `representation_authority`.
- Use `source` for ordinary original fields, `trusted-schema` only for exact
  host-admitted reserved paths, and `audit-only` for retained values that may not
  authorize display or generation.
- Preserve those paths in text compiler output metadata/rows.
- Give every displayed deterministic `RenderSpec` field a matching `source_bindings` entry.
- Use exactly one of `{"jsonpath": "<evidence source_path>"}` or
  `{"source_path": "<evidence source_path>"}` for copied fields; no extra keys.
- Use `{inputs: [...], operation: "...", verified_result: ...}` for derived fields.
- The operation must exist in the audited renderer registry; prose/free-form formula strings
  are not executable provenance.
- Bind array/series/coordinate members, not only their container label.
- Reject a binding that resolves to a missing, differently typed, or incompatible-unit value.
- Reject renderer-ignored fields and count only active visible targets as evidence
  consumption; hidden/style targets and repeated use of one scalar cannot cover
  a different source value.
- Enforce a closed evidence-role → semantic-target matrix. In particular,
  `source`, `time`, and `unit` may enter only their provenance/display slots;
  current scalar, anchor, threshold, interval, geo, network, and sequence roles
  cannot substitute for one another merely because their values compare equal.
- Enforce ordered input-role signatures for every structural/format operation
  (`zip_items=category+series`, `object_items=series|category`,
  `endpoint_points=geo_point+geo_point`, `format_value_unit=scalar|delta+unit`,
  and the corresponding audited signatures for the remaining registry).
- Bind repeated label/value or relational objects as a complete collection/row,
  through a registered structural operation, or through leaves of the same
  indexed source record. Reject cross-row permutation, record reuse, flat-field
  implicit pairing, and overlapping parent/child binding targets.
- Use only one quantitative unit affix. `prefix`, `suffix`, `unit`, and route
  `distance_unit` are mutually exclusive representation choices, not independent
  facts that may override one another.
- Never search for a “similar” key, infer a number from prose, or substitute zero.

Standalone unbound deterministic image/video `RenderSpec` files are acceptable only as explicitly marked
local/legacy fixtures. They cannot pass production or high-risk acceptance.

## Role-resolution checks

Before rendering, verify:

- every plotted value has a unit or is explicitly unitless
- comparison values share a unit and time basis
- every axis and legend maps back to source fields
- timestamps distinguish observation time from render time
- every repeated visual relationship is executable from source structure; if
  label/value, current/anchor, event/time, endpoint, or node/edge association is
  not encoded, downgrade to text
- supplied uncertainty is visible
- derived deltas reproduce from the shown inputs
- every text field retains `VisualSpec.evidence.source_path`
- every displayed deterministic image/video field resolves through `RenderSpec.source_bindings`
- no color, icon, or title adds an unsupported judgment
- `representation_role` is selected independently from `carrier`
- every generated visible entity, action, relationship, symbol, and quoted phrase is permitted by
  `TruthContract`
- `documentary` artifacts contain a valid hash-bound source-media receipt and no generative pixels
  or semantic edits
