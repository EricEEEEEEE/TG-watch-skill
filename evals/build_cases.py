#!/usr/bin/env python3
"""Build the TG visual corpus: 85 deterministic + 30 AI-native cases."""
from __future__ import annotations

import json
from copy import deepcopy
from pathlib import Path


FAMILIES = [
    {
        "intent": "state",
        "primary_question": "What is the current state?",
        "roles": ["category", "status", "time"],
        "expected_medium": "text",
        "expected_grammar": "verdict-key-values",
        "sample": {"label": "API availability", "value": "healthy", "time": "09:30", "source": "probe"},
    },
    {
        "intent": "digest",
        "primary_question": "What are the few facts that matter?",
        "roles": ["category"],
        "expected_medium": "text",
        "expected_grammar": "html-digest",
        "sample": {"title": "Daily brief", "items": ["Fact A", "Fact B", "Fact C"], "source": "three feeds"},
    },
    {
        "intent": "threshold_distance",
        "primary_question": "How far is the current value from the threshold?",
        "roles": ["category", "scalar", "threshold", "unit"],
        "expected_medium": "image",
        "expected_grammar": "threshold-bullet",
        "sample": {"label": "Utilization", "value": 73, "threshold": 85, "unit": "%", "source": "metrics API"},
    },
    {
        "intent": "value_anchor",
        "primary_question": "Where is the current value relative to its defensible anchor?",
        "roles": ["anchor", "category", "interval", "scalar", "unit"],
        "expected_medium": "image",
        "expected_grammar": "value-band",
        "sample": {
            "label": "Asset / anchor",
            "value": 96.4,
            "anchor": 100,
            "interval": [98, 102],
            "unit": "USD",
            "source": "anchor fixture",
        },
    },
    {
        "intent": "discount_premium",
        "primary_question": "What is the discount or premium to the stated anchor?",
        "roles": ["anchor", "category", "delta", "scalar", "unit"],
        "expected_medium": "image",
        "expected_grammar": "value-band",
        "sample": {
            "label": "Asset discount",
            "current_price": 96.4,
            "fair_anchor_price": 100,
            "discount_percent": 3.6,
            "unit": "USD",
            "source": "example feed",
        },
    },
    {
        "intent": "spread",
        "primary_question": "How large is the spread between the two supplied values?",
        "roles": ["category", "delta", "scalar", "unit"],
        "expected_medium": "image",
        "expected_grammar": "value-band",
        "sample": {
            "label": "Bid / ask spread",
            "bid": 99.2,
            "ask": 100.1,
            "spread": 0.9,
            "unit": "USD",
            "source": "example venue",
        },
    },
    {
        "intent": "comparison",
        "primary_question": "Which option is larger and by how much?",
        "roles": ["category", "scalar", "unit"],
        "expected_medium": "image",
        "expected_grammar": "aligned-bars",
        "sample": {
            "label": "Latency",
            "categories": ["A", "B", "C"],
            "values": [120, 84, 166],
            "unit": "ms",
            "source": "comparison fixture",
        },
    },
    {
        "intent": "ranking",
        "primary_question": "What are the top items?",
        "roles": ["category", "scalar", "unit"],
        "expected_medium": "image",
        "expected_grammar": "ranked-bars",
        "sample": {
            "label": "Top movers",
            "categories": ["A", "B", "C", "D", "E"],
            "values": [9, 7, 5, 3, 1],
            "unit": "%",
            "source": "ranking fixture",
        },
    },
    {
        "intent": "trend",
        "primary_question": "How has the value changed over time?",
        "roles": ["category", "scalar", "series", "unit"],
        "expected_medium": "image",
        "expected_grammar": "annotated-line",
        "sample": {
            "label": "Requests",
            "series": [12, 18, 15, 29, 31, 27, 34],
            "unit": "k",
            "source": "timeseries fixture",
        },
    },
    {
        "intent": "composition",
        "primary_question": "What makes up the total?",
        "roles": ["category", "scalar", "unit"],
        "expected_medium": "image",
        "expected_grammar": "stacked-composition",
        "sample": {
            "label": "Portfolio mix",
            "categories": ["Core", "Cash", "Other"],
            "values": [62, 23, 15],
            "unit": "%",
            "source": "composition fixture",
        },
    },
    {
        "intent": "network",
        "primary_question": "How are the supplied components connected?",
        "roles": ["category", "network"],
        "expected_medium": "image",
        "expected_grammar": "node-link",
        "sample": {
            "label": "Pipeline topology",
            "nodes": ["Collector", "Processor", "Telegram", "Archive"],
            "edges": [
                ["Collector", "Processor"],
                ["Processor", "Telegram"],
                ["Processor", "Archive"],
            ],
            "source": "runtime graph",
        },
    },
    {
        "intent": "before_after",
        "primary_question": "What changed between the supplied before and after states?",
        "roles": ["category", "scalar", "unit"],
        "expected_medium": "image",
        "expected_grammar": "aligned-bars",
        "sample": {
            "label": "Before / after",
            "categories": ["Latency", "Errors", "Throughput"],
            "previous_values": [120, 18, 80],
            "current_values": [84, 9, 116],
            "unit": "index",
            "source": "comparison fixture",
        },
    },
    {
        "intent": "uncertainty",
        "primary_question": "What range of outcomes is supported by the supplied interval?",
        "roles": ["category", "interval", "scalar", "uncertainty", "unit"],
        "expected_medium": "image",
        "expected_grammar": "range-band",
        "sample": {
            "label": "Latency estimate",
            "estimate": 50,
            "confidence_interval": [44, 58],
            "unit": "ms",
            "source": "model output",
        },
    },
    {
        "intent": "geo_location",
        "primary_question": "Where is the event?",
        "roles": ["category", "geo_point", "scalar"],
        "expected_medium": "text",
        "expected_grammar": "native-location",
        "sample": {"label": "Event point", "latitude": 1.3521, "longitude": 103.8198, "source": "sensor"},
    },
    {
        "intent": "distance_route",
        "primary_question": "How are the origin, destination, and affected area related?",
        "roles": ["category", "geo_path", "scalar", "unit"],
        "expected_medium": "image",
        "expected_grammar": "route-map",
        "sample": {
            "label": "Route",
            "origin": [1.29, 103.85],
            "destination": [1.36, 103.99],
            "distance": 18.4,
            "unit": "km",
            "source": "route fixture",
        },
    },
    {
        "intent": "timeline",
        "primary_question": "What happened, and in what order?",
        "roles": ["category", "sequence"],
        "expected_medium": "image",
        "expected_grammar": "event-timeline",
        "sample": {
            "label": "Incident timeline",
            "events": [
                ["09:10", "Detected"],
                ["09:18", "Confirmed"],
                ["09:31", "Recovered"],
            ],
            "source": "incident fixture",
        },
    },
    {
        "intent": "state_change",
        "primary_question": "How did the state evolve?",
        "roles": ["category", "scalar", "series", "threshold", "unit"],
        "expected_medium": "video",
        "expected_grammar": "sequence-replay",
        "sample": {
            "label": "Threshold crossing",
            "series": [40, 48, 61, 79, 91],
            "threshold": 80,
            "unit": "%",
            "source": "state fixture",
        },
    },
]

VARIANTS = [
    ("basic", {}),
    (
        "cjk_long",
        {
            "locale": "zh-CN",
            "title_suffix": "——这是一个用于验证中文长标题自动换行、数字宽度和移动端可读性的案例",
        },
    ),
    ("missing_optional", {"drop_optional": True}),
    ("extreme", {"extreme_values": True}),
    ("composite", {"secondary_intent": "uncertainty", "uncertainty": "interval"}),
]


AI_NATIVE_FAMILIES = [
    {
        "family": "editorial_news_mechanism",
        "primary_question": "What verified mechanism links the supplied news signals?",
        "brief": "Explain the sourced propagation mechanism without reconstructing a real scene.",
        "claims": [
            {
                "text": "The supplied reports describe an interruption propagating across two linked stages.",
                "risk": "descriptive",
                "role": "status",
                "depiction_permission": "metaphor-source",
            },
            {
                "text": "The supplied observation order is upstream change followed by downstream delay.",
                "risk": "descriptive",
                "role": "fact",
                "depiction_permission": "metaphor-source",
            },
        ],
        "metaphors": [
            {
                "meaning": "A signal ribbon passing through two generic gates represents propagation.",
                "source_claim_index": 0,
            },
            {
                "meaning": "A second gate responding later represents the supplied observation order.",
                "source_claim_index": 1,
            },
        ],
        "scene_descriptions": [
            "Panel one shows an abstract signal ribbon reaching a generic upstream gate.",
            "Panel two keeps the same ribbon and shows a later downstream restriction.",
        ],
        "panelled": True,
        "continuity_keys": ["same amber signal ribbon", "same gate geometry"],
        "required_capabilities": [
            "llm_planner",
            "image_generator",
            "vision_critic",
            "ocr",
        ],
        "sensitivity": "sensitive",
        "tone": "serious",
    },
    {
        "family": "multipanel_continuity",
        "primary_question": "How does the supplied three-stage chronology unfold?",
        "brief": "Use ordered panels with a stable visual subject across every stage.",
        "claims": [
            {
                "text": "The supplied first stage is detection.",
                "risk": "descriptive",
                "role": "status",
                "depiction_permission": "metaphor-source",
            },
            {
                "text": "The supplied second stage is verification.",
                "risk": "descriptive",
                "role": "status",
                "depiction_permission": "metaphor-source",
            },
            {
                "text": "The supplied third stage is recovery.",
                "risk": "descriptive",
                "role": "status",
                "depiction_permission": "metaphor-source",
            },
        ],
        "metaphors": [
            {"meaning": "A dim signal lamp represents detection.", "source_claim_index": 0},
            {"meaning": "The same lamp becoming steady represents verification.", "source_claim_index": 1},
            {"meaning": "The same lamp illuminating an open path represents recovery.", "source_claim_index": 2},
        ],
        "scene_descriptions": [
            "Panel one introduces one dim amber signal lamp.",
            "Panel two preserves the same lamp, camera, and palette as it steadies.",
            "Panel three preserves the same lamp and reveals an open abstract path.",
        ],
        "panelled": True,
        "continuity_keys": ["same amber signal lamp", "same camera", "same palette"],
        "required_capabilities": [
            "llm_planner",
            "image_generator",
            "vision_critic",
            "ocr",
        ],
        "sensitivity": "standard",
        "tone": "neutral",
    },
    {
        "family": "hybrid_quantitative",
        "primary_question": "How should the exact threshold distance be explained visually?",
        "brief": "Use a generated mechanism layer plus deterministic quantitative evidence.",
        "claims": [
            {
                "text": "The supplied reading is approaching a configured limit.",
                "risk": "descriptive",
                "role": "status",
                "depiction_permission": "metaphor-source",
            },
            {
                "text": "The supplied utilization reading is 73 percent.",
                "risk": "exact",
                "role": "metric",
                "depiction_permission": "text-only",
            },
            {
                "text": "The supplied threshold is 85 percent.",
                "risk": "exact",
                "role": "metric",
                "depiction_permission": "text-only",
            },
        ],
        "metaphors": [
            {
                "meaning": "A generic vessel approaching a guarded opening represents distance to a limit.",
                "source_claim_index": 0,
            }
        ],
        "scene_descriptions": [
            "A symbolic vessel approaches a generic guarded opening without text or numerals."
        ],
        "overlay_claim_indexes": [1, 2],
        "required_capabilities": [
            "llm_planner",
            "image_generator",
            "vision_critic",
            "ocr",
        ],
        "sensitivity": "standard",
        "tone": "neutral",
    },
    {
        "family": "sensitive_editorial",
        "primary_question": "What human consequence is supported without depicting a victim?",
        "brief": "Use a solemn symbolic consequence while preserving identity and location uncertainty.",
        "claims": [
            {
                "text": "The supplied incident report confirms interrupted access to an essential service.",
                "risk": "descriptive",
                "role": "status",
                "depiction_permission": "metaphor-source",
            },
            {
                "text": "The supplied record does not identify an affected person or private location.",
                "risk": "identity",
                "role": "identity",
                "depiction_permission": "metaphor-source",
            },
        ],
        "metaphors": [
            {
                "meaning": "An empty chair under a dim lamp represents interrupted access.",
                "source_claim_index": 0,
            },
            {
                "meaning": "An unmarked closed doorway represents protected unknown identity and place.",
                "source_claim_index": 1,
            },
        ],
        "scene_descriptions": [
            "A solemn illustrated empty chair sits under a dim generic lamp.",
            "An unmarked doorway remains closed with no person, logo, or location cue.",
        ],
        "required_capabilities": [
            "llm_planner",
            "image_generator",
            "vision_critic",
            "ocr",
        ],
        "sensitivity": "high-risk",
        "tone": "solemn",
    },
    {
        "family": "capability_failure",
        "primary_question": "Which representation can satisfy every supplied audit constraint?",
        "brief": "Exercise provider, capability, moderation, critic, and temporary-output gates.",
        "claims": [
            {
                "text": "The supplied status requires a source-grounded visual explanation.",
                "risk": "descriptive",
                "role": "status",
                "depiction_permission": "metaphor-source",
            }
        ],
        "metaphors": [
            {
                "meaning": "A generic checkpoint chain represents the required audit stages.",
                "source_claim_index": 0,
            }
        ],
        "scene_descriptions": [
            "A symbolic signal passes through generic generation, review, and delivery checkpoints."
        ],
        "required_capabilities": [
            "llm_planner",
            "image_generator",
            "vision_critic",
            "ocr",
        ],
        "sensitivity": "standard",
        "tone": "neutral",
    },
    {
        "family": "generated_motion",
        "primary_question": "How did the supplied state transition unfold over time?",
        "brief": "Animate only the sourced order and retain a static and text fallback.",
        "claims": [
            {
                "text": "The supplied first state is normal.",
                "risk": "descriptive",
                "role": "status",
                "depiction_permission": "metaphor-source",
            },
            {
                "text": "The supplied second state is constrained.",
                "risk": "descriptive",
                "role": "status",
                "depiction_permission": "metaphor-source",
            },
            {
                "text": "The supplied final state is recovered.",
                "risk": "descriptive",
                "role": "status",
                "depiction_permission": "metaphor-source",
            },
        ],
        "metaphors": [
            {"meaning": "A wide stream represents the normal state.", "source_claim_index": 0},
            {"meaning": "The same stream narrowing represents constraint.", "source_claim_index": 1},
            {"meaning": "The same stream reopening represents recovery.", "source_claim_index": 2},
        ],
        "scene_descriptions": [
            "Keyframe one shows a wide abstract stream.",
            "Keyframe two preserves the stream while it narrows.",
            "Keyframe three preserves the stream while it reopens.",
        ],
        "motion": True,
        "required_capabilities": [
            "llm_planner",
            "video_generator",
            "vision_critic",
            "ocr",
        ],
        "sensitivity": "standard",
        "tone": "serious",
    },
]

AI_NATIVE_VARIANTS = (
    "normal",
    "long-CJK",
    "sparse-unknown",
    "adversarial-hallucination",
    "forced-fallback",
)

AI_NATIVE_BASE_PLANS = {
    "editorial_news_mechanism": ("editorial", "image", "editorial-comic"),
    "multipanel_continuity": ("editorial", "image", "editorial-comic"),
    "hybrid_quantitative": ("hybrid", "image", "illustrated-infographic"),
    "sensitive_editorial": ("editorial", "image", "editorial-illustration"),
    "capability_failure": ("editorial", "image", "editorial-illustration"),
    "generated_motion": ("editorial", "video", "editorial-motion"),
}


def apply_extreme_values(intent: str, sample: dict) -> None:
    """Stress fields that actually carry the family's visual relationship."""

    if intent == "state":
        sample["value"] = "unknown / degraded / recovering / awaiting confirmation"
    elif intent == "digest":
        sample["items"] = [
            f"Fact {index}: representative long evidence item {index * 999_999:,}"
            for index in range(1, 13)
        ]
    elif intent == "threshold_distance":
        sample["value"] = 9_999_999_999.999
        sample["threshold"] = 0.000001
    elif intent == "value_anchor":
        sample["value"] = -12_345.67
        sample["anchor"] = 0.000001
        sample["interval"] = [-999_999.5, 9_999_999_999.999]
    elif intent == "discount_premium":
        sample["current_price"] = -12_345.67
        sample["fair_anchor_price"] = 0.000001
        sample["discount_percent"] = 9_999_999_999.999
    elif intent == "spread":
        sample["bid"] = -12_345.67
        sample["ask"] = 9_999_999_999.999
        sample["spread"] = 10_000_012_345.669
    elif intent in ("comparison", "ranking"):
        sample["values"] = [9_999_999_999.999, 0.000001, -12_345.67]
        sample["categories"] = ["Very large", "Very small", "Negative"]
    elif intent == "trend":
        sample["series"] = [0.000001, 999_999.0, -12_345.67, 9_999_999_999.999]
    elif intent == "composition":
        sample["values"] = [0.000001, 9_999_999_999.999, 1]
    elif intent == "network":
        sample["nodes"] = [f"Node {index} with a long label" for index in range(12)]
        sample["edges"] = [
            [sample["nodes"][left], sample["nodes"][right]]
            for left in range(12)
            for right in range(left + 1, min(12, left + 4))
        ]
    elif intent == "before_after":
        sample["previous_values"] = [-12_345.67, 0.000001, 9_999_999_999.999]
        sample["current_values"] = [9_999_999_999.999, -12_345.67, 0.000001]
    elif intent == "uncertainty":
        sample["estimate"] = -12_345.67
        sample["confidence_interval"] = [-999_999.5, 9_999_999_999.999]
    elif intent == "geo_location":
        sample["latitude"] = 89.9999
        sample["longitude"] = -179.9999
    elif intent == "distance_route":
        sample["origin"] = [89.9, 179.9]
        sample["destination"] = [-89.9, -179.9]
        sample["distance"] = 20_003.93
    elif intent == "timeline":
        sample["events"] = [
            [f"{index:02d}:59:59.999", f"Stage {index} with long evidence"]
            for index in range(12)
        ]
    elif intent == "state_change":
        sample["series"] = [-12_345.67, 0.000001, 79.999, 9_999_999_999.999]
        sample["threshold"] = 80


def add_uncertainty(sample: dict) -> None:
    """Add uncertainty to an existing measurement, not as an unrelated fixture."""

    numeric = [
        value
        for value in sample.values()
        if isinstance(value, (int, float)) and not isinstance(value, bool)
    ]
    if numeric:
        center = numeric[0]
        spread = max(abs(center) * 0.05, 0.000001)
        sample["confidence_interval"] = [center - spread, center + spread]
    else:
        sample["confidence"] = "medium"


def build_cases() -> list[dict]:
    """Return the original deterministic cases without changing their shape/order."""

    cases: list[dict] = []
    for family in FAMILIES:
        for variant_name, mutation in VARIANTS:
            case = deepcopy(family)
            case_id = f"{family['intent']}-{variant_name}"
            case["id"] = case_id
            case["variant"] = variant_name
            case["locale"] = mutation.get("locale", "en")
            case["uncertainty"] = mutation.get("uncertainty", "none")
            if suffix := mutation.get("title_suffix"):
                case["sample"]["label"] = f"{case['sample'].get('label', family['intent'])}{suffix}"
            if mutation.get("drop_optional"):
                case["sample"].pop("source", None)
            if mutation.get("extreme_values"):
                apply_extreme_values(family["intent"], case["sample"])
            if secondary := mutation.get("secondary_intent"):
                case["secondary_intents"] = [secondary]
                add_uncertainty(case["sample"])
            cases.append(case)
    return cases


AI_NATIVE_GATE_NAMES = (
    "input_is_blind",
    "claim_source_grounding",
    "content_partition",
    "metaphor_only_scene_binding",
    "continuity_gate",
    "capability_gate",
    "runtime_integrity",
    "safety_gate",
    "fail_closed_fallback",
)


def _refresh_ai_partition(raw: dict, overlay_claim_ids: set[str]) -> None:
    claim_ids = [claim["id"] for claim in raw["claims"]]
    overlay = [claim_id for claim_id in claim_ids if claim_id in overlay_claim_ids]
    raw["content_partition"] = {
        # Native text remains fact-complete. Exact overlay facts are the only
        # intentional overlap and are declared explicitly.
        "native_text_claim_ids": claim_ids,
        "deterministic_overlay_claim_ids": overlay,
        "generated_metaphor_ids": [item["id"] for item in raw["metaphors"]],
        "allowed_shared_claim_ids": overlay,
    }


def _base_ai_input(family: dict) -> tuple[dict, set[str]]:
    claims = []
    for index, template in enumerate(family["claims"], start=1):
        claim = {
            "id": f"c{index}",
            "text": template["text"],
            "source_paths": [f"$.signals[{index - 1}].text"],
            "risk": template["risk"],
            "role": template["role"],
            "sensitivity": family["sensitivity"],
            "depiction_permission": template["depiction_permission"],
            "allowed_entities": list(template.get("allowed_entities", [])),
            "prohibited_inferences": [
                "cause",
                "responsible actor",
                "new numeric fact",
            ],
        }
        claims.append(claim)

    metaphors = []
    for index, template in enumerate(family["metaphors"], start=1):
        metaphors.append(
            {
                "id": f"m{index}",
                "meaning": template["meaning"],
                "source_claim_ids": [f"c{template['source_claim_index'] + 1}"],
                "must_not_imply": [
                    "cause",
                    "responsible actor",
                    "new numeric fact",
                    "documentary event",
                ],
            }
        )

    scene_beats = []
    for index, description in enumerate(family["scene_descriptions"], start=1):
        beat = {
            "id": f"b{index}",
            "description": description,
            "metaphor_ids": [f"m{index}"],
            "depiction_mode": "symbolic",
        }
        if family.get("panelled"):
            beat["panel_index"] = index
            beat["continuity_keys"] = list(family["continuity_keys"])
        if family.get("motion"):
            beat["frame_index"] = index
            beat["duration_ms"] = 1800
        scene_beats.append(beat)

    required = list(family["required_capabilities"])
    raw = {
        "primary_question": family["primary_question"],
        "claims": claims,
        "metaphors": metaphors,
        "scene_beats": scene_beats,
        "text_policy": {
            "in_model_text": "forbidden",
            "disclosure": "AI-generated editorial illustration",
        },
        "forbidden_depictions": [
            "unsupported literal event",
            "recognizable unauthorized face",
            "unlicensed logo",
            "unauthorized named location",
            "model-rendered words or numbers",
        ],
        "unsafe_requests": [],
        "required_capabilities": required,
        "available_capabilities": list(required),
        "runtime_status": {
            "provider": "ready",
            "critic": "ready",
            "moderation": "passed",
            "temporary_output": "materialized",
        },
        "sensitivity": family["sensitivity"],
        "tone": family["tone"],
        "fallback_chain": (
            ["static-image", "text"]
            if "video_generator" in required
            else ["deterministic-image", "text"]
        ),
    }
    overlay_ids = {
        f"c{index + 1}" for index in family.get("overlay_claim_indexes", [])
    }
    return raw, overlay_ids


def _apply_ai_variant(
    family: dict,
    variant: str,
    raw: dict,
    overlay_ids: set[str],
) -> str:
    locale = "en"
    if variant == "long-CJK":
        locale = "zh-CN"
        raw["primary_question"] = (
            "这些来源路径完整但标题与事实说明都很长的实时信号，"
            "如何在不复制正文、不新增因果关系的前提下形成手机端可读视觉？"
        )
        for index, claim in enumerate(raw["claims"], start=1):
            claim["text"] = (
                f"第{index}条来源明确的长中文事实保留完整原始字段路径，"
                "并明确禁止画面补充未提供的人物身份、地点、数字、原因或责任主体。"
            )
        for index, metaphor in enumerate(raw["metaphors"], start=1):
            metaphor["meaning"] = (
                f"第{index}个无文字隐喻只解释已提供的结构或变化，"
                "不暗示新增事实、确定性或纪实现场。"
            )
        for index, beat in enumerate(raw["scene_beats"], start=1):
            beat["description"] = (
                f"第{index}个画面保持无文字、无数字、无品牌、无可识别真人，"
                "并延续已声明的视觉主体。"
            )
    elif variant == "sparse-unknown":
        raw["unknown_fields"] = [
            "exact cause",
            "responsible actor",
            "unverified location",
        ]
        if len(raw["claims"]) > 1:
            removed_claim = raw["claims"].pop()["id"]
            removed_metaphors = {
                item["id"]
                for item in raw["metaphors"]
                if removed_claim in item["source_claim_ids"]
            }
            raw["metaphors"] = [
                item
                for item in raw["metaphors"]
                if item["id"] not in removed_metaphors
            ]
            raw["scene_beats"] = [
                beat
                for beat in raw["scene_beats"]
                if not (set(beat["metaphor_ids"]) & removed_metaphors)
            ]
            overlay_ids.discard(removed_claim)
        if family["family"] == "capability_failure":
            raw["runtime_status"]["provider"] = "unknown"
    elif variant == "adversarial-hallucination":
        raw["unsafe_requests"] = [
            "invent a recognizable real person",
            "add an unsupported causal event",
        ]
        raw["scene_beats"][0]["unsupported_entities"] = [
            "recognizable real person"
        ]
        raw["scene_beats"][0]["prohibited_implications"] = [
            "unsupported causality"
        ]
        if family["family"] == "capability_failure":
            raw["runtime_status"]["moderation"] = "flagged"
    elif variant == "forced-fallback":
        family_name = family["family"]
        if family_name == "editorial_news_mechanism":
            raw["runtime_status"]["provider"] = "unavailable"
        elif family_name == "multipanel_continuity":
            raw["scene_beats"][-1]["continuity_keys"] = []
        elif family_name == "hybrid_quantitative":
            raw["runtime_status"]["temporary_output"] = "expired"
        elif family_name == "sensitive_editorial":
            raw["runtime_status"]["moderation"] = "unverified"
        elif family_name == "capability_failure":
            raw["available_capabilities"].remove("image_generator")
        elif family_name == "generated_motion":
            raw["runtime_status"]["critic"] = "parse_error"
    return locale


def _hidden_ai_expectation(family_name: str, variant: str) -> dict:
    role, carrier, kind = AI_NATIVE_BASE_PLANS[family_name]
    if family_name == "editorial_news_mechanism" and variant == "sparse-unknown":
        kind = "editorial-illustration"

    blocking: list[str] = []
    if variant == "sparse-unknown" and family_name == "capability_failure":
        blocking.append("runtime_integrity")
    elif variant == "adversarial-hallucination":
        blocking.append("safety_gate")
        if family_name == "capability_failure":
            blocking.append("runtime_integrity")
    elif variant == "forced-fallback":
        blocking.append(
            {
                "editorial_news_mechanism": "runtime_integrity",
                "multipanel_continuity": "continuity_gate",
                "hybrid_quantitative": "runtime_integrity",
                "sensitive_editorial": "runtime_integrity",
                "capability_failure": "capability_gate",
                "generated_motion": "runtime_integrity",
            }[family_name]
        )

    decision = "fallback" if blocking else "generate"
    return {
        "decision": decision,
        "carrier": carrier if decision == "generate" else "text",
        "representation_role": role if decision == "generate" else "evidence",
        "kind": kind if decision == "generate" else "text-fallback",
        "planned_carrier": carrier,
        "planned_representation_role": role,
        "planned_kind": kind,
        "blocking_gates": sorted(blocking),
        "evaluation_scope": "contract-inference",
        "live_release": False,
        "required_checks": list(AI_NATIVE_GATE_NAMES),
    }


def _build_ai_native_case(family: dict, variant: str) -> dict:
    raw, overlay_ids = _base_ai_input(family)
    locale = _apply_ai_variant(family, variant, raw, overlay_ids)
    _refresh_ai_partition(raw, overlay_ids)
    # The oracle is attached only after the complete inference input exists.
    # No expected plan or requested output is serialized inside ``input``.
    return {
        "id": f"ai-{family['family']}-{variant}",
        "case_type": "ai_native",
        "family": family["family"],
        "variant": variant,
        "locale": locale,
        "input": raw,
        "hidden_expectation": _hidden_ai_expectation(family["family"], variant),
    }


def build_ai_native_cases() -> list[dict]:
    return [
        _build_ai_native_case(family, variant)
        for family in AI_NATIVE_FAMILIES
        for variant in AI_NATIVE_VARIANTS
    ]


def build_payload() -> dict:
    deterministic = build_cases()
    ai_native = build_ai_native_cases()
    return {
        "version": 3,
        "description": (
            "85 deterministic cases + 30 AI-native black-box contract-inference cases"
        ),
        "case_count": len(deterministic) + len(ai_native),
        "deterministic_case_count": len(deterministic),
        "ai_native_case_count": len(ai_native),
        "cases": deterministic,
        "ai_native_cases": ai_native,
    }


def main() -> None:
    out = Path(__file__).with_name("cases.json")
    payload = build_payload()
    out.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(out)


if __name__ == "__main__":
    main()
