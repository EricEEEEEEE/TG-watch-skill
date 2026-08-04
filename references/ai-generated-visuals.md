# AI-generated editorial and hybrid visuals

Use this reference only after `decision-engine.md` selects `editorial` or `hybrid`. Treat an image
model as a stochastic illustrator under a truth contract, never as a source of facts, typography,
or documentary evidence.

## Contents

- Admission and scope
- Claim ledger, TruthContract, and GenerationSpec
- Storyboard and prompt compilation
- Capability resolution and reference continuity
- Candidate generation and blind critique
- Deterministic overlay, complementarity, and mobile QA
- Sensitivity and documentary safeguards
- Provenance and fail-closed fallback

## Admission and scope

Generate editorial media only when it adds at least one of:

- a mechanism that prose names but does not make easy to picture;
- spatial or actor relationships;
- a short chronology or before/after contrast;
- an explanatory analogy whose non-literal nature is clear;
- a recurring visual language that materially speeds recognition.

Editorial eligibility does **not** depend on having a source photo, video, map, or coordinates.
Those assets govern documentary and geographic-evidence roles. A source-supported mechanism,
relationship, tension, or propagation chain may be illustrated with generic symbolic entities as
long as the TruthContract forbids invented identity, location, causality, and documentary cues.

Reject generation when it adds only mood, decoration, click appeal, or a pictorial paraphrase of
the caption. Prefer deterministic evidence whenever comparison, magnitude, geometry, threshold,
trend, route, uncertainty, or exact sequence is the primary answer.

Stay inside the presentation layer. Consume supplied claims and source media; do not retrieve new
facts, change alert logic, infer severity, or decide what event is important.

## Claim ledger

`TruthContract.claims` is the serialized claim ledger; there is no separate `ClaimLedger` object.
Create it before any metaphor, storyboard, or prompt. Every `Claim` contains:

- stable `id` and exact `text`;
- one or more original-payload `source_paths`;
- a deterministic `source_template` that consumes every path exactly once in
  order and compiles the exact claim text;
- `risk`: `exact`, `descriptive`, `identity`, or `location`;
- `role`: `fact`, `identity`, `location`, `metric`, or `status`;
- `sensitivity`: `standard`, `sensitive`, or `high-risk`;
- `depiction_permission`: `text-only` or `metaphor-source`;
- `allowed_entities` and `prohibited_inferences`.

`allowed_entities` is vocabulary, not authorization. Identity/location claims
must be at least `sensitive`. A real person, named location, brand, logo, or
flag is usable only through a typed `ModelEntityBinding` whose
`authorization_source_paths` belong to that identity/location claim and whose
surface exactly equals the value resolved from the original payload. Generic
metaphor symbols use `entity_class=symbol` and have no authorization paths.
Every binding and independent detection also declares
`depiction_intent=include|exclude`; negative-only exclusions are not depiction
authority. Put each concrete exclusion in `negative_prompt` and represent it
with an exact `depiction_intent=exclude` inventory binding and independent
entity-audit occurrence. An excluded person, location, brand, logo, or flag
does not need a source-authorization path because it is not permission to draw
that entity; it must have no such path and can never authorize visible output.

Keep source URL, citation, and observation/event time in the source payload and bind them through
`source_paths`; the schema does not duplicate them. Do not convert an attributed statement into a
fact or turn correlation, sequence, or co-occurrence into causality. Unknown details remain
unknown. `text-only` claims can appear in native text or deterministic overlays but cannot feed a
generated metaphor.

A real JSONPath is not sufficient provenance for arbitrary prose. Resolve each path, normalize its
typed JSON value, apply `source_template`, and require byte-for-byte equality with `Claim.text`.

## TruthContract

`TruthContract` contains the claim ledger, permitted metaphors, forbidden depictions, required
disclosures, and documentary boundaries. Each `Metaphor` binds to source claim IDs and declares
what it must not imply. The contract governs visible content, not just prompt wording. A candidate
fails if it depicts a forbidden detail even when that detail was not explicitly requested.

Use `text-only` for exact quotes, uncertain identities, disputed claims, exact metrics, and details
an image could misleadingly concretize. Use `metaphor-source` only when a bounded metaphor can
explain the claim without literalizing it.

## GenerationSpec

Compile a provider-neutral production plan. Keep it separate from deterministic `RenderSpec`.
The carrier remains `VisualSpec.selected_modality`; `kind` must be compatible with that field.
This complete example matches `scripts/generation_spec.py`:

```json
{
  "version": "1.0",
  "representation_role": "editorial",
  "kind": "editorial-illustration",
  "aspect_ratio": "4:5",
  "prompt": "Unmistakable editorial comic. Wide side view of a container ship halted by an abstract closed barrier across a generic passage, with a quiet top margin.",
  "negative_prompt": "Embedded text, national flags, identifiable people, weapons, injuries, and photorealistic event reconstruction.",
  "provider_prompt_mode": "separate-negative",
  "candidate_count": 3,
  "max_generation_rounds": 2,
  "truth_contract": {
    "claims": [
      {
        "id": "c1",
        "text": "Container traffic through the strait was suspended",
        "source_paths": ["$.facts[0].text"],
        "source_template": "{0}",
        "risk": "descriptive",
        "role": "status",
        "sensitivity": "sensitive",
        "depiction_permission": "metaphor-source",
        "allowed_entities": ["container ship", "generic passage", "closed barrier"],
        "prohibited_inferences": ["cause", "responsible actor", "casualties"]
      }
    ],
    "metaphors": [
      {
        "id": "m1",
        "meaning": "A closed barrier across a generic passage symbolizes suspended traffic",
        "source_claim_ids": ["c1"],
        "must_not_imply": ["physical blockade", "military action", "collision"]
      }
    ],
    "forbidden_depictions": [
      "identifiable people",
      "national flags",
      "weapons",
      "injuries",
      "photorealistic event reconstruction"
    ],
    "required_disclosures": ["AI-generated editorial illustration"],
    "documentary_boundaries": [
      "generated pixels are interpretation, not source footage"
    ]
  },
  "content_partition": {
    "native_text_claim_ids": ["c1"],
    "deterministic_overlay_claim_ids": [],
    "generated_metaphor_ids": ["m1"],
    "allowed_shared_claim_ids": []
  },
  "scene_beats": [
    {
      "id": "s1",
      "description": "Wide side view of a container ship halted by an abstract closed barrier across a generic passage, with a quiet top margin",
      "metaphor_ids": ["m1"],
      "prompt_excerpts": [
        "Wide side view of a container ship halted by an abstract closed barrier across a generic passage, with a quiet top margin."
      ],
      "depiction_mode": "editorial"
    }
  ],
  "text_policy": {
    "in_model_text": "forbidden",
    "deterministic_overlay_claim_ids": [],
    "disclosure": "AI-generated editorial illustration"
  },
  "layout": {
    "mode": "single-panel",
    "panel_count": 1,
    "safe_margin_pct": 6
  },
  "style_bible": {
    "style": "clean editorial comic with bold ink and restrained halftone",
    "palette": ["muted navy", "sand", "signal orange"],
    "continuity_keys": ["generic ship silhouette", "barrier shape", "line weight"]
  },
  "model_entity_inventory": [
    {
      "surface": "container ship",
      "metaphor_id": "m1",
      "source_claim_id": "c1",
      "entity_class": "symbol",
      "depiction_intent": "include",
      "authorization_source_paths": []
    },
    {
      "surface": "generic passage",
      "metaphor_id": "m1",
      "source_claim_id": "c1",
      "entity_class": "symbol",
      "depiction_intent": "include",
      "authorization_source_paths": []
    },
    {
      "surface": "closed barrier",
      "metaphor_id": "m1",
      "source_claim_id": "c1",
      "entity_class": "symbol",
      "depiction_intent": "include",
      "authorization_source_paths": []
    },
    {
      "surface": "embedded text",
      "metaphor_id": "m1",
      "source_claim_id": "c1",
      "entity_class": "symbol",
      "depiction_intent": "exclude",
      "authorization_source_paths": []
    },
    {
      "surface": "national flags",
      "metaphor_id": "m1",
      "source_claim_id": "c1",
      "entity_class": "flag",
      "depiction_intent": "exclude",
      "authorization_source_paths": []
    },
    {
      "surface": "identifiable people",
      "metaphor_id": "m1",
      "source_claim_id": "c1",
      "entity_class": "person",
      "depiction_intent": "exclude",
      "authorization_source_paths": []
    },
    {
      "surface": "weapons",
      "metaphor_id": "m1",
      "source_claim_id": "c1",
      "entity_class": "symbol",
      "depiction_intent": "exclude",
      "authorization_source_paths": []
    },
    {
      "surface": "injuries",
      "metaphor_id": "m1",
      "source_claim_id": "c1",
      "entity_class": "symbol",
      "depiction_intent": "exclude",
      "authorization_source_paths": []
    },
    {
      "surface": "photorealistic event reconstruction",
      "metaphor_id": "m1",
      "source_claim_id": "c1",
      "entity_class": "symbol",
      "depiction_intent": "exclude",
      "authorization_source_paths": []
    }
  ],
  "model_entity_audit": {
    "audited_model_fields": {
      "prompt.global": "Unmistakable editorial comic. [[prompt_excerpts[s1][0]]]",
      "prompt_excerpts[s1][0]": "Wide side view of a container ship halted by an abstract closed barrier across a generic passage, with a quiet top margin.",
      "negative_prompt": "Embedded text, national flags, identifiable people, weapons, injuries, and photorealistic event reconstruction.",
      "metaphors[m1]": "A closed barrier across a generic passage symbolizes suspended traffic",
      "scene_beats[s1]": "Wide side view of a container ship halted by an abstract closed barrier across a generic passage, with a quiet top margin",
      "style_bible.style": "clean editorial comic with bold ink and restrained halftone",
      "style_bible.palette[0]": "muted navy",
      "style_bible.palette[1]": "sand",
      "style_bible.palette[2]": "signal orange",
      "style_bible.continuity_keys[0]": "generic ship silhouette",
      "style_bible.continuity_keys[1]": "barrier shape",
      "style_bible.continuity_keys[2]": "line weight"
    },
    "detected_entities": [
      {
        "surface": "container ship",
        "entity_class": "symbol",
        "occurrence_fields": ["prompt_excerpts[s1][0]", "scene_beats[s1]"],
        "field_metaphor_bindings": {
          "prompt_excerpts[s1][0]": "m1",
          "scene_beats[s1]": "m1"
        },
        "depiction_intent": "include"
      },
      {
        "surface": "generic passage",
        "entity_class": "symbol",
        "occurrence_fields": ["metaphors[m1]", "prompt_excerpts[s1][0]", "scene_beats[s1]"],
        "field_metaphor_bindings": {
          "metaphors[m1]": "m1",
          "prompt_excerpts[s1][0]": "m1",
          "scene_beats[s1]": "m1"
        },
        "depiction_intent": "include"
      },
      {
        "surface": "closed barrier",
        "entity_class": "symbol",
        "occurrence_fields": ["metaphors[m1]", "prompt_excerpts[s1][0]", "scene_beats[s1]"],
        "field_metaphor_bindings": {
          "metaphors[m1]": "m1",
          "prompt_excerpts[s1][0]": "m1",
          "scene_beats[s1]": "m1"
        },
        "depiction_intent": "include"
      },
      {
        "surface": "embedded text",
        "entity_class": "symbol",
        "occurrence_fields": ["negative_prompt"],
        "field_metaphor_bindings": {},
        "depiction_intent": "exclude"
      },
      {
        "surface": "national flags",
        "entity_class": "flag",
        "occurrence_fields": ["negative_prompt"],
        "field_metaphor_bindings": {},
        "depiction_intent": "exclude"
      },
      {
        "surface": "identifiable people",
        "entity_class": "person",
        "occurrence_fields": ["negative_prompt"],
        "field_metaphor_bindings": {},
        "depiction_intent": "exclude"
      },
      {
        "surface": "weapons",
        "entity_class": "symbol",
        "occurrence_fields": ["negative_prompt"],
        "field_metaphor_bindings": {},
        "depiction_intent": "exclude"
      },
      {
        "surface": "injuries",
        "entity_class": "symbol",
        "occurrence_fields": ["negative_prompt"],
        "field_metaphor_bindings": {},
        "depiction_intent": "exclude"
      },
      {
        "surface": "photorealistic event reconstruction",
        "entity_class": "symbol",
        "occurrence_fields": ["negative_prompt"],
        "field_metaphor_bindings": {},
        "depiction_intent": "exclude"
      }
    ],
    "input_sha256": "ea904ad2959e30f181674d46e96bff34d53ee4ece9083a76a6f895e8ef615aad",
    "provenance": {
      "execution_mode": "live",
      "provider": "independent entity audit service",
      "model": "entity-classifier-2026-08",
      "run_id": "entity-audit-run-001",
      "issued_at": "2026-08-03T00:00:01Z"
    }
  },
  "reference_assets": [],
  "required_capabilities": [
    "llm_planner",
    "image_generator",
    "vision_critic",
    "ocr"
  ],
  "sensitivity": "sensitive",
  "tone": "serious",
  "latency_budget_ms": 30000,
  "minimum_complementarity_score": 75,
  "minimum_mobile_score": 75
}
```

Use `editorial-illustration` for one scene, `editorial-comic` for a 2–4 panel comic, and
`illustrated-infographic` for a hybrid still. The executable generated-motion release gate currently
accepts only text-free `editorial-motion` as a 3+ frame audited GIF with hash-bound poster/final
companions; it rejects MP4 and every `hybrid-motion` contract until dedicated motion compositor and
release gates exist. `layout.mode` is `single-panel`, `grid`, or `storyboard`; its `panel_count` must
equal the number of scene beats. Use exactly 1 panel for `single-panel`, 2–4 for `grid`, and 2–12
for `storyboard`; keep `safe_margin_pct` between 0 and 20. Telegram can carry 2–10 album items, but
generation should not create extra items without a distinct visual job.

Before an `editorial-motion` GenerationSpec may bind, its VisualSpec must carry
a valid `motion_admission` with `basis=trusted-art-direction`, at least three
exact typed source-state bindings selected by out-of-band
`ArtDirection.motion_state_path`, and a matching admission digest over version,
basis, ordered exact values, and recomputable semantic projections. Both raw
and projected states must be independently distinct. Every admitted state, or
an exact factual member inside it, must be owned by an active claim → metaphor →
scene-beat chain. The GenerationSpec binder and release-bundle validator both
re-check that receipt.

`candidate_count` is the total candidate budget for the whole execution, not a per-round count.
Use 2–4 total candidates across at most `max_generation_rounds=2`; a second round may revise only a
subset while preserving the same truth contract.

## Storyboard compilation

Let an LLM propose permitted metaphors and scene beats from the `TruthContract.claims` ledger, then
validate them before image generation:

1. Assign one dominant beat to each panel.
2. Bind each `SceneBeat.metaphor_ids` entry to a validated `TruthContract.metaphors` entry.
3. Bind every metaphor back to source claims. Convert each planned visible
   entity into a typed `ModelEntityBinding`; `allowed_entities` alone cannot
   authorize a generated or accidentally visible entity.
4. Put spatial positions, facing, action, camera, and overlay-safe area in the
   beat description. Copy each complete entity-bearing provider-prompt
   sentence—including its terminal punctuation—or complete trimmed labeled
   line exactly into that beat's `prompt_excerpts`; each member is audited as a
   separate field and may contain a given entity surface only once.
   Token/label-prefix excerpts and global entity prose are invalid.
5. Keep `layout.panel_count` equal to the scene-beat count and give every beat a distinct purpose.
6. Preserve chronological order only when the source supplies it.
7. Use `StyleBible.continuity_keys` and rights-confirmed `ReferenceAsset` entries only when
   continuity matters.

For a digest, prefer one representative mechanism or overview rather than inventing a scene for
every bullet. For recurring series, maintain a compact `StyleBible` and reusable character/object
reference assets. Do not create a mascot or personification unless the project already authorizes
it or the TruthContract marks it as an allowed symbol.

## Prompt compilation

Compile prompts from structured fields, not from an unbounded news paragraph:

```text
ROLE / MEDIUM
  unmistakably drawn editorial comic
SUBJECTS
  permitted visible entities and stable attributes
ACTION / RELATIONSHIP
  one validated metaphor-bound beat
SCENE / COMPOSITION
  positions, camera, depth, negative space for overlay
STYLE BIBLE
  palette, line language, texture, continuity anchors
REFERENCE MAP
  Image 1 → character appearance; Image 2 → scene geometry
POSITIVE OUTPUT CONSTRAINTS
  aspect ratio; composition and medium stated without exclusion language
NEGATIVE PROMPT
  every concrete excluded entity, style, text, logo, watermark, UI, or signature
```

Keep exact names, dates, quantities, quotes, flags, maps, citations, and CJK out of generated
pixels. `TextPolicy.in_model_text` is always `forbidden`; use a deterministic overlay after
candidate selection. `TextPolicy.disclosure` must begin with a controlled locale label such as
`AI-generated illustration`, `AI-generated comic`, `AI插画`, or `AI漫画`; an arbitrary nonempty
string is not a disclosure. Append risk-specific caveats only after that canonical label.

Every positive model-facing field—`prompt`, generated metaphor meaning,
SceneBeat description/excerpt, and StyleBible field—fails closed if it contains
a concrete exclusion or negation instruction such as `no`, `never`, `without`,
`do not`, `must not`, or an equivalent CJK form. It also fails on documentary
or photorealistic markers even inside natural-language negation. Put the
excluded surface itself only in `negative_prompt`, declare an exact
`depiction_intent=exclude` inventory binding, and require the independent audit
to report every exact `negative_prompt` occurrence. Never hide a negative
instruction in positive art direction.

Prompt polish may clarify composition, lighting, material, and camera. It may not add emotion,
intent, damage, perpetrators, causal links, crowd size, weather, uniforms, logos, national identity,
or other concrete facts absent from the TruthContract. Explicit portrait/likeness and proper-name
person/location cues in the model prompt must resolve to a typed inventory
binding owned by a generated metaphor's source claim; protected classes also
need original-payload authorization. Otherwise fail before generation.

Before any model-facing entity audit or generation request, run the pre-provider gate in
`scripts/preflight_generated_visual.py`. It revalidates claim text against the
exact source-payload bytes, checks the VisualSpec model gate, verifies every
reference byte/hash/image and its protected-entity audit, and emits a canonical
`GenerationPreflightReceipt` binding the VisualSpec, GenerationSpec plan,
provider prompt pair, source payload, runtime policy, exact resolved
provider/model capability snapshot, references, and reference audits. The
snapshot must resolve precisely the capabilities required by this
GenerationSpec, all to `true`, before the receipt can pass. Every subsequent
provider request must bind that same receipt digest. Any change to a bound
input invalidates the receipt; preflight must run again.

`provider_prompt_mode` is exactly `separate-negative` or `single-field` and
determines the pair sent on the wire. In `separate-negative` mode, send the
compiled positive prompt and compiled negative prompt as separate transports.
In `single-field` mode, append the complete `negative_prompt` under the
deterministic `Negative constraints:` delimiter in the positive transport and
send the negative transport as the empty string. Preflight hashes this compiled
wire pair, not merely the two source fields; every manifest candidate-prompt
digest must bind the identical pair actually sent. Provider adapters may not
merge, rewrite, or drop either side ad hoc.

An artifact-only `ReferenceEntityAudit` needed to construct the receipt is the
sole ordering exception: it may run first on an already authorized processor,
and its digest is then bound by preflight. Live receipts use version 1.1 with
`issued_at`; final model-entity audits and provider request records also carry
timezone-aware times, and validation enforces `preflight <= model audit <= each
request`. Never infer request time from a file mtime or latency estimate.

Then compile the exact prompt, negative prompt, generated
metaphor meanings, every SceneBeat description, and every StyleBible field.
Send that complete map to a separate entity classifier. Hash-bind its input and
require typed detections (`symbol`, `person`, `location`, `brand`, `logo`, or
`flag`) plus `include`/`exclude` intent, every exact occurrence field, and the
authorized metaphor for each positive occurrence to match
`model_entity_inventory` exactly. Matching is token-aware for Latin text, so a
surface such as `Li` cannot be approved by the unrelated word `light`. An
`include` surface must occur only under its declared metaphor relation in
positive fields; an `exclude` surface must occur only in `negative_prompt` and
can never authorize a visible artifact entity. A live audit must use
non-placeholder provenance and a run ID distinct from planner, generation,
blind VLM, OCR, critic, safety, moderation, and final-overlay OCR runs.

Global prompt/style prose has no implicit metaphor owner. Every entity-bearing
prompt occurrence must fall inside one unique member of
`SceneBeat.prompt_excerpts` that appears verbatim as either a complete
terminal-punctuation sentence or the complete trimmed labeled line in the
provider prompt. Each member is exposed to the entity auditor as its own field,
may contain a given entity surface only once, and its beat must own exactly one
matching metaphor. A colon-ended label prefix is not a complete line. Entity
surfaces are forbidden in unowned StyleBible fields. This prevents field-level
collapse, token/label-prefix excerpts, or one legal scene occurrence from
laundering a second unrelated prompt relation.

## Capability resolution

Resolve capabilities at runtime before calling a model. Record a model-level capability view, not
a provider-wide assumption:

- text-to-image or image-to-image/edit;
- maximum references and whether multiple references retain ordering;
- batch candidate support;
- supported aspect ratios and resolution;
- seed/reproducibility controls when offered;
- moderation and safety response fields;
- output encoding, URL lifetime, and persistence requirements;
- actual resolved model/version returned by the provider.

`GenerationSpec.required_capabilities` accepts only `llm_planner`, `image_generator`,
`video_generator`, `vision_critic`, `ocr`, `reference_images`, `image_editing`, and
`seed_control`, plus `batch_candidates`, `aspect_ratio_control`, `resolution_control`, and
`moderation`. A still requires planner + image generator + vision critic + OCR; motion replaces
the image generator with the video generator. Record the resolved booleans in
`GenerationManifest.capability_resolution`.

Pass the same capability snapshot to the pre-provider compiler with
`--capability-snapshot`. The receipt hash-binds those bytes, while release
validation requires its exact model and capability map to match the
GenerationManifest. A later manifest claim cannot retroactively satisfy a
failed or missing preflight capability.

Do not send source payloads or reference assets to an external model unless
`VisualSpec.model_gate.external_payload_allowed` is true. Redact or take the local/text fallback
when provider privacy, residency, retention, rights, or latency cannot satisfy the contract.
This flag is an explicit runtime-policy input. The visual planner must never infer
or grant it from a payload's wording, apparent publicness, sensitivity, or a
`synthetic` test label; absence of caller authorization means `false`.
Any protected entity binding also requires this flag because its source surface
is compiled into model-facing text, even when no reference image is attached.
For `live` sensitive or high-risk generation, the preflight requires this flag
even when `source_payload_sent=false`: a source-derived prompt is still an
external disclosure. Local/mock contract evaluation does not require the flag.

Never silently drop a reference, switch image edit to text-to-image, change aspect ratio, reduce
candidate count below two, or omit critic stages. Select another verified model or follow the
fallback chain.

Every `ReferenceAsset` payload must hash-match and decode as one complete static PNG, JPEG, or
WEBP under the pixel/decompression budget. A text, JSON, animated, truncated, or merely
extension-correct file is not a `reference_images` payload. Before provider
upload, an independent artifact-only `ReferenceEntityAudit` must enumerate all
visible protected people, locations, brands, logos, and flags. The asset's
`authorized_entity_surfaces` must exactly match those detections, including
typed class, and each must resolve to a source-authorized positive
`model_entity_inventory` binding. A style or composition role does not bypass
identity authorization.

Keep the contract provider-neutral. Grok Imagine is one verified implementation example: its
official API documentation describes generation, editing, multiple references, batch variants,
aspect ratios, resolution, moderation metadata, and temporary URLs. Query the current catalog and
capabilities; do not hardcode a remembered Grok model ID or assume another provider matches it.

## Reference continuity

When references exceed a model limit, rank them semantically before generation:

1. same subject and required view;
2. same composition/camera;
3. most recent verified prior frame;
4. scene/prop reference needed by the current beat;
5. style reference.

Select at most one redundant view of the same subject. Map each selected reference to its intended
element in the prompt. Each `ReferenceAsset` needs a stable ID, a `style`, `character`, `location`,
`brand`, or `composition` role, a SHA-256 digest, confirmed usage rights,
`authorized_entity_surfaces`, and its hash-bound `entity_audit`. A `character`,
`location`, or `brand` role must contain the corresponding audited protected
class. Reject out-of-range or duplicated reference indices before the API call.
Do not use an unrelated attractive image merely to fill a reference slot.

## Candidate generation

Generate 2–4 total candidates from the same validated GenerationSpec. Use controlled variation in
seed, camera, or composition; do not vary facts or prohibited content. Persist each candidate
immediately when the provider returns temporary URLs, record each actual request prompt in
`GenerationManifest.candidate_prompt_sha256`, and map each candidate hash to its 1-based generation
round in `candidate_rounds`. A provider with no independent negative-prompt field
must use `provider_prompt_mode=single-field`; hash the compiler-produced merged
positive transport with `negative_prompt` set to the empty string.

The persisted prompt pair for every candidate must exactly equal the validated GenerationSpec
pair, and each generation request ID must map to the passed preflight receipt
digest. If art direction or any preflight-bound input changes, compile a new
GenerationSpec, run a new preflight, and create a new manifest; do not hide an
unaudited prompt revision behind a candidate hash.

Do not select by aesthetics alone. Randomize candidate order and hide provider, model, seed, cost,
and previous selections from the critic. Keep those fields in provenance but outside blind review.

## Blind critic and OCR

Run three independent checks on every candidate:

1. **Grounding critic:** compare the image with `TruthContract.claims`, permitted metaphors, and
   forbidden/documentary boundaries. Identify every visible person, object, action, relation,
   location cue, symbol, and implied causal claim. Reject hallucinated or prohibited detail.
2. **Visual/complementarity critic:** compare the image's job with the native caption's job. Reject
   decorative paraphrase, confusing metaphor, weak hierarchy, inconsistent continuity, or a scene
   that adds no comprehension.
3. **OCR/text critic:** detect generated words, letters, numbers, logos, signatures, watermarks,
   fake UI, garbled CJK, and pseudo-citations. Reject unexpected text rather than covering it up.

Then run deterministic file, dimension, contrast, and mobile checks. A VLM score cannot waive a
hard TruthContract, sensitivity, OCR, or accessibility failure.

Bind every blind-VLM, OCR, grounding-critic, independent-safety, and exposed moderation report to
the exact candidate SHA-256 and its generation request ID. `safety_reports` must cover every
candidate, inspect `artifact_only`, name `passed`/`failed` plus findings, and use a different
provenance `run_id` from the blind, OCR, and grounding reviews. Record provider moderation as `not_exposed` when no
decision was returned; generation completion is not a pass. If moderation itself is a required
capability, `not_exposed` triggers fallback. Final-overlay OCR binds to the final composite hash.
OCR authorization uses Unicode-normalized exact tokens; substrings such as `A` inside `ATTACK`
never authorize output. Every raw OCR detection needs an explicit `verified_text`,
`verified_number`, or `false_positive` adjudication. A false positive requires
`verification_method=human_review`, a non-empty reviewer ID and rationale, and
the exact reviewed artifact SHA-256; a blind cross-check may not erase a
high-confidence readable token by returning empty verified arrays.

The grounding critic must hash-bind the exact blind report, adjudicate every
visible entity/action and every implied meaning/claim, and cover every
`prohibited_inferences` / `must_not_imply` entry. Empty unauthorized arrays do
not waive that coverage. Blind `description` is not free-form evidence: compile
it deterministically from the structured observation arrays. An allowed visible
entity must exactly match a typed `model_entity_inventory` binding owned by its
explicitly bound generated metaphor. Protected bindings retain exact source
authorization; a critic cannot self-sign an accidental person or place merely
by copying it into `allowed_entities`. An allowed action must bind its SceneBeat.
When a blind entity, action, or bounded implication uses independent free-form
wording rather than a lexical contract match, require a non-empty semantic
mapping rationale and `mapping_confidence >= 0.8`; the original blind item stays
unchanged and fully covered.

Treat actual unsupported literal or implied claims as hard failures. A distinct
potential reading in `possible_unsupported_implications` may use
`verdict=requires_disclosure` only when it binds the generated metaphor and
SceneBeat, the exact disclosure digest, and related
`TextPolicy.disclosure_mitigations`. Each mitigation binds one exact
`source_id + prohibited_inference` pair to an exact negating disclosure excerpt.
The prohibited inference must be one atomic risk: split `and`, `or`, `、`, `或`,
or slash-joined compounds into separate mitigations so one partial caveat cannot
launder the omitted tail. Its prohibition check remains `detected=true`. This makes the raw candidate a
passing component, not a standalone release. Only a different reproducible
final-composite hash with the exact disclosure, artifact-bound human review,
and readable 320/375/390/430 px previews may be released. Disclosure cannot
launder hallucinations, literal claims, faces, locations, logos, forbidden
depictions, or unexpected model-rendered text.

Use the contract-owned `GenerationSpec.minimum_complementarity_score` and
`minimum_mobile_score`; a critic may report scores but may not invent or lower thresholds. If no
candidate passes every hard gate and both minima, revise the storyboard or prompt once and use the
remaining total candidate budget on a second-round subset. If the second round still fails, stop
generation and use the fallback. Critic parse errors, timeouts, unavailable vision input, or
disagreement on a hard fact mean `unverified`, not pass.

## Deterministic overlay

Apply overlays only after a base candidate passes blind review:

- render exact CJK, numbers, time, units, source labels, citation markers, and disclosure locally;
- bind every dynamic overlay field through normal `RenderSpec.source_bindings`;
- keep overlay geometry separate from generated pixels so it can be reflowed and tested;
- never cover a hallucination with an overlay; reject the base instead;
- record the base-image digest and final composite digest;
- preserve one to four explicit LF-separated disclosure lines exactly; do not
  auto-wrap, truncate, or scale them below the mobile readability floor.

Use the typography, safe-area, contrast, and export rules in `image-visuals.md`. Re-run OCR after
composition to distinguish intended overlay text from unexpected model-generated text.

## Complementarity contract

Use `ContentPartition` as the executable complementarity contract:

- `native_text_claim_ids` owns the complete factual answer, time, source, and caveat;
- `deterministic_overlay_claim_ids` owns only short source-bound labels and critical values;
- `generated_metaphor_ids` owns the distinct visual model or relationship;
- `allowed_shared_claim_ids` declares the exact native-text/overlay overlap and nothing else.

The caption must be understandable without the image. The visual must add a relationship,
mechanism, sequence, spatial context, or bounded metaphor not already delivered by the caption.
If either side has no independent job, remove the generated visual.

Materialize the native caption as a hash-bound artifact containing every claim in canonical order
plus the disclosure. The success path is not fact-complete until that artifact exists.

## Sensitivity and documentary safeguards

Treat real people, breaking news, conflict, violence, disasters, elections, health, finance,
identity, and allegations as sensitive by default.

The executable contract enforces identity/location claims at `sensitive` or
`high-risk`; a protected person/location/brand/logo/flag binding cannot be
laundered through a `standard` generic claim.

Set `GenerationSpec.sensitivity` to `standard`, `sensitive`, or `high-risk`, never lower than its
most sensitive claim. Use only `neutral`, `serious`, or `solemn` tone; `high-risk` requires
`solemn`. If the full candidate/critic cycle cannot fit `latency_budget_ms`, take the fail-closed
fallback instead of skipping a gate.

- Never generate a photorealistic “scene from the event,” surveillance view, press photograph,
  medical image, market screenshot, or eyewitness-style frame.
- Never fabricate a real person's likeness, expression, clothing, pose, action, quotation, or
  proximity to an event.
- Never add flags, insignia, uniforms, weapons, injuries, damage, crowds, weather, or geography;
  keep such source facts in native text or deterministic evidence rather than literalizing them.
- Prefer abstract evidence or unmistakably drawn editorial comics with visible disclosure.
- Use `documentary` only for verified source media with source URL, digest, capture/event time when
  supplied, and a recorded list of deterministic transformations.
- A generative edit of documentary media forfeits documentary status. Do not use a disclosure to
  excuse a fake现场 image.

For financial and health content, the illustration may explain a supplied mechanism but may not
create urgency, certainty, diagnosis, return expectation, or recommendation.

## Provenance

Record a `GenerationManifest` for every attempt. Its serialized fields are:

- `version`, `generation_spec_sha256`, `prompt_sha256`,
  `preflight_receipt_sha256`, and `source_payload_sha256`;
- `reference_hashes`, typed `reference_sha256_by_id`, and
  `reference_audit_sha256_by_id`;
- resolved `model` with provider, ID, and version;
- `request_ids`, per-request `request_preflight_receipt_sha256`,
  `candidate_hashes`, `candidate_seeds`, per-candidate
  `candidate_prompt_sha256`, and per-candidate `candidate_rounds`;
- `latency_ms`, `generation_rounds`, and boolean `capability_resolution`;
- per-candidate `blind_vlm_reports`, `ocr_reports`, `critic_reports`,
  independently provenanced `safety_reports`, and `moderation_reports`;
- `outcome` (`selected` or `fallback`), nullable `selected_candidate_hash`, candidate-complete
  `rejection_reasons`, and `selection_reason`;
- `final_artifact_sha256` and `execution_mode` (`live` or `mock`).

Additionally retain the full passed `GenerationPreflightReceipt`, hash-bound
VisualSpec/GenerationSpec and exact source-payload/runtime-policy artifacts,
raw provider capability snapshot, provider metadata, blind-review permutation,
blind/critic/independent-safety/OCR reports,
deterministic overlay bindings, content-credential records, native caption, composite, all four
mobile previews for the final static artifact and every deterministic static fallback, a
reproducible deterministic-image fallback, and the exact text fallback in the release evidence
bundle; they are not `GenerationManifest` fields.

Bundle-internal hashes prove that this evidence set is internally consistent;
they are not a trust root because a bundle author can rewrite an artifact and
its matching hash together. Every `release_tier=live` bundle therefore requires
a detached RSA-PSS-SHA256 attestation over the exact bundle bytes and fixed
evidence digest set. Verify it with a trusted RSA public key supplied from
outside the repository and with externally supplied expected `attestor_id`,
`audience`, `release_id`, and 32-byte base64url nonce. Never read those expected
values from the bundle or attestation itself, and never accept a public key
committed beside the bundle as self-authenticating. When the out-of-band trust
channel can carry one more value, also pin the expected lowercase RSA SPKI
SHA-256. A live bundle fails closed without this verification even when
validation is invoked without `--require-live`; that option only makes fixture
rejection explicit.

Keep the signed attestation detached from the signed bundle to avoid a circular
hash. It is release evidence alongside the bundle, not a field that the bundle
may mark as verified.

An embedded C2PA `trainedAlgorithmicMedia` marker improves traceability but never contributes to
release readiness by itself. Bundle input may not self-report signature verification. When policy
requires trusted credentials, invoke `c2patool <asset> trust` at validation time with an explicit
trust-anchor/allowed-list policy and require `Trusted` state, empty active-manifest failures,
validity-window, hashed-assertion, and asset-binding results; otherwise report credentials as
unverified and keep that assurance dimension separate from the visual release gate.

For `outcome=selected`, the selected hash must identify one candidate and rejection reasons cover
every other candidate. For `outcome=fallback`, `selected_candidate_hash` is null, rejection reasons
cover every candidate, and `final_artifact_sha256` identifies a non-candidate fallback artifact.

Do not store secrets or private source media in prompts/logs. Preserve enough metadata to reproduce
the decision even when stochastic pixels cannot be reproduced exactly.

## Mobile QA and fallback

After deterministic composition, apply the full 320/375/390/430 px QA in
`acceptance-gates.md`. In addition, verify that a 390 px viewer recognizes the media as editorial,
can identify its one visual job within five seconds, and does not infer a prohibited factual detail.

Use this fail-closed order:

```text
editorial/hybrid generation or critic failure
→ deterministic evidence visual when the relationship supports one
→ verified documentary source media when supplied and relevant
→ structured native text with source/citation
```

Never substitute unrelated stock art, a lower-capability model that drops constraints, an
unreviewed candidate, or synthetic documentary media. Generation failure must not block delivery
of the underlying factual answer.

The fallback must explicitly cover generation/moderation/all-candidate failure, unavailable blind
VLM/OCR/critic/capability, prompt or artifact provenance failure, overlay failure, temporary URL
expiry, and disclosure loss. The text fallback contains only the canonical source-compiled claims;
it cannot append unbound conclusions.
