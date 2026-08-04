# GitHub visual benchmark

Use this corpus as a maintained best-of reference, not as a claim that every GitHub
repository has been exhaustively proven inferior. Before a major release, repeat repository
and code search, update the corpus, and run the dominance tests in `acceptance-gates.md`.

Repository rows record observed visual patterns, not guaranteed current runtime support.
Only official Telegram Bot API documentation establishes protocol capabilities; verify every
third-party SDK, wrapper, server, and client with the runtime feature gate in
`telegram-10.2.md`.

All repository capability observations below were rechecked on **2026-08-03 (UTC)**. Each row
pins the inspected default-branch commit; a release is listed only when GitHub exposed a latest
release at observation time. “No release confirmed” means the observation is anchored to the
named default branch, not to an inferred version.

## Contents

- Benchmark dimensions and reference corpus
- Cross-project findings and required advantages
- Corpus update procedure

## Benchmark dimensions

Score systems on:

1. semantic recognition from arbitrary script/output
2. RepresentationRole plus text/image/video carrier selection and album packaging
3. correctness of graphical encoding
4. Telegram-native and mobile legibility
5. CJK, contrast, missingness, and uncertainty
6. deterministic generation and fallback
7. cross-domain reuse without business coupling
8. RepresentationRole correctness and generated/documentary separation
9. claim grounding, image-caption complementarity, consistency, and OCR QA
10. provider capability gating, candidate review, provenance, and fail-closed degradation

## Reference corpus

### Telegram primitives

| Project | Observed ref (2026-08-03 UTC) | Borrow | Do not copy |
| --- | --- | --- | --- |
| [python-telegram-bot](https://github.com/python-telegram-bot/python-telegram-bot) | [`master@1d79961`](https://github.com/python-telegram-bot/python-telegram-bot/commit/1d79961351aae5d23248aab57eebe748d622e03e); latest release `v22.8` | official-style examples for media, keyboards, Web Apps | transport/API examples are not a visual decision system |
| [aiogram](https://github.com/aiogram/aiogram) | [`dev-3.x@c1b0353`](https://github.com/aiogram/aiogram/commit/c1b0353ce3d3f8d70f90469038939a956e9e09f7); latest release `v3.30.0` | examples/types for photo, animation, video, and media groups in inspected revisions | repository presence does not prove installed-runtime support or justify a medium |
| [node-telegram-bot-api](https://github.com/yagop/node-telegram-bot-api) | [`master@62574d3`](https://github.com/yagop/node-telegram-bot-api/commit/62574d3c1da4ab4be22d6792f000544584fb2887); latest release `v1.2.0` | broad Telegram carrier coverage | no semantic-to-visual compiler |
| [go-telegram/bot](https://github.com/go-telegram/bot) | [`main@d7672bb`](https://github.com/go-telegram/bot/commit/d7672bb6b79139ab7c45bd0feaa3211a4b15f113); latest release `v1.23.0` | direct media upload patterns | no content grammar or mobile QA |

### Monitoring and status

| Project | Observed ref (2026-08-03 UTC) | Borrow | Do not copy |
| --- | --- | --- | --- |
| [Grafana](https://github.com/grafana/grafana) | [`main@f2f9104`](https://github.com/grafana/grafana/commit/f2f910453431d57c0775f934fb022d32b46ee0d2); latest release `v13.1.1` | alert-panel screenshots preserve nearby quantitative evidence | desktop panels often shrink poorly in Telegram |
| [Gatus](https://github.com/TwiN/gatus) | [`master@73381e4`](https://github.com/TwiN/gatus/commit/73381e41799d7dfa05f90e0f079a5f50011c6f7c); latest release `v5.36.0` | compact condition results and triggered/resolved contrast | plain template is not enough for trend/topology/geo |
| [Healthchecks](https://github.com/healthchecks/healthchecks) | [`master@5086d28`](https://github.com/healthchecks/healthchecks/commit/5086d282ea33831e8c86eb9d0802dc2602c66ef7); latest release `v4.3` | schedule, downtime, last observation, and evidence hierarchy | verbose operational text as the universal format |
| [Uptime Kuma](https://github.com/louislam/uptime-kuma) | [`master@948fdd7`](https://github.com/louislam/uptime-kuma/commit/948fdd78a941bfaeb2f69e91c700818623cf9bc6); latest release `2.5.0` | provider templates and concise state summaries | status prose without visual relationship selection |
| [Prometheus Alertmanager Bot](https://github.com/metalmatze/alertmanager-bot) | [`master@fbfa20b`](https://github.com/metalmatze/alertmanager-bot/commit/fbfa20b99f9dc3f1a40625108131092dc74fb362); latest release `0.4.3` | templated alert payloads and real-payload testing | template transport logic as visual architecture |
| [Zabbix Telegram](https://github.com/BlackVS/zabbix-telegram) | [`master@c9076bc`](https://github.com/BlackVS/zabbix-telegram/commit/c9076bca18909ff4b192320203bd1a56288fc17a); no release confirmed | graph/image attachment with monitoring context | fixed monitoring vocabulary and screenshot dependence |

### Finance and quantitative visuals

| Project | Observed ref (2026-08-03 UTC) | Borrow | Do not copy |
| --- | --- | --- | --- |
| [Freqtrade](https://github.com/freqtrade/freqtrade) | [`develop@52cb427`](https://github.com/freqtrade/freqtrade/commit/52cb427b2dd78976080612b1605175ccc396b6fe); latest release `2026.7` | compact status/profit tables and financial hierarchy | trading actions or domain-specific decisions |
| [Hummingbot Condor](https://github.com/hummingbot/condor) | [`main@89b2556`](https://github.com/hummingbot/condor/commit/89b2556e83b5b561d89ad4dc88fb346de382c888); no release confirmed | portfolio, PnL, trend, and composition dashboard patterns | desktop dashboard density |
| [Crypto-Signal](https://github.com/CryptoSignal/Crypto-Signal) | [`master@7cb9c5c`](https://github.com/CryptoSignal/Crypto-Signal/commit/7cb9c5c6cd226c6fe2d345e4bda3bec8156cefec); no release confirmed | indicator overlays and multi-timeframe evidence | unexplained indicator density |
| [crypto-opnbot](https://github.com/hawooni/crypto-opnbot) | [`master@ca17b2a`](https://github.com/hawooni/crypto-opnbot/commit/ca17b2a636ec40d4fc8afd03dd77f42cd0bc18a1); latest release `v0.4.0` | on-demand chart images with price context | third-party chart screenshot as universal renderer |
| [Jesse](https://github.com/jesse-ai/jesse) | [`master@9e9d198`](https://github.com/jesse-ai/jesse/commit/9e9d198f55d731546688c141b4f7683d7fc1d180); no release confirmed | quantitative chart conventions and reproducible analysis | trading framework coupling |

### News and content summaries

| Project | Observed ref (2026-08-03 UTC) | Borrow | Do not copy |
| --- | --- | --- | --- |
| [TrendRadar](https://github.com/sansan0/TrendRadar) | [`master@8ee2602`](https://github.com/sansan0/TrendRadar/commit/8ee26026ba6c11dec41a95fb3895a7162876caa1); no release confirmed | grouped trends, ordering, keyword emphasis, Telegram delivery | ranking alone as semantic understanding |
| [RSS-to-Telegram-Bot](https://github.com/Rongronggg9/RSS-to-Telegram-Bot) | [`dev@3b25a60`](https://github.com/Rongronggg9/RSS-to-Telegram-Bot/commit/3b25a60602edab28defa0a7c356210a488943f38); latest release `v2.10.0` | preserve native source media and concise metadata | one feed template for all content relationships |
| [Zam](https://github.com/AminAlam/Zam) | [`master@5bb9250`](https://github.com/AminAlam/Zam/commit/5bb925040141968c61e62c5dc023e2e911f9a9e2); no release confirmed | screenshot composition, RTL/CJK-aware rendering, progress cues | browser screenshot when native text is superior |

### AI-native illustration and multimodal planning

| Project | Observed ref (2026-08-03 UTC) | Borrow | Do not copy |
| --- | --- | --- | --- |
| [Alibaba LumenX](https://github.com/alibaba/lumenx) | [`main@7a1213a`](https://github.com/alibaba/lumenx/commit/7a1213a0db73ab90ca976f5c4b4ca680e1ae1d2d); no release confirmed | entity extraction, one-action storyboard beats, exact entity references, multi-reference assets, strict prompt polish, structured failure | full film-production stack or permission to embellish facts |
| [HKUDS ViMax](https://github.com/HKUDS/ViMax) | [`main@05a4894`](https://github.com/HKUDS/ViMax/commit/05a48943878312d88fe5a016c12a9654940ecc43); latest release `v1.2.0` | semantic reference selection, same-camera/recency continuity, structured index validation, multi-candidate VLM consistency review | forced selection when every candidate is inadequate |
| [Paper2Poster](https://github.com/Paper2Poster/Paper2Poster) | [`main@623d042`](https://github.com/Paper2Poster/Paper2Poster/commit/623d042f283acee782b2644d6abd63f75eccfa1f); no release confirmed | top-down visual-in-the-loop planning, relevance filtering, separate content/layout judges, quiz-based coverage evaluation | poster density or desktop layout on Telegram |
| [Microsoft LIDA](https://github.com/microsoft/lida) | [`main@d892e20`](https://github.com/microsoft/lida/commit/d892e20be0cf8263644f2575f097ccecebebf812); no release confirmed | data fields → goal → code → evaluate/repair; deterministic chart as an infographic constraint | assuming experimental diffusion output is numerically faithful |
| [PaperBanana community implementation](https://github.com/llmsresearch/paperbanana) | [`main@8b4745a`](https://github.com/llmsresearch/paperbanana/commit/8b4745ad302439eded5884c9ec77412d99931047); latest release `v0.3.0` | source structuring, reference retrieval, planner/stylist separation, visualizer↔critic loop, prompt recording and rollback | fail-open acceptance when the critic fails; academic styling as a universal grammar |
| [ArcReel](https://github.com/ArcReel/ArcReel) | [`main@2e81e32`](https://github.com/ArcReel/ArcReel/commit/2e81e32d966054e2434f0c40a3143d91cdbcbc3f); latest release `v0.24.0` | model-level capability truth, strict T2I/I2I gating, version history, image-edit branching | provider/platform complexity inside the visual contract |
| [StoryDiffusion](https://github.com/HVision-NKU/StoryDiffusion) | [`main@8de45e4`](https://github.com/HVision-NKU/StoryDiffusion/commit/8de45e424887766fdd84dc917436ff8605f00149); no release confirmed | optional long-range character/style consistency for comics | model/GPU-specific implementation as a required backend |
| [AI Comic Factory](https://github.com/jbilcke-hf/ai-comic-factory) | [`main@c5dc3c7`](https://github.com/jbilcke-hf/ai-comic-factory/commit/c5dc3c7dafeb593efa3b7c95431ee982965bb524); no release confirmed | structured panel instructions/speech/caption and post-composed text outside generated pixels | permissive malformed-JSON fallback or generic aesthetic prompt padding |
| [Stanford STORM](https://github.com/stanford-oval/storm) | [`main@fb951af`](https://github.com/stanford-oval/storm/commit/fb951af7744dab086e34962e9bc6fe878e145f83); latest release `v1.1.0` | claim/source curation, outline-before-writing, citations, duplicate-content removal | moving retrieval and editorial importance decisions into this visual skill |
| [Microsoft Data Formulator](https://github.com/microsoft/data-formulator) | [`main@5d4f7b3`](https://github.com/microsoft/data-formulator/commit/5d4f7b32b41888c21ca345742cdc1e6abb566d7f); latest release `0.7.0` | semantic chart planning, transformation lineage, anchored branches and previews | interactive desktop analysis UI as Telegram output |

### Verified provider capability example

This live-document capability observation was checked on **2026-08-03 (UTC)**; the provider
documentation exposes no immutable release or commit anchor, so it must be rechecked rather than
treated as a pinned specification. Use official provider documentation only to populate runtime
capability adapters. The
[xAI image-generation guide](https://docs.x.ai/developers/model-capabilities/images/generation)
is one verified example for generation, editing, multiple references, batch candidates, aspect
ratio/resolution, moderation metadata, and temporary outputs. Query the current
[image model catalog](https://docs.x.ai/developers/rest-api-reference/inference/models); do not
hardcode a remembered Grok model ID, treat Grok as the preferred core, or project its capabilities
onto other providers.

### Maps and spatial evidence

| Project | Observed ref (2026-08-03 UTC) | Borrow | Do not copy |
| --- | --- | --- | --- |
| [plane-notify](https://github.com/Jxck-S/plane-notify) | [`main@8f69504`](https://github.com/Jxck-S/plane-notify/commit/8f69504f51992aefcc87cf3c54e3100ddb9d64a9); no release confirmed | path, direction, altitude/location context | aviation-specific field layout |
| [earthquake-talker-light](https://github.com/neuwcodebox/earthquake-talker-light) | [`main@b46a968`](https://github.com/neuwcodebox/earthquake-talker-light/commit/b46a9683bfe800abfb1cd46145c6d7467710ff83); no release confirmed | event point, affected area, and geographic urgency | fixed earthquake severity semantics |
| [py-staticmaps](https://github.com/flopp/py-staticmaps) | [`master@e0266dc`](https://github.com/flopp/py-staticmaps/commit/e0266dc40163e87ce42a0ea5d8836a9a4bd92208); latest release `v0.3.0` | deterministic static points, lines, polygons, and bounds | low-level drawing without visual hierarchy |
| [Bellingcat Toolkit](https://github.com/bellingcat/toolkit) | [`main@c63b219`](https://github.com/bellingcat/toolkit/commit/c63b219843dd508a5473eab68ce1a6c3c1b73b28); no release confirmed | route, distance, polygon, and map-evidence tool patterns | external investigation UI as a Telegram card |

### Motion

| Project | Observed ref (2026-08-03 UTC) | Borrow | Do not copy |
| --- | --- | --- | --- |
| [Remotion](https://github.com/remotion-dev/remotion) | [`main@2495adb`](https://github.com/remotion-dev/remotion/commit/2495adb31d2c7bc9531cb899f404e77988109b2a); latest release `v4.0.505` | deterministic data-driven video composition | motion without a semantic admission test |
| [Stickerify](https://github.com/Stickerifier/Stickerify) | [`main@44fa406`](https://github.com/Stickerifier/Stickerify/commit/44fa4063482ef45e5af90d49cba4a667ace4372f); no release confirmed | Telegram-oriented media conversion | conversion as explanatory visualization |

## Cross-project finding within the dated corpus

The corpus contains strong point solutions:

- Telegram libraries expose carriers.
- monitoring tools preserve state and evidence
- finance tools provide charts
- news tools provide ordering and media
- map tools provide geometry
- video tools provide deterministic composition
- AI-native studios provide storyboard, reference, candidate, and consistency loops
- research systems provide claim curation, visual critics, prompt provenance, and repair

The integration gap observed in this named, dated corpus is the ability to inspect arbitrary
script semantics, identify the
dominant relationship, choose RepresentationRole independently from carrier, compile either a
source-bound grammar or a truth-bounded generative plan, and validate it on Telegram mobile without
changing business behavior or fabricating documentary evidence.

## Required differentiators within this benchmark

The skill must demonstrate all of the following together:

- domain-neutral semantic roles and VisualIntent
- two-stage RepresentationRole and text/image/video carrier selection with recorded reasoning
- official Rich Message path behind runtime feature gates plus safe degradation
- direct source-traceable `VisualSpec` text compilation and explicit deterministic-evidence
  `VisualSpec` → source-bound `RenderSpec` image/video compilation
- first-class anchor, threshold, uncertainty, timeline, map, and motion grammars
- CJK/mobile/accessibility gates
- data-to-pixel traceability
- a claim ledger in `TruthContract.claims`, permitted metaphors, and `GenerationSpec` for
  stochastic editorial/hybrid pixels
- LLM storyboard, model-level capability resolution, 2–4 candidates, blind
  grounding/complementarity/OCR critics, deterministic overlay, and fail-closed fallback
- strict image-caption complementarity and generated-media disclosure
- fake现场/photorealistic event-reconstruction prohibition and verified documentary provenance
- static fallbacks for motion and rich features
- no ownership of routing, retry, alert policy, or business judgment

## Updating the corpus

For each release:

1. Search GitHub repository names, topics, README text, and code for Telegram plus the visual
   intents in `semantic-roles.md`.
2. Record candidates before judging them.
3. Deep-read source, examples, and screenshots for high-signal projects.
4. Add a project only when a reusable visual strength is evidenced.
5. Add a golden case whenever a competitor exposes a new capability.
6. Maintain 85 deterministic plus 30 AI-native cases; add a case whenever a competitor exposes a
   new representation, grounding, consistency, capability, or fallback mechanism.
7. Compare artifacts side by side at 390 px using the same source data and native caption.
8. Remove stale claims; keep direct repository or official-document links.

Do not claim universal superiority from stars, feature counts, or a one-time search. Claim
release superiority only against the named, dated corpus and passing dominance matrix.
