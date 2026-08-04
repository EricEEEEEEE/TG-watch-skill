# AI-native signal-funnel example

> **Frozen migration fixture — do not use its VisualSpec as a new authoring
> template.** The checked-in `visual-spec.json` and signed release bundle are a
> historical, all-untyped VisualSpec 2.0 sample retained byte-for-byte so its
> detached attestation remains valid. They are readable only through the
> external-attestation-gated legacy path. New VisualSpec 2.0 output must be
> compiled with `scripts/inspect_visual_semantics.py` or `make_visual_spec()` and
> every evidence datum must include both `source_value_json` and
> `representation_authority`. Typed examples are exercised throughout
> `tests/test_visual_spec.py` and the current eval corpus.

This is a **synthetic visual-system fixture**, not an alert and not a real
event. It demonstrates the complete hybrid visual path:

```text
source payload
→ VisualSpec 2.0
→ GenerationSpec + TruthContract
→ live pre-provider receipt + independent model-entity audit
→ two live image candidates
→ blind VLM + OCR + grounding critic + independent safety review
→ highest-scoring passing candidate D selected
→ deterministic CJK/number/disclosure overlay
→ 320 / 375 / 390 / 430 px previews
→ detached release attestation with an out-of-repository trust anchor
→ source-bound deterministic-image fallback → complete text fallback
```

## Why the layers are complementary

- The generated scene owns only the metaphor: many abstract fragments meet a
  hand-drawn mesh and a smaller provisional path continues.
- Native text owns the complete factual answer, source, timestamp, and caveat.
- The deterministic overlay owns only the source-bound title and `17 → 3 → 1`
  values, plus an atomic four-line disclosure. The disclosure separately
  rejects correctness, priority, completeness, reliability, value,
  deployment, success, actionability, and other plausible visual overreads.

The model-rendered candidates contain no human-verified text or numbers. Raw
Tesseract TSV is retained, and an artifact-only blind review checks visible
language independently. Every raw detection is reconciled and adjudicated as
verified text, verified number, or a human-reviewed false positive; an empty
verified array cannot erase a detection.

Before generation, an independent typed entity audit covers all 16
model-facing fields. Its inventory contains 20 exact surfaces: three positive
metaphor entities and 17 exclusions, across 30 occurrences and 13 positive
metaphor bindings. Positive fields reject negative instructions. Because this
provider exposes only one prompt field, the 17 exclusions are compiled into
the exact single wire prompt; the separate wire negative-prompt value is empty.
The manifest hashes that actual provider-facing pair, not a display-only
prompt.

The live preflight receipt binds the exact VisualSpec, GenerationSpec plan and
wire prompt, source payload, runtime policy, capability snapshot, and empty
reference set before either provider request. Its issue time precedes the
independent entity audit, and both precede every recorded request start.

## Decision record

| Artifact | Result | Reason |
| --- | --- | --- |
| `candidate-c.png` | passing, unselected | fixed critic scores: grounding `89`, editorial `86`, complementarity `87`, mobile `84` |
| `candidate-d.png` | selected | higher fixed scores: grounding `90`, editorial `88`, complementarity `89`, mobile `86` |
| `final-hybrid.png` | release-ready with trusted attestation | candidate D plus the authorized deterministic overlay and exact disclosure |
| `deterministic-fallback.png` | ready | reproducible and source-bound, with no AI dependency |

The raw candidates are passing components, not standalone releases: each
requires the exact deterministic disclosure. Selection is mechanical among
passing candidates: complementarity plus mobile score, then complementarity,
then mobile, then stable candidate order.

Both candidate PNGs contain embedded C2PA/JUMBF claims for the OpenAI media
service and `gpt-image` software agent. Marker strings and bundle-authored JSON
never contribute to `release_ready`. Trusted C2PA verification is a separate,
stricter gate and requires a locally trusted `c2patool`; without it, the
validator reports the credentials as unverified. The provider did not expose a
moderation decision or category scores, so the bundle records
`status=not_exposed` and relies on the artifact-bound independent safety review.

The checked-in detached attestation signs the exact release-bundle bytes and
every declared evidence digest. The trusted RSA public key and expected
attestor, audience, release ID, and nonce must be supplied out of band. The
public key is intentionally absent from this repository. Repository contents
alone can prove hash consistency, but cannot establish release trust.

## Reproduce validation

Re-compose the deterministic layer:

```bash
python3 scripts/compose_editorial.py \
  --image assets/examples/ai-native-signal-funnel/candidate-d.png \
  --generation-spec assets/examples/ai-native-signal-funnel/generation-spec.json \
  --overlay assets/examples/ai-native-signal-funnel/overlay-spec.json \
  --out assets/examples/ai-native-signal-funnel/final-hybrid.png
```

Validate a live release only with an independently delivered trust anchor and
expected context:

```bash
python3 scripts/validate_generated_visual.py \
  assets/examples/ai-native-signal-funnel/release-bundle.json \
  --require-live \
  --release-attestation assets/examples/ai-native-signal-funnel/audit/release-attestation.json \
  --trusted-public-key /absolute/out-of-repository/public.pem \
  --repository-root "$PWD" \
  --expected-attestor-id tg-watch-independent-release-review \
  --expected-attestation-audience tg-watch/visual-release \
  --expected-release-id ai-native-signal-funnel-release06 \
  --expected-attestation-nonce '<independently-delivered-32-byte-base64url-nonce>' \
  --expected-signing-key-spki-sha256 '<independently-delivered-lowercase-sha256>' \
  --mobile-preview-dir assets/examples/ai-native-signal-funnel/mobile
```

Expected result with the matching external key and context: `ok=true`,
`release_ready=true`, no errors. Omitting the detached attestation, external
key, or expected context must fail closed. Add `--require-verified-credentials`
only when a trusted local `c2patool` setup is available; otherwise the embedded
C2PA claim remains explicitly unverified.
