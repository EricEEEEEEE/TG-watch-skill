# Motion and video visual system

Use motion only when time or transition is data. The goal is explanatory compression, not
attention capture.

## Contents

- Admission test and motion grammars
- VisualSpec/RenderSpec contract
- RepresentationRole and generated-motion contract
- Story, frame, typography, and technical rules
- Companion artifacts, integrity, and rejection conditions

## Motion admission test

Render motion only when all answers are yes:

1. Does order, movement, accumulation, or transition change the interpretation?
2. Are there at least three meaningful states?
3. Would a static overview or small multiples hide a material pattern?
4. Can the sequence be understood without audio?
5. Can a useful poster and final frame be generated?

Score motion using `decision-engine.md`. Require a score at least 15 points above the best
static option.

Apply the two-stage decision first. Deterministic motion normally uses `evidence`; generated motion
must use `editorial`. Generated `hybrid` motion is unsupported. Verified source video with a valid
hash-bound `source_media_receipt` may use `documentary`. An AI-generated or
generative-edited clip is never documentary, regardless of realism or disclosure.

## Spec contract

For deterministic evidence motion, let `VisualSpec` justify the video carrier and select the
canonical `sequence-replay` grammar. Explicitly compile it into `RenderSpec.kind = sequence` with source-bound frames,
timestamps, labels, values, coordinates, and final answer. Bind each frame member or series
path; do not bind only a generic sequence label.

`VisualSpec.motion_admission` is mandatory for evidence/editorial video. It
binds at least three distinct non-empty states to exact source JSONPaths and
typed canonical JSON values. Its digest binds version, basis, ordered exact
values, and deterministic visual-control-free semantic projections. Both exact
source values and projections must contain at least three distinct states; the
projection is recomputed during deserialization and cannot be caller-authored.
Distinctness uses typed JSON semantics, not formatting (`0`, `0.0`, and
`-0.0` are one state; booleans remain distinct from numbers).
Editorial video accepts only the `trusted-art-direction` basis and an
out-of-band canonical `ArtDirection.motion_state_path` selecting the exact
source collection. The admission records that collection as
`state_collection_path`; every state path must be its direct indexed child and
the indices must be strictly increasing in source order. String and object-key
comparison uses Unicode NFKC, removes default-ignorable, control, unassigned,
surrogate, private-use, and blank-Braille code points, and collapses surrounding
or repeated whitespace. Punctuation/spacing/camel-case key aliases normalize to
one semantic key. Empty/null/blank-only descendants
are removed recursively before projection comparison. Missing, repeated, blank,
null, mismatched, unrelated,
projection-forged, or digest-tampered states downgrade to static media or fail
closed. Original list indices never shift when control-only/empty entries are
ignored.

Consumption is structural and source-bound. A deterministic `RenderSpec` may
consume the parent collection, one exact state, or factual members inside every
state; unrelated siblings do not count. A generated-motion `GenerationSpec`
must connect every admitted state or one of its members through an active
TruthContract claim → metaphor → scene beat. Root `$` is too broad to prove
either relationship.

The motion renderer may interpolate presentation geometry only when the declared grammar and
data model permit it. It must not invent intermediate measurements or infer frame values.

For generated motion, use the `TruthContract.claims` ledger, permitted `metaphors`, and
`GenerationSpec` from `ai-generated-visuals.md`. Do not pretend generated intermediate frames have
deterministic source bindings. The current executable gate accepts text-free `editorial-motion`
only: keep every exact title, number, timestamp, source, and final answer in native Telegram text
and a source-bound static fallback. If exact facts must appear on-frame, choose deterministic
motion or a static hybrid image; generated `hybrid-motion` is not yet supported.

VisualSpec 1.0 video is invalid. Upgrade to 2.0 and produce a MotionAdmission;
only legacy deterministic text/image contracts remain readable.

## Supported motion patterns

| VisualIntent | Sequence-replay pattern |
| --- | --- |
| `distance_route` | draw path over time; preserve start, direction, and end |
| `threshold_distance` | hold context, animate value to boundary, mark crossing, hold result |
| `timeline` | reveal events in actual order with stable time scale |
| `composition` | grow total/parts while preserving the final comparative frame |
| `geo_location` + supplied sequence | update supplied regions on a fixed map extent |
| `before_after` | locked camera and scale, then direct comparison |
| `ranking` | animate position only when rank transitions are the evidence |

Do not animate static KPI tiles, decorative backgrounds, logos, or severity rails.

## Generated editorial motion

Admit generated motion only when movement itself explains a sourced mechanism, order, propagation,
or transition better than a static comic. A camera push, parallax, lip movement, ambient motion, or
cinematic flourish alone is insufficient.

Compile:

```text
TruthContract (claim ledger + permitted metaphors)
→ 2–4 beat storyboard
→ first/final keyframes and continuity references
→ provider capability resolution
→ 2–4 candidate clips or candidate keyframe sequences
→ blind grounding/continuity/OCR critic
→ independent artifact-only safety review
→ hash-bound poster and final-frame companions
→ animated mobile QA at 320/375/390/430 px
→ native caption and source-bound static fallback
```

Give every beat one validated `metaphor_ids` binding and a `depiction_mode` of `symbolic` or
`editorial`. Describe the first state, final state, on-screen motion, camera motion, and invariant
elements in its description and compiled prompt. The final state must be logically reachable from
the first without inventing an event between them.

Use image-to-video or reference-to-video only when the runtime capability is verified. Never
silently drop a first frame, reference, duration, or aspect-ratio constraint. If a model cannot
preserve required identity, geometry, or final state, choose deterministic motion or static media.

Blind review must reject:

- identity, clothing, flag, location, object, or spatial drift that changes a factual implication;
- invented damage, violence, urgency, crowd behavior, facial emotion, dialogue, or causality;
- fake captions, logos, watermarks, pseudo-UI, numbers, or garbled text;
- a clip whose apparent realism could be mistaken for footage of a real event;
- a transition whose timing or camera movement exaggerates the supplied evidence.

If no candidate passes hard gates, do not force a winner. Follow the fail-closed static/text chain.

## Story structure

Target 6–12 seconds:

1. **Context, 0–1.5 s:** title, subject, scale, starting state.
2. **Change, 1.5–8 s:** one continuous data-driven transition.
3. **Takeaway, final 1.5–2 s:** final state, supplied conclusion, time/source.

Show meaningful content within 0.5 seconds. Avoid logo intros. Freeze long enough at the end
for a screenshot to remain useful.

For generated editorial motion, make the first and final generated states visibly distinct. Put the
`AI illustration` / `AI-generated` disclosure in native text and the source-bound static fallback.
The current generated-motion gate does not burn text into model output; if detached on-frame
disclosure is mandatory, use deterministic motion instead.

## Frame and transition rules

- Keep axes, map extents, and object positions stable unless camera movement conveys scale.
- Use linear time for temporal evidence unless a time jump is labeled.
- Keep data values attached to their objects.
- Use restrained easing for presentation, never to distort timing or magnitude.
- Use cuts for categorical changes and interpolation for continuous changes.
- Mark skipped periods and missing frames.
- Keep one dominant moving relationship per scene.
- Do not flash faster than three times per second.

## Typography

- Apply the same mobile type minimums as `image-visuals.md`.
- Keep text on screen long enough to read silently.
- Use concise labels; move method and long evidence to the caption or final frame.
- For deterministic/documentary motion, burn in only essential captions and provide the primary
  answer as Telegram text as well.
- Never ask a video model to render CJK, numbers, quotes, sources, subtitles, or UI. The current
  generated editorial gate keeps them out of the clip; use native text/static fallback, or choose
  deterministic motion when on-frame facts are required.

## Technical baseline

For deterministic animation or verified documentary/source video, prefer a broadly compatible MP4:

```text
codec: H.264
pixel format: yuv420p
frame rate: 24 or 30 fps
dimensions: even-numbered pixels
fast start: enabled
audio: optional; never required for comprehension
```

Use `1200×675` landscape or `1080×1080` square unless the source geometry requires another
format. Keep critical content in a 6% safe area.

For the current executable **generated-media** release gate, use only an audited editorial GIF:

- at least three frames and no more than 12 seconds;
- text-free generated pixels, with first and final frames visually distinct;
- exact frame count and cumulative duration preserved in 320/375/390/430 px animated previews;
  every source and preview frame duration must be positive—never rewrite a zero-delay frame;
- hash-bound poster and final-frame PNGs, each with its own four-width mobile previews;
- native caption, source-bound static fallback, OCR, grounding/continuity review, and independent
  safety review.

Generated MP4 and every `hybrid-motion` contract fail closed until dedicated compositing and release
gates exist. MP4 remains the preferred integration target for deterministic charts/maps and
verified documentary/source video because its compression and legibility are generally better.

Resolve supported duration, aspect ratio, resolution, reference mode, output persistence, and
actual model at runtime. Keep provider/model IDs out of the semantic contract. The verified Grok
case in `ai-generated-visuals.md` covers documented image capabilities only; it does not establish
video support or define this skill's prompt grammar.

## Required companion artifacts

Generate:

- poster frame bound pixel-for-pixel to generated frame 0, plus 320/375/390/430 px previews
- final-frame companion bound pixel-for-pixel to the last generated frame, plus the same previews
- static fallback summarizing the entire sequence
- native-text accessible summary
- generated-media disclosure for generated editorial motion

The fallback must be selected intentionally, not an arbitrary video thumbnail.

## Integrity rules

- Interpolate only where the data model permits; otherwise use discrete steps.
- Do not invent intermediate measurements.
- Do not accelerate or slow time without labeling the mapping.
- Keep axes/domains fixed across comparable frames.
- Preserve uncertainty through the sequence.
- Never add urgency, causality, or recommendation through sound, speed, or color.
- Preserve the selected `RepresentationRole` through poster, first frame, clip, final frame, and
  fallback; never let a generated poster look documentary.

## Rejection conditions

Reject motion when:

- the final frame contains the whole answer
- the sequence consists only of text fades
- playback is needed to discover a basic number
- there is no static fallback
- the output becomes unreadable after Telegram compression
- motion exists solely for branding or novelty
- generation produces fewer than two reviewable candidates before selection
- the storyboard, references, or intermediate motion imply facts outside the TruthContract
- the clip resembles fabricated现场 footage of a real or sensitive event
- OCR finds unexpected text, numbers, logos, watermarks, or pseudo-UI
- the only available fallback is an arbitrary thumbnail rather than a complete static answer
