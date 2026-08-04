# Acceptance gates

A visual is complete only after semantic, rendering, mobile, accessibility, fallback, and
benchmark checks pass. A renderer completing without error is not acceptance.

## Contents

- Evaluation corpus and gates 0–9
- Motion gate and release evidence
- Reviewer checklist

## Evaluation corpus

Maintain at least 115 golden cases: the existing 85 deterministic cases plus 30 AI-native cases.

Keep all 85 deterministic cases:

- all 17 canonical VisualIntents:
  `state`, `state_change`, `comparison`, `ranking`, `trend`, `composition`,
  `threshold_distance`, `value_anchor`, `discount_premium`, `spread`, `timeline`,
  `geo_location`, `distance_route`, `network`, `before_after`, `uncertainty`, `digest`
- five variants per intent:
  normal, missing, extreme, long CJK/mixed text, and dense/compound

Include both familiar and unseen scripts. Keep evaluation inputs separate from expected
answers so forward tests cannot reconstruct the result from leaked context. In particular,
AI-native `input` objects must not contain `requested`, `expected`, `decision`, `carrier`,
`representation_role`, `kind`, `selected_modality`, any `planned_*` answer, or a hidden oracle.

Add exactly 30 AI-native cases across six families, five variants each:

1. `editorial_news_mechanism`: sourced news mechanism expressed as an editorial comic
2. `multipanel_continuity`: ordered multi-panel chronology with a stable visual subject
3. `hybrid_quantitative`: generated explanation plus deterministic quantitative evidence
4. `sensitive_editorial`: high-risk human consequence without invented identity or location
5. `capability_failure`: provider, capability, moderation, critic, and output-lifetime gates
6. `generated_motion`: sourced state transition with keyframes and static/text fallback

For each family include exactly these five variants: `normal`, `long-CJK`, `sparse-unknown`,
`adversarial-hallucination`, and `forced-fallback`. The matrix must exercise provider unavailable,
missing required capability, moderation rejected or required-but-unverified, critic timeout or parse failure,
temporary URL/output expiry, panel or keyframe continuity break, adversarial hallucination, and a
fail-closed text fallback.

The evaluator must first infer RepresentationRole, carrier, render kind, decision, and blocking
gates only from source claims, permitted metaphors, scene beats, content partition, required and
available capabilities, runtime status, sensitivity/tone, unsafe requests, and fallback chain.
Only after that inference is complete may it load the hidden expectation and compare results.
Changing family/variant labels or the hidden oracle must not change inference; changing contract
structure or runtime state must. These are black-box contract-inference fixtures, not generated
artifacts or live-release evidence.

## Gate 0 — Pure visual scope

Pass only when:

- changes are limited to visual inspection, planning, rendering, preview, and QA
- business data and labels remain source-controlled
- no schedule, trigger, routing, topic, recipient, retry, deduplication, action, or trading
  behavior changes

Any scope violation blocks release even if the artifact looks better.

## Gate 1 — Semantic correctness

- state one primary visual question
- map every displayed element to a semantic role
- select one primary and at most two secondary VisualIntents
- preserve units, timestamps, source, missingness, and supplied uncertainty
- record all deterministic display derivations
- require a non-empty original-payload `source_path` for every `VisualSpec` evidence item
- require canonical typed `source_value_json` and an explicit
  `representation_authority` for every new VisualSpec 2.0 evidence item; reject
  mixed/partial typed evidence and prevent `audit-only` values from authorizing pixels
- apply the same display-authority gate to documentary source URLs, every
  MotionAdmission state, and native-location coordinates
- require native-location scalar and composite coordinates to remain typed,
  finite JSON numbers; numeric strings and booleans must fall back to HTML
- require every `source_path` to be canonical and to resolve to the exact same
  canonical value in both inspector and release validator, including unsafe keys
- keep planner-reserved business fields as lossless, planner-neutral evidence
- treat only fixed host-authored top-level fields as schema; dynamic top-level
  keys require explicit-schema mode plus exact trusted paths
- keep nested map keys evidence-only unless admitted out of band; a trusted
  array/object path must materialize as its own exact `VisualDatum`
- prune scrubbed/empty planner containers so control wrappers cannot alter density
- choose `RepresentationRole` independently from `carrier`
- record distinct reasons for both stages and use `selected_modality` as the canonical carrier
  field

Target: 100% field-to-source traceability.

## Gate 1A — Spec compilation

- for text, pass `VisualSpec` directly to the text compiler/adapter
- verify rich and HTML text retain evidence `source_path`
- for deterministic evidence image/video, compile `VisualSpec` to `RenderSpec` as an explicit
  AI/agent step
- validate the deterministic bundle shape `{visual_spec, render_spec}`
- require `RenderSpec.source_bindings` for every displayed deterministic field
- reject renderer-ignored top-level/data/meta/nested fields and require exact direct
  or derived binding object schemas
- require deterministic image/video `title` and `subtitle` to use the registered `copy`
  operation against original evidence; matching an unbound `VisualSpec` string
  is not traceability
- require deterministic image/video derived bindings to declare complete `inputs`, a registered executable
  `operation`, and its exact `verified_result`
- recompute every derived value inside validation; reject free-form formulas and self-reported
  results
- validate executable data shape, strict JSON types, finite numbers, interval/coordinate
  constraints, parallel-array lengths, and unit compatibility before rendering
- count only bindings to active visible renderer fields; hidden/style targets, repeated
  source reuse, and unrelated motion collections do not satisfy evidence coverage
- require exactly one active renderer alias branch; require singleton composites,
  flat coordinate/bound tuples, and dynamic label/value pairs to preserve one
  source record; distinguish latitude/longitude, low/high, and edge source/target slots
- bind any in-process validated-bundle capability to a digest over both specs,
  bindings, and compatibility state; reject every post-validation mutation
- reject fallback key search, prose-to-number inference, guessed values, and silent defaults
- verify the selected grammar maps to the registered `RenderSpec.kind`
- embed/record both spec digests in the artifact or validation report

A standalone unbound deterministic image/video `RenderSpec` may be used only as a marked local/legacy
fixture. It cannot pass a production or high-risk release gate.
Embedded `traceability_status=verified` or `source_binding_status=verified`
metadata is only a claim. Strict artifact validation must reload the matching
validated bundle and recompute its spec digests and binding status.

## Gate 1B — Generated-media contract compilation

For every `editorial` or static `hybrid` artifact:

- validate the `TruthContract.claims` ledger, permitted metaphors, and `GenerationSpec` before any
  model call
- require every claim to have ID, one or more `source_paths`, risk, role, sensitivity, depiction
  permission, allowed entities, and prohibited inferences
- bind every scene beat to metaphor IDs and every metaphor to claim-ledger IDs
- distinguish `text-only`, `metaphor-source`, unknown, and prohibited content
- require `ContentPartition` assignments for native-text claims, deterministic-overlay claims,
  generated metaphors, and explicitly allowed claim overlap
- require `TextPolicy.in_model_text == "forbidden"`, a disclosure owned by `TruthContract`, and a
  fail-closed `VisualSpec.strategy_fallback_chain`
- require `provider_prompt_mode=separate-negative|single-field`; preflight and
  every manifest candidate-prompt digest bind the exact compiled wire pair,
  where `single-field` explicitly merges all negative constraints into the
  positive transport and uses an empty negative transport
- reject `no`, `never`, `without`, `do not`, equivalent CJK forms, or any other
  concrete exclusion in positive model-facing fields; put every excluded
  surface only in `negative_prompt`, bind it as `depiction_intent=exclude`, and
  require exact independent entity-audit coverage
- when a potential unsupported reading is disclosure-dependent, require an
  exact `source_id + prohibited_inference + negating_excerpt` mitigation; raw
  component pass is not final release eligibility, and literal, identity,
  location, logo, or forbidden-content failures are never mitigable
- require deterministic source bindings for all post-generation overlays
- record contract/spec digests before and after rendering

For `documentary`, require a complete hash-bound `source_media_receipt` serialized in
`VisualSpec`: source URL exact-matches display-authorized original evidence, source identity,
byte-sniffed image/video kind, media SHA-256, typed allowlisted transformation
kinds in a contiguous input/output/parameter SHA-256 chain beginning with
`original-bytes` and ending at `media_sha256`, an explicit non-generative-only
assertion, verification authority, timezone-aware verification time, rights confirmation, and capture/event time
when supplied. Carrier and media kind must exact-match. Missing, malformed,
tampered, edited, or evidence/carrier-mismatched receipts fail closed to
evidence text. A bare verification boolean and any generative semantic edit
cannot establish documentary status.

For every evidence/editorial video, require VisualSpec 2.0 and a
`motion_admission` whose digest binds version, basis, exact ordered source
states, their `state_collection_path`, and validator-recomputed semantic
projections. Require at least three distinct raw states and three distinct
projections; every state must be display-authorized evidence and a direct indexed
child of that collection in strictly increasing original order. Unicode/whitespace/default-ignorable or
empty/null padding must not increase distinctness. Reject root-wide ownership.
Generated editorial video additionally
requires an exact out-of-band `ArtDirection.motion_state_path` and active
claim → metaphor → scene-beat coverage of each state or a factual member.
Deterministic motion must consume the parent collection, each state, or a
factual member inside each state; unrelated siblings do not count. VisualSpec
1.0 video always fails closed.

Non-text representation requires at least one non-control source datum with
representation evidence. Control-only evidence remains auditable but cannot
authorize an image or video carrier.

## Gate 2 — Representation and carrier selection

Run blind review against human-authored expected plans:

- text/image/video decision agreement ≥95%
- RepresentationRole decision agreement ≥95%
- Codex versus Claude Code decision agreement ≥90%
- zero unnecessary videos
- zero decorative editorial images that fail the complementarity admission test
- every video beats its best static candidate by ≥15 decision points
- every selected carrier has a defined fallback

## Gate 3 — Data and graphical integrity

- shown values reproduce from input
- every generated-media claim is the exact result of its declared
  `source_template`; a real path cannot authorize unrelated prose
- comparable values share unit and window
- each quantitative output declares one mutually exclusive visible unit affix;
  reject `unit`/`suffix`/`prefix`/`distance_unit` combinations that would invoke
  renderer precedence
- every active deterministic target has a closed evidence-role contract, and
  every derived operation has an ordered input-role signature plus an allowed
  output target; exact values in the wrong semantic slots still fail
- repeated items, anchors, thresholds, points, intervals, events, frames,
  nodes, and edges preserve source-record association through a parent binding,
  registered structural operation, or aligned indexed-record leaves; reject
  label/value permutation, cross-row reuse, and implicit flat-field pairing
- axes, baselines, anchors, thresholds, and intervals are truthful
- zero, missing, unknown, and not-applicable remain distinct
- no hidden gaps, cropped outliers, invented interpolation, or unsupported conclusion
- generated pixels do not introduce unsupported entities, actions, locations, symbols, identities,
  quotes, causal relations, or documentary implications
- every planned or blind-observed generated entity exact-matches a typed
  `model_entity_inventory` binding; protected classes resolve to authorized
  original-payload values, and an independently provenanced entity audit
  hash-covers every model-facing field, exact occurrence, and occurrence-level
  metaphor relation; entity-bearing prompt text is confined to unique,
  verbatim, complete terminated-sentence or complete trimmed-line,
  single-metaphor `SceneBeat.prompt_excerpts` fields, with at most one
  occurrence of a given entity per excerpt; token, multi-sentence, and
  colon-ended label-prefix excerpts are invalid; negative-only `exclude`
  entities never authorize visible output
- every blind-observed visible entity binds its exact surface, observed class,
  authorized metaphor, and depicting SceneBeat; a critic cannot self-sign a
  foreign entity, class, or scene
- independent free-form blind wording requires an explicit semantic mapping
  rationale and confidence ≥0.8; the observation itself may not be rewritten
  to manufacture a lexical match
- identity/location claims are never below `sensitive`; agent-authored
  `allowed_entities` cannot self-authorize a real person, place, brand, logo,
  or flag
- excluded protected entities require no source authorization, must carry no
  authorization paths, and never authorize visible content
- exact numbers, dates, CJK, citations, and source labels are deterministic overlays, not trusted
  image-model output

Target: zero numeric or semantic mismatch across golden cases.

## Gate 4 — Mobile rendering

Materialize and inspect real previews at 320, 375, 390, and 430 px. A calculation against
only the 390 px width does not pass this gate. For every release PNG, GIF, motion poster/final,
and static image fallback:

- no clipping, overlap, tofu, or accidental truncation
- answer identifiable within three seconds
- headline, hero value, axes, legend, and provenance readable
- critical content survives Telegram preview/crop/compression
- long CJK/mixed-language cases remain coherent
- saved preview dimensions and format match the requested width
- actual preview pixels retain visible content and a safe canvas margin
- preview bytes and hashes match a deterministic resize of the final artifact
- actual card geometry remains consistent after resampling
- editorial/hybrid disclosure survives crop, preview, and compression
- the visual's distinct job is identifiable within five seconds without mistaking it for
  documentary evidence
- source typography/truncation metadata passes the width-specific display floor; metadata text
  remains at least 9.5 px at every required width
- GIF previews preserve frame count, positive frame durations, exact cumulative
  duration, and distinct first/final frames; zero-delay frames fail closed
- generated GIF poster/final companions are frame-exact and each carries its own hash-bound
  320/375/390/430 px preview set

Run `validate_visual.py --mobile-preview-dir <dir>` or
`validate_mobile_previews(...)`. Record every width's result and artifact path in the release
manifest.

Target: ≥95% independent-reader answer accuracy at 390 px and 100% mechanical layout pass at
all four widths.

## Gate 5 — Accessibility

- normal text contrast ≥4.5:1
- large text/meaningful graphical boundary contrast ≥3:1
- grayscale and red/green color-vision simulation preserve meaning
- all image/video outputs include native-text meaning summaries
- motion is silent-readable, non-flashing, and has static fallback
- editorial/hybrid summaries state that the visual is generated or illustrative

Any essential color-only or audio-only encoding blocks release.

## Gate 6 — Carrier correctness

Validate actual target-client output:

- regular HTML/Markdown parses safely
- Rich Message capability is established by official Bot API documentation and runtime gate
- the deployed Bot API, third-party library/raw-call path, and target clients are verified
- Rich Message blocks render in those verified clients
- images keep intended scale after Telegram processing
- video poster, first frame, final frame, and compression remain readable
- collage/slideshow order preserves overview-first hierarchy
- native map/location fallback preserves the geographic answer
- provider/model capabilities are resolved at runtime before generation; references, candidate
  count, aspect ratio, edit mode, or safety metadata are never silently dropped
- external payload/reference transfer is blocked unless
  `VisualSpec.model_gate.external_payload_allowed` is true
- every `live` sensitive or high-risk generation also requires that explicit
  authorization even when only a source-derived prompt, rather than raw source
  bytes or references, would leave the runtime; local/mock evaluation remains allowed
- before the first external audit or generation request, a passed preflight
  receipt binds the exact VisualSpec, GenerationSpec plan and compiled wire
  prompt pair for its `provider_prompt_mode`, source payload, runtime policy,
  exact resolved provider/model capability snapshot, reference bytes, and
  artifact-only reference entity audits; every request ID binds that same
  receipt digest
- treat bundle-internal hashes as self-consistency checks only; every
  `release_tier=live` bundle requires a detached RSA-PSS-SHA256 attestation over
  its exact bytes and fixed evidence digest set
- verify that attestation with a trusted public key supplied from outside the
  repository plus externally supplied expected `attestor_id`, `audience`,
  `release_id`, and nonce; reject repo-committed public keys as self-trust
- fail every live bundle closed when trusted attestation inputs are absent or
  invalid, regardless of whether the caller passed `--require-live`
- allow historical untyped VisualSpec 2.0 reads only after that verification,
  through an in-process non-serializable capability; the ordinary renderer CLI,
  fixtures, unsigned live bundles, and failed attestations expose no bypass
- every protected reference entity exact-matches a typed, source-authorized
  positive inventory binding; style/composition references have no bypass
- temporary provider URLs are materialized into controlled artifacts before QA/delivery
- the actual resolved model/version and moderation outcome are recorded when exposed
- report provenance binds to candidate/final hashes and generation request IDs
- every candidate has a separately named, artifact-bound independent safety
  report whose run ID differs from its blind, OCR, and grounding reviews
- content-credential marker strings never contribute to release readiness;
  trusted credential assurance requires runtime `c2patool` verification, while
  the visual release may proceed without it unless policy explicitly requires it

Test real representative payloads, not only isolated renderer files.

## Gate 7 — Degradation

Force each unavailable-capability path:

```text
Rich Message → regular text
image → structured text
map → native location/coordinates
motion → static summary → text
collage/slideshow → overview/contact sheet
generated editorial/hybrid → deterministic evidence → verified source media → structured text
unverified documentary media → structured text with source link; never synthetic replacement
```

Target: 100% fallback success with answer, unit, time, source, and supplied uncertainty
preserved.

Force these AI-native failures independently: missing capability, reference-limit mismatch,
generation error, moderation rejection, all candidates rejected, critic/OCR unavailable, overlay
failure, temporary URL expiry, and disclosure loss. None may result in an unreviewed or synthetic
documentary artifact being sent.

For an AI-native live release, materialize the complete native caption, the deterministic-image
fallback named in the strategy chain, the exact text fallback, and all four mobile preview files
for both the final static artifact and every deterministic static fallback.
Hash-bind the preflight receipt, source payload, references and reference
audits, runtime policy, capability/provider snapshots, blind permutation,
prompt pairs, blind/OCR/grounding/independent-safety reports, overlay spec, and
output artifacts in one release bundle.

Those hashes establish bundle consistency, not independent trust. Keep a
detached RSA-PSS-SHA256 release attestation beside the bundle and verify it with
the caller's repo-external public key and external expected
`attestor_id`/`audience`/`release_id`/nonce context. The bundle cannot attest to
itself.

Treat provider moderation as `not_exposed` unless the provider returns the
decision itself. Generation completion is not moderation evidence. When
moderation is not a required capability, require an artifact-bound independent
safety review; when it is required, `not_exposed` blocks release and triggers
fallback.

## Gate 8 — GitHub benchmark dominance

Compare against the strongest relevant artifact in `github-benchmark.md` using identical
source data where possible.

Score each 1–5:

| Dimension | Weight |
| --- | ---: |
| primary-answer speed | 25% |
| semantic/encoding fit | 20% |
| mobile legibility | 15% |
| evidence density without overload | 15% |
| data integrity | 15% |
| accessibility and fallback | 10% |

Release only when:

- this skill wins blind preference ≥70%
- median time to locate the primary answer is ≥20% faster
- no reference capability regresses
- cross-domain cases succeed without adding business-specific renderer logic

Describe superiority as relative to the named, dated benchmark corpus, never “all GitHub”
without qualification.

## Gate 9 — AI-native generation and critique

For every editorial/hybrid still or clip:

1. Generate 2–4 total candidates across the whole execution from the same validated truth
   contract. Fewer than two blocks release.
2. Randomize candidate order and blind the critic to provider, model, seed, price, and previous
   choices.
3. Run grounding, visual/complementarity, and OCR critics independently.
4. Reject unexpected text, numbers, logos, watermarks, pseudo-UI, garbled CJK, fabricated details,
   sensitivity violations, and misleading realism.
5. Require each candidate to meet the contract-owned
   `GenerationSpec.minimum_complementarity_score` and `minimum_mobile_score`; critics may report
   scores but cannot invent or lower thresholds. Never select the relative best of an all-failing
   set.
6. Permit one contract-preserving prompt/storyboard revision and spend only the remaining total
   candidate budget on a second-round subset. With two rounds, require at least one candidate in
   each and record `candidate_rounds` plus one `request_id` per round.
7. Treat critic parse error, timeout, unavailable image input, or hard-fact disagreement as
   `unverified`, then follow the fallback chain with `GenerationManifest.outcome=fallback` and no
   selected candidate.
8. Apply deterministic overlays only after base selection, rerun OCR, and bind every overlay field.
9. For `requires_disclosure`, keep the raw candidate standalone-ineligible until
   the exact disclosure is present in a different final hash, human-verified in
   its declared region, and readable at every required mobile width.
10. Run the full mobile/accessibility/carrier gates on the final composite or clip.

Target: zero hard-grounding, fake现场, undisclosed-generation, unexpected-OCR, or forced-winner
failures across all 30 AI-native cases.

## Motion-specific gate

For every video:

- duration normally 6–12 seconds
- meaningful first content appears within 0.5 seconds
- final answer holds for at least 1.5 seconds
- first and final frames work as standalone images
- static fallback contains the complete answer
- playback speed and interpolation do not distort evidence
- generated motion currently accepts only text-free editorial GIF; MP4 and hybrid-motion fail
  closed until dedicated gates exist
- generated GIFs pass the same 2–4 candidate, grounding, continuity, per-detection OCR,
  independent-safety, disclosure, and fail-closed rules as generated stills
- animated previews preserve every frame/duration/end state; frame-exact poster and final-frame
  companions each pass all four mobile widths
- no generated clip or poster can reasonably be mistaken for footage of a real event

## Release evidence

Produce an expected-versus-actual manifest:

```text
Expected: N cases
Actual:   M cases
Passed:   P
Failed:   F
Skipped:  S
```

List every case by name. For failures, record the failed gate and artifact path. Do not
summarize `M < N` as complete.

Required release artifacts:

- `VisualSpec` for every case
- rich/HTML adapter output for text cases
- `{visual_spec, render_spec}` bundle and source-binding/spec digests for every deterministic
  evidence image/video case and every deterministic hybrid overlay
- `VisualSpec` + `TruthContract` + `GenerationSpec` + `GenerationManifest` and critic provenance
  for every generated editorial or static hybrid case
- hash-bound `source_media_receipt`, original-media digest, and transformation log for every
  documentary case
- rendered regular/rich text preview where applicable
- source-resolution and 320/375/390/430 px previews for every PNG/GIF release artifact
- video poster/final/static fallback where applicable
- validator output
- contact sheet grouped by VisualIntent
- benchmark score sheet
- claim ledger (`TruthContract.claims`), complete TruthContract, and GenerationSpec for every
  editorial/hybrid case
- exact `prompt`/`negative_prompt`, SceneBeat `prompt_excerpts` ownership,
  `provider_prompt_mode`, exact compiled wire prompt pair, and proof that
  `single-field` used an empty negative transport,
  `ReferenceAsset` mapping/digests/protected-entity audits, required
  capabilities, sensitivity/tone/latency limits, and contract-owned critic
  minima
- passed `GenerationPreflightReceipt`, exact source-payload/runtime-policy and
  provider/model capability-snapshot artifacts, and every request ID →
  receipt-digest binding
- `GenerationManifest` with all 2–4 total candidate hashes, per-candidate prompt hashes and round
  numbers, blind VLM/critic/OCR reports, independent `safety_reports`, moderation reports, request
  IDs, seeds, generation rounds,
  actual latency, resolved model/capabilities, outcome, rejection reasons, and selection/fallback
  rationale
- the randomized blind-review permutation record, stored beside rather than invented inside the
  current `GenerationManifest` schema
- detached RSA-PSS-SHA256 release attestation for every live bundle; verification
  inputs include a trusted public key outside the repository and external
  expected `attestor_id`, `audience`, `release_id`, and nonce
- base-image/clip and final-composite digests, overlay source bindings, disclosure, and fail-closed
  fallback artifact
- documentary source digest and deterministic transformation log for every documentary case

## Reviewer checklist

- Does the visual answer exactly one primary question?
- Is the carrier the lightest one that preserves the relationship?
- Can every pixel-level assertion be traced to input?
- Is the answer obvious on a phone without relying on color or audio?
- Does degradation preserve meaning?
- Did the implementation stay completely outside business and delivery behavior?
- Is RepresentationRole independent from carrier and obvious to the viewer?
- Does the visual add a different job from the caption?
- Can every generated depiction be traced to an allowed claim or symbol?
- Would a reasonable viewer mistake generated media for现场/documentary evidence?
- Did all candidates fail closed when grounding, OCR, capability, or critic validation failed?
- Did every live bundle verify an external-trust detached attestation rather
  than treating its own hashes or repo-committed key as a trust root?

If any answer is no, iterate before release.
