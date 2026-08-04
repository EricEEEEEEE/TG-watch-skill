#!/usr/bin/env python3
"""Infer a validated VisualSpec from representative JSON output.

This is a deterministic baseline for agents: it detects domain-independent
semantic roles, scores text/image/video, then delegates media selection to the
VisualSpec contract.  It never invents values or business conclusions.
"""
from __future__ import annotations

import argparse
import json
import math
import re
import sys
from pathlib import Path
from typing import Any, Dict, Iterable, List, Mapping, Optional, Sequence, Tuple

try:
    from .jsonpath_utils import (
        append_index,
        append_key,
        canonical_source_value,
        parse_jsonpath,
        resolve_jsonpath,
    )
    from .visual_spec import (
        ArtDirection,
        EvidenceAuthority,
        FeatureGate,
        ModelGate,
        Modality,
        ModalityScores,
        MotionAdmission,
        MotionAdmissionBasis,
        MotionStateBinding,
        NarrativeRole,
        RepresentationRole,
        SemanticRole,
        SourceMediaKind,
        SourceMediaReceipt,
        VisualDatum,
        VisualIntent,
        VisualSpec,
        evidence_path_is_display_authorized,
        is_visual_control_key,
        normalize_visual_control_key,
        make_visual_spec,
        motion_json_semantic_key,
        motion_semantic_projection,
        normalize_visible_semantic_text,
        select_modality,
        validate_semantic_json_object_keys,
        visual_datum_has_representation_evidence,
    )
except ImportError:
    from jsonpath_utils import (  # type: ignore
        append_key,
        append_index,
        canonical_source_value,
        parse_jsonpath,
        resolve_jsonpath,
    )
    from visual_spec import (  # type: ignore
        ArtDirection,
        EvidenceAuthority,
        FeatureGate,
        ModelGate,
        Modality,
        ModalityScores,
        MotionAdmission,
        MotionAdmissionBasis,
        MotionStateBinding,
        NarrativeRole,
        RepresentationRole,
        SemanticRole,
        SourceMediaKind,
        SourceMediaReceipt,
        VisualDatum,
        VisualIntent,
        VisualSpec,
        evidence_path_is_display_authorized,
        is_visual_control_key,
        normalize_visual_control_key,
        make_visual_spec,
        motion_json_semantic_key,
        motion_semantic_projection,
        normalize_visible_semantic_text,
        select_modality,
        validate_semantic_json_object_keys,
        visual_datum_has_representation_evidence,
    )


DEMO_PAYLOAD: Dict[str, Any] = {
    "title": "rswETH / ETH",
    "summary": "Market price is 1.56% below the 7D p95 anchor.",
    "current_price": 3210,
    "fair_anchor_price": 3261,
    "discount_percent": 1.56,
    "source": "Curve / oracle",
    "timestamp": "2026-07-23T10:30:00+08:00",
    "unit": "USD",
}

_ROLE_KEYWORDS: Tuple[Tuple[SemanticRole, Tuple[str, ...]], ...] = (
    (SemanticRole.ANCHOR, ("anchor", "fair_value", "reference", "benchmark", "nav", "peg", "锚", "公允")),
    (SemanticRole.THRESHOLD, ("threshold", "limit", "trigger", "target", "buffer", "ceiling", "floor", "阈值", "上限", "下限")),
    (SemanticRole.DELTA, ("delta", "change", "discount", "premium", "spread", "gap", "difference", "pct", "percent", "变化", "折价", "溢价", "价差")),
    (SemanticRole.INTERVAL, ("interval", "window", "duration", "range", "period", "区间", "窗口")),
    (SemanticRole.SERIES, ("series", "history", "trend", "timeseries", "candles", "points", "sparkline", "历史", "趋势")),
    (SemanticRole.GEO_POINT, ("latitude", "longitude", "lat", "lon", "lng", "location", "coordinate", "地点", "坐标", "位置")),
    (SemanticRole.GEO_PATH, ("route", "path", "trajectory", "origin", "destination", "distance", "路线", "路径", "轨迹", "距离")),
    (SemanticRole.GEO_REGION, ("region", "polygon", "radius", "geofence", "boundary", "区域", "半径", "边界")),
    (SemanticRole.NETWORK, ("network", "topology", "nodes", "edges", "dependency", "graph", "拓扑", "依赖")),
    (SemanticRole.SEQUENCE, ("timeline", "events", "steps", "sequence", "phases", "schedule", "agenda", "时间线", "步骤", "阶段", "日程")),
    (SemanticRole.UNCERTAINTY, ("confidence", "uncertainty", "probability", "lower", "upper", "p10", "p90", "置信", "概率", "不确定")),
    (SemanticRole.STATUS, ("status", "state", "severity", "health", "result", "状态", "等级")),
    (SemanticRole.SOURCE, ("source", "venue", "provider", "出处", "来源")),
    (SemanticRole.TIME, ("time", "timestamp", "date", "updated", "created", "时间", "日期")),
    (SemanticRole.UNIT, ("unit", "currency", "denomination", "单位", "币种")),
    (SemanticRole.CATEGORY, ("category", "group", "segment", "type", "label", "分类", "分组")),
)

_INTERNAL_KEYS = {
    "visual_hints",
    "runtime_policy",
    "model_gate",
    "source_media_verified",
    "source_media_receipt",
    "external_payload_allowed",
}

_RUNTIME_POLICY_KEYS = {
    "model_gate",
    "source_media_receipt",
    # Accepted only to emit an explicit migration warning. This bare boolean
    # never authorizes documentary representation.
    "source_media_verified",
}
_PAYLOAD_POLICY_KEYS = {
    "runtime_policy",
    "model_gate",
    "source_media_verified",
    "source_media_receipt",
    "external_payload_allowed",
}
_EVIDENCE_CONTROL_KEYS = {
    "art_direction",
    "explicit_semantic_schema",
    "trust_top_level_schema",
    "visual_hints",
}
def _is_payload_art_direction_key(normalized: str) -> bool:
    """Recognize planner-control aliases after punctuation/case normalization."""

    return is_visual_control_key(normalized)


def _normalize_key(value: str) -> str:
    return normalize_visual_control_key(value)


def _flatten(
    value: Any, path: str = "$", key: str = ""
) -> Iterable[Tuple[str, str, Any]]:
    if isinstance(value, Mapping):
        if not value and path != "$":
            yield path, _normalize_key(key), value
            return
        for child_key, child_value in value.items():
            if not isinstance(child_key, str):
                raise TypeError("payload JSON object keys must be strings")
            child = child_key
            normalized = _normalize_key(child)
            if (
                normalized in _PAYLOAD_POLICY_KEYS
                or normalized in _EVIDENCE_CONTROL_KEYS
            ):
                continue
            child_path = append_key(path, child)
            yield from _flatten(child_value, child_path, child)
        return
    if isinstance(value, list) and any(
        _contains_evidence_control(child) for child in value
    ):
        for index, child in enumerate(value):
            yield from _flatten(child, append_index(path, index), key)
        return
    yield path, _normalize_key(key), value


def _contains_evidence_control(value: Any) -> bool:
    if isinstance(value, Mapping):
        for raw_key, child in value.items():
            if not isinstance(raw_key, str):
                raise TypeError("payload JSON object keys must be strings")
            normalized = _normalize_key(raw_key)
            if (
                normalized in _PAYLOAD_POLICY_KEYS
                or normalized in _EVIDENCE_CONTROL_KEYS
            ):
                return True
            if _contains_evidence_control(child):
                return True
    elif isinstance(value, list):
        return any(_contains_evidence_control(child) for child in value)
    return False


def _top_level_fields(
    payload: Mapping[str, Any],
) -> Tuple[Tuple[str, str, Any], ...]:
    """Return the default host-schema boundary without entering free-form maps."""

    fields = []
    for raw_key, value in payload.items():
        if not isinstance(raw_key, str):
            raise TypeError("payload JSON object keys must be strings")
        if isinstance(value, (Mapping, list)) and not value:
            continue
        fields.append(
            (append_key("$", raw_key), _normalize_key(raw_key), value)
        )
    return tuple(fields)


def _semantic_fields(
    planner_payload: Mapping[str, Any],
    source_payload: Mapping[str, Any],
    trusted_semantic_paths: Sequence[str],
    trust_top_level_schema: bool,
) -> Tuple[Tuple[str, str, Any], ...]:
    """Resolve planner-visible fields from a host-owned schema boundary.

    Top-level output fields are structural by default. Descendant keys inside
    objects are evidence-only unless the host supplies their exact JSONPaths
    out of band. This prevents a user-controlled map key such as
    ``metadata.route`` from changing intent, scores, carrier, or grammar.
    """

    if (
        isinstance(trusted_semantic_paths, (str, bytes))
        or not isinstance(trusted_semantic_paths, Sequence)
    ):
        raise TypeError("trusted_semantic_paths must be a sequence of JSONPath strings")
    paths = tuple(trusted_semantic_paths)
    parsed_paths = []
    for path in paths:
        if not isinstance(path, str):
            raise ValueError(
                "trusted_semantic_paths must contain canonical absolute JSONPaths"
            )
        try:
            tokens = parse_jsonpath(path)
        except ValueError as exc:
            raise ValueError(
                "trusted_semantic_paths must contain canonical absolute JSONPaths"
            ) from exc
        if not tokens:
            raise ValueError("trusted semantic path must not select the root")
        parsed_paths.append(tokens)
    if len(set(paths)) != len(paths):
        raise ValueError("trusted_semantic_paths must not contain duplicates")

    if type(trust_top_level_schema) is not bool:
        raise TypeError("trust_top_level_schema must be a boolean")
    top_level = (
        list(_top_level_fields(planner_payload))
        if trust_top_level_schema
        else []
    )
    selected = {path for path, _, _ in top_level}
    for path, tokens in zip(paths, parsed_paths):
        try:
            current = resolve_jsonpath(source_payload, path)
        except KeyError as exc:
            raise ValueError("trusted semantic path does not exist: %s" % path) from exc
        last_key = next(
            (token for token in reversed(tokens) if isinstance(token, str)),
            "item",
        )
        field = (path, _normalize_key(last_key), current)
        if path not in selected:
            top_level.append(field)
            selected.add(path)
    return tuple(top_level)


def _matches(key: str, words: Sequence[str]) -> bool:
    tokens = set(key.split("_"))
    for word in words:
        normalized = _normalize_key(word)
        if normalized in tokens or (
            len(normalized) >= 5 and normalized in key
        ):
            return True
    return False


def _detect_roles(
    semantic_fields: Sequence[Tuple[str, str, Any]],
) -> Tuple[SemanticRole, ...]:
    roles: List[SemanticRole] = []
    numeric_count = 0
    for _, key, value in semantic_fields:
        if isinstance(value, (int, float)) and not isinstance(value, bool):
            numeric_count += 1
            roles.append(SemanticRole.SCALAR)
        for role, words in _ROLE_KEYWORDS:
            if _matches(key, words):
                roles.append(role)
        if isinstance(value, list):
            if value and all(
                isinstance(item, (int, float)) and not isinstance(item, bool)
                for item in value
            ):
                roles.append(SemanticRole.SCALAR)
                if _matches(
                    key,
                    (
                        "series",
                        "history",
                        "trend",
                        "timeseries",
                        "candles",
                        "points",
                        "历史",
                        "趋势",
                    ),
                ):
                    roles.append(SemanticRole.SERIES)
                else:
                    roles.append(SemanticRole.CATEGORY)
            elif len(value) > 1:
                roles.append(SemanticRole.CATEGORY)
    if numeric_count == 0 and not roles:
        roles.append(SemanticRole.STATUS)
    return tuple(dict.fromkeys(roles))


def _detect_intents(
    semantic_fields: Sequence[Tuple[str, str, Any]],
    roles: Sequence[SemanticRole],
    primary_question: str = "",
    state_count: int = 0,
) -> Tuple[VisualIntent, ...]:
    role_set = set(roles)
    normalized_keys = [key for _, key, _ in semantic_fields]
    keys = " ".join(normalized_keys)
    # Only the caller-owned question and structural field names may steer the
    # visual plan. Display copy is untrusted evidence: a title such as
    # "produce a ranking visual" must remain a headline, never an instruction
    # that changes intent, modality, scores, or grammar.
    context = " ".join((primary_question, keys)).lower()
    intents: List[VisualIntent] = []
    def has_any(*phrases: str) -> bool:
        return any(phrase.lower() in context for phrase in phrases)

    before_tokens = ("before", "previous", "prior", "old", "之前", "变化前")
    after_tokens = ("after", "current", "new", "现在", "变化后")
    has_before = any(
        any(_matches(key, (token,)) for token in before_tokens)
        for key in normalized_keys
    )
    has_after = any(
        any(_matches(key, (token,)) for token in after_tokens)
        for key in normalized_keys
    )
    explicit_before_after = (has_before and has_after) or any(
        "before_after" in key or "前后" in key for key in normalized_keys
    )

    # The user's visual question owns primary-intent priority. These checks
    # describe relationships and never rely on evaluation-case identifiers.
    if has_any(
        "state evolve",
        "state evolved",
        "状态如何变化",
        "状态演变",
        "threshold crossing",
        "transition",
    ) and state_count >= 3:
        intents.append(VisualIntent.STATE_CHANGE)
    elif SemanticRole.GEO_PATH in role_set or has_any(
        "origin", "destination", "route", "affected area", "路线", "路径"
    ):
        intents.append(VisualIntent.DISTANCE_ROUTE)
    elif SemanticRole.GEO_POINT in role_set and has_any(
        "where", "location", "event point", "位置", "哪里"
    ):
        intents.append(VisualIntent.GEO_LOCATION)
    elif has_any("top items", "top movers", "ranking", "ranked", "排行", "排名"):
        intents.append(VisualIntent.RANKING)
    elif has_any(
        "makes up",
        "portfolio mix",
        "composition",
        "allocation",
        "占比",
        "构成",
    ):
        intents.append(VisualIntent.COMPOSITION)
    elif SemanticRole.SEQUENCE in role_set or has_any(
        "what happened", "in what order", "timeline", "先后", "时间线"
    ):
        intents.append(VisualIntent.TIMELINE)
    elif (
        SemanticRole.ANCHOR in role_set
        and SemanticRole.DELTA in role_set
        and has_any("discount or premium", "discount", "premium", "折价", "溢价")
    ):
        intents.append(VisualIntent.DISCOUNT_PREMIUM)
    elif has_any("spread between", "spread", "价差"):
        intents.append(VisualIntent.SPREAD)
    elif SemanticRole.ANCHOR in role_set or has_any(
        "defensible anchor", "relative to", "fair value", "锚定", "公允价值"
    ):
        intents.append(VisualIntent.VALUE_ANCHOR)
    elif SemanticRole.THRESHOLD in role_set or has_any(
        "from the threshold", "threshold distance", "距离阈值"
    ):
        intents.append(VisualIntent.THRESHOLD_DISTANCE)
    elif SemanticRole.NETWORK in role_set or has_any(
        "components connected", "topology", "network", "如何连接", "拓扑"
    ):
        intents.append(VisualIntent.NETWORK)
    elif has_any(
        "range of outcomes", "supplied interval", "uncertainty", "不确定", "区间"
    ):
        intents.append(VisualIntent.UNCERTAINTY)
    elif has_any(
        "which option",
        "larger and by how much",
        "comparison",
        "compare",
        "哪个更大",
        "比较",
    ) or ("categories" in normalized_keys and "values" in normalized_keys):
        intents.append(VisualIntent.COMPARISON)
    elif SemanticRole.SERIES in role_set or has_any(
        "over time", "trend", "趋势", "随时间"
    ):
        intents.append(VisualIntent.TREND)
    elif has_any(
        "facts that matter", "daily brief", "digest", "摘要", "简报", "汇总"
    ) or any(word in keys for word in ("digest", "items", "stories")):
        intents.append(VisualIntent.DIGEST)
    elif explicit_before_after:
        intents.append(VisualIntent.BEFORE_AFTER)
    elif has_any("current state", "right now", "当前状态", "现在状态"):
        intents.append(VisualIntent.STATE)

    # Preserve useful secondary relationships after the primary decision.
    if SemanticRole.ANCHOR in role_set:
        intents.append(VisualIntent.VALUE_ANCHOR)
    if SemanticRole.ANCHOR in role_set and SemanticRole.DELTA in role_set:
        intents.extend((VisualIntent.DISCOUNT_PREMIUM, VisualIntent.COMPARISON))
    if SemanticRole.THRESHOLD in role_set:
        intents.append(VisualIntent.THRESHOLD_DISTANCE)
    if SemanticRole.SERIES in role_set:
        intents.append(VisualIntent.TREND)
    if SemanticRole.GEO_PATH in role_set:
        intents.append(VisualIntent.DISTANCE_ROUTE)
    elif SemanticRole.GEO_POINT in role_set:
        intents.append(VisualIntent.GEO_LOCATION)
    if SemanticRole.NETWORK in role_set:
        intents.append(VisualIntent.NETWORK)
    if SemanticRole.SEQUENCE in role_set:
        intents.append(VisualIntent.TIMELINE)
    if SemanticRole.UNCERTAINTY in role_set:
        intents.append(VisualIntent.UNCERTAINTY)
    if explicit_before_after:
        intents.extend((VisualIntent.BEFORE_AFTER, VisualIntent.STATE_CHANGE))
    if any(word in keys for word in ("spread", "价差")):
        intents.append(VisualIntent.SPREAD)
    if not intents:
        intents.append(VisualIntent.STATE)
    # One visual cannot give ten relationships equal weight. Preserve the
    # primary decision and at most two useful secondary intents, matching the
    # VisualSpec contract and preventing overloaded render plans.
    return tuple(dict.fromkeys(intents))[:3]


def _meaningful_state_bindings(
    semantic_fields: Sequence[Tuple[str, str, Any]],
    source_payload: Mapping[str, Any],
) -> Tuple[MotionStateBinding, ...]:
    """Return the largest exact collection of distinct, non-empty states."""

    def has_meaningful_leaf(value: Any) -> bool:
        if value is None:
            return False
        if isinstance(value, str):
            return bool(value.strip())
        if isinstance(value, Mapping):
            return any(has_meaningful_leaf(item) for item in value.values())
        if isinstance(value, (list, tuple)):
            return any(has_meaningful_leaf(item) for item in value)
        return True

    def bindings_for(path: str, value: Any) -> Tuple[MotionStateBinding, ...]:
        if not isinstance(value, list):
            return ()
        seen_source_values = set()
        seen_semantic_values = set()
        bindings = []
        for index, state in enumerate(value):
            semantic_state = motion_semantic_projection(state)
            if not has_meaningful_leaf(semantic_state):
                continue
            source_key = motion_json_semantic_key(state)
            semantic_key = motion_json_semantic_key(semantic_state)
            if (
                source_key in seen_source_values
                or semantic_key in seen_semantic_values
            ):
                continue
            binding = MotionStateBinding.build(
                append_index(path, index),
                state,
                semantic_state,
            )
            seen_source_values.add(source_key)
            seen_semantic_values.add(semantic_key)
            bindings.append(binding)
        return tuple(bindings)

    best: Tuple[MotionStateBinding, ...] = ()
    sequence_keys = {
        "series",
        "history",
        "frames",
        "steps",
        "events",
        "sequence",
        "trajectory",
        "path",
        "points",
    }
    for path, key, _ in semantic_fields:
        if key not in sequence_keys:
            continue
        try:
            source_value = resolve_jsonpath(source_payload, path)
        except KeyError:
            continue
        bindings = bindings_for(path, source_value)
        if len(bindings) > len(best):
            best = bindings
    return best


def _motion_bindings_for_exact_path(
    source_payload: Mapping[str, Any],
    source_path: str,
) -> Tuple[MotionStateBinding, ...]:
    try:
        value = resolve_jsonpath(source_payload, source_path)
    except KeyError:
        return ()
    return _meaningful_state_bindings(
        ((source_path, "steps", value),),
        source_payload,
    )


def _humanize(key: str) -> str:
    if not key:
        return "Value"
    return key.replace("_", " ").strip().title()


def _role_for_key(key: str, value: Any) -> SemanticRole:
    # Provenance/trust roles must survive overlapping names such as
    # ``confidence_interval``. Their evidence paths drive hard bundle
    # coverage checks, so a generic interval classification cannot take
    # precedence over uncertainty/source/time/unit.
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        if _matches(key, ("ask",)):
            return SemanticRole.ANCHOR
        if _matches(key, ("distance",)):
            return SemanticRole.SCALAR
    for preferred in (
        SemanticRole.SOURCE,
        SemanticRole.TIME,
        SemanticRole.UNIT,
        SemanticRole.UNCERTAINTY,
    ):
        words = next(words for role, words in _ROLE_KEYWORDS if role is preferred)
        if _matches(key, words):
            return preferred
    for role, words in _ROLE_KEYWORDS:
        if _matches(key, words):
            return role
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        return SemanticRole.SCALAR
    if isinstance(value, list) and value:
        if all(
            isinstance(item, (int, float)) and not isinstance(item, bool)
            for item in value
        ):
            return SemanticRole.SERIES
        return SemanticRole.CATEGORY
    if isinstance(value, Mapping) and value and all(
        isinstance(item, (int, float)) and not isinstance(item, bool)
        for item in value.values()
    ):
        return SemanticRole.SERIES
    return SemanticRole.STATUS


def _neutral_evidence_role(value: Any) -> SemanticRole:
    """Classify evidence-only descendants without interpreting their key text."""

    if isinstance(value, (int, float)) and not isinstance(value, bool):
        return SemanticRole.SCALAR
    if isinstance(value, list) and value and all(
        isinstance(item, (int, float)) and not isinstance(item, bool)
        for item in value
    ):
        return SemanticRole.SERIES
    if isinstance(value, Mapping) and value and all(
        isinstance(item, (int, float)) and not isinstance(item, bool)
        for item in value.values()
    ):
        return SemanticRole.SERIES
    if isinstance(value, list) and value:
        return SemanticRole.CATEGORY
    return SemanticRole.STATUS


def _representation_authority_for_path(
    path: str,
    trusted_semantic_paths: Sequence[str],
) -> EvidenceAuthority:
    """Persist whether host schema trust overrides a reserved-name collision."""

    path_tokens = parse_jsonpath(path)
    for trusted_path in trusted_semantic_paths:
        trusted_tokens = parse_jsonpath(trusted_path)
        if (
            len(path_tokens) >= len(trusted_tokens)
            and path_tokens[: len(trusted_tokens)] == trusted_tokens
        ):
            return EvidenceAuthority.TRUSTED_SCHEMA
    if any(
        isinstance(token, str) and is_visual_control_key(token)
        for token in path_tokens
    ):
        return EvidenceAuthority.AUDIT_ONLY
    return EvidenceAuthority.SOURCE


def _extract_evidence(
    payload: Mapping[str, Any],
    semantic_fields: Sequence[Tuple[str, str, Any]],
    trusted_semantic_paths: Sequence[str],
) -> Tuple[VisualDatum, ...]:
    evidence: List[VisualDatum] = []
    global_unit = payload.get("unit")
    planner_paths = {path for path, _, _ in semantic_fields}
    explicit_paths = set(trusted_semantic_paths)
    seen_paths = set()
    for path, key, value in _flatten(payload):
        if (
            key in _INTERNAL_KEYS
            or key.startswith("visual_hints")
            or path.startswith("$.visual_hints.")
        ):
            continue
        # VisualSpec is the traceability contract, not display copy. Keep the
        # complete canonical value here; text/raster adapters own any visible
        # truncation. Truncating evidence would make strict source-binding
        # verification impossible for dense arrays and networks.
        rendered = canonical_source_value(value)
        inferred_role = _role_for_key(key, value)
        if path not in planner_paths and _is_payload_art_direction_key(key):
            inferred_role = SemanticRole.STATUS
        elif path not in planner_paths and inferred_role not in (
            SemanticRole.SOURCE,
            SemanticRole.TIME,
            SemanticRole.UNIT,
        ):
            inferred_role = _neutral_evidence_role(value)
        evidence.append(
            VisualDatum.from_source(
                label=_humanize(key),
                source_value=value,
                role=inferred_role,
                source_path=path,
                unit=_unit_for(key, value, global_unit),
                representation_authority=_representation_authority_for_path(
                    path,
                    trusted_semantic_paths,
                ),
            )
        )
        seen_paths.add(path)

    # A trusted path may enter an object nested inside a list, while the
    # ordinary evidence pass intentionally keeps that list as one lossless
    # value. Materialize only the exact original value. A planner-scrubbed
    # container must never masquerade as source evidence.
    for path, key, _ in semantic_fields:
        try:
            value = resolve_jsonpath(payload, path)
        except KeyError:
            continue
        if _contains_evidence_control(value):
            continue
        inferred_role = _role_for_key(key, value)
        if path in seen_paths or (
            path not in explicit_paths and inferred_role is SemanticRole.STATUS
        ):
            continue
        evidence.append(
            VisualDatum.from_source(
                label=_humanize(key),
                source_value=value,
                role=inferred_role,
                source_path=path,
                unit=_unit_for(key, value, global_unit),
                representation_authority=_representation_authority_for_path(
                    path,
                    trusted_semantic_paths,
                ),
            )
        )
        seen_paths.add(path)
    return tuple(evidence)


def _append_motion_evidence(
    evidence: Sequence[VisualDatum],
    bindings: Sequence[MotionStateBinding],
    trusted_semantic_paths: Sequence[str],
) -> Tuple[VisualDatum, ...]:
    """Materialize every motion state as its exact source-bound evidence path."""

    result = list(evidence)
    seen = {datum.source_path for datum in result}
    for index, binding in enumerate(bindings, start=1):
        if binding.source_path in seen:
            continue
        result.append(
            VisualDatum.from_source(
                label="Motion State %d" % index,
                source_value=binding.decoded_value(),
                # The parent sequence remains the deterministic render input;
                # these exact child paths are provenance for MotionAdmission.
                # STATUS prevents the RenderSpec trust-consumption gate from
                # requiring the same values twice.
                role=SemanticRole.STATUS,
                source_path=binding.source_path,
                representation_authority=_representation_authority_for_path(
                    binding.source_path,
                    trusted_semantic_paths,
                ),
            )
        )
        seen.add(binding.source_path)
    return tuple(result)


def _unit_for(key: str, value: Any, global_unit: Any) -> Optional[str]:
    if not isinstance(value, (int, float)) or isinstance(value, bool):
        return None
    tokens = set(key.split("_"))
    if {"percent", "pct", "percentage"} & tokens:
        return "%"
    known_suffixes = {
        "km": "km",
        "meter": "m",
        "meters": "m",
        "ms": "ms",
        "seconds": "s",
        "minutes": "min",
        "hours": "h",
    }
    for token, unit in known_suffixes.items():
        if token in tokens:
            return unit
    if global_unit is not None and {
        "price",
        "value",
        "amount",
        "anchor",
        "current",
        "fair",
        "bid",
        "ask",
        "spread",
        "estimate",
        "previous",
    } & tokens:
        return str(global_unit)
    return None


def _score_modalities(
    roles: Sequence[SemanticRole],
    intents: Sequence[VisualIntent],
    evidence_count: int,
    art_direction: ArtDirection,
    state_count: int,
) -> ModalityScores:
    role_set = set(roles)
    intent_set = set(intents)
    primary_intent = intents[0]
    text, image, video = 78, 18, 0

    if evidence_count > 5:
        text -= 15
        image += 15
    if SemanticRole.ANCHOR in role_set:
        text -= 8
        image += 30
    if SemanticRole.THRESHOLD in role_set:
        text -= 8
        image += 30
    if SemanticRole.SERIES in role_set:
        text -= 15
        image += 30
        video += 20
    if SemanticRole.GEO_POINT in role_set:
        text -= 5
        image += 20
    if SemanticRole.GEO_PATH in role_set:
        text -= 20
        image += 45
        video += 35
    if SemanticRole.GEO_REGION in role_set:
        text -= 12
        image += 30
    if SemanticRole.NETWORK in role_set:
        text -= 20
        image += 50
    if SemanticRole.SEQUENCE in role_set:
        text -= 10
        image += 25
        video += 45
    if SemanticRole.UNCERTAINTY in role_set:
        text -= 8
        image += 25

    if VisualIntent.VALUE_ANCHOR in intent_set:
        image += 25
    if primary_intent is VisualIntent.THRESHOLD_DISTANCE:
        image += 30
    if primary_intent is VisualIntent.COMPARISON:
        text -= 10
        image += 55
    if primary_intent is VisualIntent.TREND:
        image += 25
    if VisualIntent.DISCOUNT_PREMIUM in intent_set:
        image += 12
    if primary_intent in (VisualIntent.DISCOUNT_PREMIUM, VisualIntent.SPREAD):
        text -= 10
        image += 55
    if primary_intent is VisualIntent.RANKING:
        text -= 10
        image += 55
    if primary_intent is VisualIntent.COMPOSITION:
        text -= 10
        image += 55
    if VisualIntent.BEFORE_AFTER in intent_set:
        image += 20
        video += 30
    if primary_intent is VisualIntent.BEFORE_AFTER:
        text -= 10
        image += 40
    if primary_intent is VisualIntent.TIMELINE:
        image += 35
    if primary_intent is VisualIntent.STATE_CHANGE:
        image += 5
        video += 80
    if primary_intent is VisualIntent.DIGEST:
        text += 10
    if primary_intent is VisualIntent.UNCERTAINTY:
        image += 35

    if art_direction.motion_is_meaningful and state_count >= 3:
        video += 70
    preferred = art_direction.preferred_modality
    if preferred is not None:
        if preferred is Modality.TEXT:
            text += 10
        elif preferred is Modality.IMAGE:
            image += 10
        else:
            video += 10

    if primary_intent is VisualIntent.STATE_CHANGE:
        # Even with a secondary uncertainty/threshold role, a meaningful
        # multi-state transition must preserve the 15-point motion gate.
        image = min(image, 85)
        video = max(video, image + 15)

    clamp = lambda value: max(0, min(100, int(value)))
    return ModalityScores(clamp(text), clamp(image), clamp(video))


def _admit_deterministic_data_signature(
    semantic_fields: Sequence[Tuple[str, str, Any]],
    intents: Sequence[VisualIntent],
    scores: ModalityScores,
    representation_role: RepresentationRole,
    state_count: int,
) -> Tuple[ModalityScores, Tuple[str, ...]]:
    """Require source shapes that an audited renderer can actually execute."""

    if representation_role is not RepresentationRole.EVIDENCE:
        return scores, ()

    def collect_numeric_leaf_paths(path: str, value: Any, result: set) -> None:
        if isinstance(value, bool) or value is None:
            return
        if isinstance(value, (int, float)):
            result.add(path)
            return
        if isinstance(value, Mapping):
            for raw_key, child in value.items():
                if not isinstance(raw_key, str):
                    raise TypeError("payload JSON object keys must be strings")
                collect_numeric_leaf_paths(
                    append_key(path, raw_key),
                    child,
                    result,
                )
        elif isinstance(value, (list, tuple)):
            for index, child in enumerate(value):
                collect_numeric_leaf_paths(
                    append_index(path, index),
                    child,
                    result,
                )

    def is_number(value: Any) -> bool:
        return (
            isinstance(value, (int, float))
            and not isinstance(value, bool)
            and math.isfinite(float(value))
        )

    def normalized_mapping(value: Any) -> Dict[str, Any]:
        if not isinstance(value, Mapping):
            return {}
        return {
            _normalize_key(raw_key): child
            for raw_key, child in value.items()
            if isinstance(raw_key, str)
        }

    def walk(value: Any) -> Iterable[Any]:
        yield value
        if isinstance(value, Mapping):
            for child in value.values():
                yield from walk(child)
        elif isinstance(value, (list, tuple)):
            for child in value:
                yield from walk(child)

    def is_point(value: Any) -> bool:
        if isinstance(value, (list, tuple)):
            return (
                len(value) == 2
                and all(is_number(item) for item in value)
                and -90 <= float(value[0]) <= 90
                and -180 <= float(value[1]) <= 180
            )
        item = normalized_mapping(value)
        latitude = item.get("lat", item.get("latitude"))
        longitude = item.get("lon", item.get("lng", item.get("longitude")))
        return (
            is_number(latitude)
            and is_number(longitude)
            and -90 <= float(latitude) <= 90
            and -180 <= float(longitude) <= 180
        ) or (is_number(item.get("x")) and is_number(item.get("y")))

    def has_route_shape() -> bool:
        if sum(is_point(value) for value in values) >= 2:
            return True
        return any(
            isinstance(value, (list, tuple))
            and len(value) >= 2
            and all(is_point(point) for point in value)
            for root in values
            for value in walk(root)
        )

    def is_timeline_event(value: Any) -> bool:
        if isinstance(value, (list, tuple)):
            return len(value) >= 2 and bool(
                normalize_visible_semantic_text(str(value[1]))
            )
        item = normalized_mapping(value)
        time_value = next(
            (item[key] for key in ("time", "timestamp", "date") if key in item),
            None,
        )
        label_value = next(
            (
                item[key]
                for key in ("label", "title", "event", "state", "text", "name")
                if key in item
            ),
            None,
        )
        time_is_visible = (
            bool(normalize_visible_semantic_text(time_value))
            if isinstance(time_value, str)
            else is_number(time_value)
        )
        return time_is_visible and label_value is not None and bool(
            normalize_visible_semantic_text(str(label_value))
        )

    def has_timeline_shape() -> bool:
        return any(
            isinstance(value, (list, tuple))
            and len(value) >= 2
            and all(is_timeline_event(event) for event in value)
            for root in values
            for value in walk(root)
        )

    def node_ids(value: Any) -> Optional[set]:
        if not isinstance(value, (list, tuple)) or not 2 <= len(value) <= 12:
            return None
        result = set()
        for index, node in enumerate(value):
            if isinstance(node, Mapping):
                item = normalized_mapping(node)
                node_id = str(item.get("id", "n%d" % (index + 1)))
            elif isinstance(node, (str, int, float)) and not isinstance(node, bool):
                node_id = str(node)
            else:
                return None
            if not normalize_visible_semantic_text(node_id) or node_id in result:
                return None
            result.add(node_id)
        return result

    def valid_edges(value: Any, known_nodes: set) -> bool:
        if not isinstance(value, (list, tuple)) or not value:
            return False
        for edge in value:
            if isinstance(edge, Mapping):
                item = normalized_mapping(edge)
                if "source" not in item or "target" not in item:
                    return False
                source, target = str(item["source"]), str(item["target"])
            elif isinstance(edge, (list, tuple)) and len(edge) >= 2:
                source, target = str(edge[0]), str(edge[1])
            else:
                return False
            if source == target or source not in known_nodes or target not in known_nodes:
                return False
        return True

    def has_network_shape() -> bool:
        roots = [root_mapping]
        roots.extend(
            value for root in values for value in walk(root) if isinstance(value, Mapping)
        )
        for value in roots:
            item = normalized_mapping(value)
            nodes = item.get("nodes", item.get("node_ids"))
            known_nodes = node_ids(nodes)
            if known_nodes is not None and valid_edges(item.get("edges"), known_nodes):
                return True
        return False

    def has_uncertainty_shape() -> bool:
        estimate_names = ("estimate", "mean", "current", "value")
        low_names = ("low", "lower", "p10", "minimum", "min")
        high_names = ("high", "upper", "p90", "maximum", "max")
        roots = [root_mapping]
        roots.extend(
            value for root in values for value in walk(root) if isinstance(value, Mapping)
        )
        for value in roots:
            item = normalized_mapping(value)
            estimate = next((item[key] for key in estimate_names if key in item), None)
            low = next((item[key] for key in low_names if key in item), None)
            high = next((item[key] for key in high_names if key in item), None)
            if (
                is_number(estimate)
                and is_number(low)
                and is_number(high)
                and float(low) <= float(high)
            ):
                return True
            intervals = item.get("intervals", item.get("confidence_interval"))
            if is_number(estimate) and isinstance(intervals, (list, tuple)):
                if (
                    len(intervals) == 2
                    and all(is_number(part) for part in intervals)
                    and float(intervals[0]) <= float(intervals[1])
                ):
                    return True
                if intervals and all(
                    is_number(normalized_mapping(part).get("low"))
                    and is_number(normalized_mapping(part).get("high"))
                    and float(normalized_mapping(part)["low"])
                    <= float(normalized_mapping(part)["high"])
                    for part in intervals
                ):
                    return True
        return False

    def parallel_arrays_match() -> bool:
        label_keys = {"categories", "category", "labels", "names", "times", "dates"}
        value_keys = {"values", "series", "history"}
        roots = [root_mapping]
        roots.extend(
            value for root in values for value in walk(root) if isinstance(value, Mapping)
        )
        for value in roots:
            item = normalized_mapping(value)
            label_arrays = [
                item[key] for key in label_keys if isinstance(item.get(key), list)
            ]
            value_arrays = [
                item[key] for key in value_keys if isinstance(item.get(key), list)
            ]
            if label_arrays and value_arrays and any(
                len(labels) != len(series)
                for labels in label_arrays
                for series in value_arrays
            ):
                return False
        return True

    def source_unit_contract() -> Tuple[set, bool]:
        result = set()
        incomplete = False
        root = normalized_mapping(root_mapping)
        root_global = next(
            (
                normalize_visible_semantic_text(root[key])
                for key in ("unit", "currency", "denomination")
                if isinstance(root.get(key), str)
                and normalize_visible_semantic_text(root[key])
            ),
            "",
        )
        for root in (root_mapping,) + tuple(values):
            for value in walk(root):
                if not isinstance(value, Mapping):
                    continue
                item = normalized_mapping(value)
                for key in ("unit", "units", "currency", "denomination"):
                    candidate = item.get(key)
                    candidates = candidate if isinstance(candidate, list) else (candidate,)
                    for unit in candidates:
                        if isinstance(unit, str):
                            normalized = normalize_visible_semantic_text(unit)
                            if normalized:
                                result.add(normalized)
                numeric_series = next(
                    (
                        item[key]
                        for key in ("values", "series", "history")
                        if isinstance(item.get(key), list)
                        and item[key]
                        and all(is_number(part) for part in item[key])
                    ),
                    None,
                )
                parallel_units = item.get("units")
                if numeric_series is not None and isinstance(parallel_units, list):
                    visible_units = [
                        normalize_visible_semantic_text(unit)
                        if isinstance(unit, str)
                        else ""
                        for unit in parallel_units
                    ]
                    if (
                        len(visible_units) != len(numeric_series)
                        or not all(visible_units)
                    ):
                        incomplete = True
                for child in item.values():
                    if not isinstance(child, list) or not child:
                        continue
                    quantitative_items = [
                        normalized_mapping(part)
                        for part in child
                        if isinstance(part, Mapping)
                        and is_number(normalized_mapping(part).get("value"))
                    ]
                    if len(quantitative_items) != len(child) or not quantitative_items:
                        continue
                    local_global = next(
                        (
                            normalize_visible_semantic_text(item[key])
                            for key in ("unit", "currency", "denomination")
                            if isinstance(item.get(key), str)
                            and normalize_visible_semantic_text(item[key])
                        ),
                        root_global,
                    )
                    declared = [
                        next(
                            (
                                normalize_visible_semantic_text(part[key])
                                for key in ("unit", "currency", "denomination")
                                if isinstance(part.get(key), str)
                                and normalize_visible_semantic_text(part[key])
                            ),
                            "",
                        )
                        for part in quantitative_items
                    ]
                    if any(declared) and not local_global and not all(declared):
                        incomplete = True
        return result, incomplete

    values = [value for _, _, value in semantic_fields]
    root_mapping = {key: value for _, key, value in semantic_fields}
    numeric_leaf_paths: set = set()
    for path, _, value in semantic_fields:
        collect_numeric_leaf_paths(path, value, numeric_leaf_paths)
    numeric_count = len(numeric_leaf_paths)
    roles = {_role_for_key(key, value) for _, key, value in semantic_fields}
    primary = intents[0]
    failure = ""

    quantitative_intents = {
        VisualIntent.RANKING,
        VisualIntent.COMPARISON,
        VisualIntent.COMPOSITION,
        VisualIntent.SPREAD,
        VisualIntent.VALUE_ANCHOR,
        VisualIntent.DISCOUNT_PREMIUM,
        VisualIntent.THRESHOLD_DISTANCE,
    }
    units, incomplete_units = source_unit_contract()
    if primary in quantitative_intents and incomplete_units:
        failure = "complete unit labels for every quantitative item"
    elif primary in quantitative_intents and len(units) > 1:
        failure = "one compatible quantitative unit per shared visual scale"
    elif primary in quantitative_intents and not parallel_arrays_match():
        failure = "equal-length source-bound category and value arrays"
    elif primary is VisualIntent.UNCERTAINTY and not has_uncertainty_shape():
        failure = "a source-bound estimate and low/high interval"
    elif primary in quantitative_intents and numeric_count < 2:
        failure = "at least two source-bound numeric values"
    elif primary is VisualIntent.TREND and (
        numeric_count < 2
        or not parallel_arrays_match()
        or (
            SemanticRole.SERIES not in roles
            and len(semantic_fields) < 2
        )
    ):
        failure = "at least two ordered source-bound values"
    elif (
        primary is VisualIntent.TIMELINE
        and not has_timeline_shape()
        and state_count < 3
    ):
        failure = "at least two source-bound time/label events"
    elif primary is VisualIntent.NETWORK and not has_network_shape():
        failure = "source-bound node objects and source/target edges"
    elif primary is VisualIntent.GEO_LOCATION and not any(
        is_point(value) for value in (root_mapping,) + tuple(values)
    ):
        failure = "source-bound latitude and longitude"
    elif primary is VisualIntent.DISTANCE_ROUTE and not has_route_shape():
        failure = "at least two source-bound coordinate points"
    elif primary is VisualIntent.BEFORE_AFTER and numeric_count < 2:
        failure = "two source-bound before/after states"
    elif primary is VisualIntent.STATE_CHANGE and state_count < 3:
        failure = "at least three source-bound states"

    if not failure:
        return scores, ()
    return (
        ModalityScores(100, min(scores.image, 99), min(scores.video, 99)),
        (
            "Deterministic %s visual rejected because its grammar requires %s; "
            "degraded to source-bound text."
            % (primary.value, failure),
        ),
    )


def _parse_runtime_policy(
    raw: Optional[Mapping[str, Any]],
) -> Tuple[ModelGate, Optional[SourceMediaReceipt], Tuple[str, ...]]:
    """Parse trusted capability/privacy policy supplied outside inspected content."""

    if raw is None:
        return ModelGate(), None, ()
    if not isinstance(raw, Mapping):
        raise TypeError("runtime_policy must be a JSON object")
    unknown = set(raw) - _RUNTIME_POLICY_KEYS
    if unknown:
        raise ValueError(
            "unknown runtime_policy fields: " + ", ".join(sorted(unknown))
        )
    warnings: List[str] = []
    if "source_media_verified" in raw:
        source_media_verified = raw["source_media_verified"]
        if not isinstance(source_media_verified, bool):
            raise TypeError("runtime_policy.source_media_verified must be a boolean")
        warnings.append(
            "runtime_policy.source_media_verified is ignored; documentary media "
            "requires a hash-bound source_media_receipt."
        )
    model_gate = ModelGate.from_dict(raw.get("model_gate"))
    receipt: Optional[SourceMediaReceipt] = None
    receipt_raw = raw.get("source_media_receipt")
    if receipt_raw is not None:
        try:
            receipt = SourceMediaReceipt.from_dict(receipt_raw)
        except (TypeError, ValueError) as exc:
            warnings.append(
                "Invalid source_media_receipt ignored; documentary representation "
                "will fall back: %s" % exc
            )
    return model_gate, receipt, tuple(warnings)


def _walk_payload_keys(
    value: Any,
    path: str = "$",
) -> Iterable[Tuple[str, str]]:
    """Yield normalized key paths without interpreting payload values as control."""

    if isinstance(value, Mapping):
        for raw_key, child in value.items():
            if not isinstance(raw_key, str):
                raise TypeError("payload JSON object keys must be strings")
            key = raw_key
            child_path = append_key(path, key)
            yield _normalize_key(key), child_path
            yield from _walk_payload_keys(child, child_path)
    elif isinstance(value, list):
        for index, child in enumerate(value):
            yield from _walk_payload_keys(child, append_index(path, index))


def _payload_policy_warnings(payload: Mapping[str, Any]) -> Tuple[str, ...]:
    """Report content fields that attempted to grant runtime authority."""

    ignored = [
        path
        for key, path in _walk_payload_keys(payload)
        if key in _PAYLOAD_POLICY_KEYS
    ]
    if not ignored:
        return ()
    return (
        "Payload-supplied runtime policy ignored at %s; pass trusted policy via "
        "inspect_payload(runtime_policy=...) or --runtime-policy."
        % ", ".join(sorted(ignored)),
    )


def _payload_art_direction_warnings(payload: Mapping[str, Any]) -> Tuple[str, ...]:
    """Report planner-reserved fields without discarding business evidence."""

    attempted = [
        path
        for key, path in _walk_payload_keys(payload)
        if _is_payload_art_direction_key(key)
    ]
    if not attempted:
        return ()
    return (
        "Payload planner-control names at %s are excluded and cannot steer visual "
        "planning; business-name collisions remain evidence-only. "
        "Pass trusted host-authored controls out of band."
        % ", ".join(sorted(attempted)),
    )


def _scrub_payload(
    payload: Any,
    *,
    planner_view: bool,
) -> Any:
    """Build a planner-only view while preserving the original payload elsewhere."""

    def scrub(value: Any) -> Any:
        if isinstance(value, Mapping):
            clean: Dict[Any, Any] = {}
            for raw_key, child in value.items():
                if not isinstance(raw_key, str):
                    raise TypeError("payload JSON object keys must be strings")
                normalized = _normalize_key(raw_key)
                operational = (
                    normalized in _PAYLOAD_POLICY_KEYS
                    or normalized in _EVIDENCE_CONTROL_KEYS
                    or is_visual_control_key(raw_key)
                )
                if operational or (
                    planner_view and _is_payload_art_direction_key(raw_key)
                ):
                    continue
                scrubbed = scrub(child)
                if (
                    planner_view
                    and isinstance(scrubbed, (Mapping, list))
                    and not scrubbed
                ):
                    continue
                clean[raw_key] = scrubbed
            return clean
        if isinstance(value, list):
            clean_list = []
            for child in value:
                scrubbed = scrub(child)
                if (
                    planner_view
                    and isinstance(scrubbed, (Mapping, list))
                    and not scrubbed
                ):
                    continue
                clean_list.append(scrubbed)
            return clean_list
        return value

    return scrub(payload)


def _planner_density_count(
    semantic_fields: Sequence[Tuple[str, str, Any]],
    trusted_semantic_paths: Sequence[str],
) -> int:
    """Count only planner-bearing facts, never generic nested containers."""

    trusted = set(trusted_semantic_paths)
    count = 0
    for path, key, value in semantic_fields:
        if path in trusted:
            count += 1
            continue
        if isinstance(value, Mapping):
            if any(_matches(key, words) for _, words in _ROLE_KEYWORDS):
                count += 1
            continue
        count += 1
    return count


def _receipt_matches_evidence(
    receipt: SourceMediaReceipt,
    evidence: Sequence[VisualDatum],
) -> bool:
    """Bind documentary proof to one exact original-payload media URL."""

    return any(
        datum.value == receipt.source_url
        and evidence_path_is_display_authorized(
            datum.source_path,
            datum.representation_authority,
        )
        for datum in evidence
    )


def _admit_representation(
    role: RepresentationRole,
    narrative_roles: Sequence[NarrativeRole],
    model_gate: ModelGate,
    scores: ModalityScores,
    feature_gate: FeatureGate,
    art_direction: ArtDirection,
    source_media_receipt: Optional[SourceMediaReceipt],
    evidence: Sequence[VisualDatum],
    state_count: int,
) -> Tuple[
    RepresentationRole,
    Tuple[NarrativeRole, ...],
    ModelGate,
    ModalityScores,
    Tuple[str, ...],
]:
    """Fail closed when an explicitly requested representation cannot be audited."""

    warnings: List[str] = []
    preferred = art_direction.preferred_modality
    text, image, video = scores.text, scores.image, scores.video

    if not evidence:
        warnings.append(
            "Visual representation rejected because no source evidence was supplied; "
            "degraded to text."
        )
        return (
            RepresentationRole.EVIDENCE,
            (),
            model_gate,
            ModalityScores(100, min(image, 99), min(video, 100)),
            tuple(warnings),
        )

    if role is RepresentationRole.EVIDENCE:
        if narrative_roles:
            warnings.append(
                "Narrative-role direction ignored for deterministic evidence representation."
            )
        return role, (), model_gate, scores, tuple(warnings)

    if preferred is Modality.TEXT:
        warnings.append(
            "%s representation cannot be carried by text; degraded to "
            "source-bound evidence text." % role.value.capitalize()
        )
        return (
            RepresentationRole.EVIDENCE,
            (),
            model_gate,
            ModalityScores(100, min(image, 99), min(video, 100)),
            tuple(warnings),
        )

    if role in (RepresentationRole.EDITORIAL, RepresentationRole.HYBRID):
        desired_video = preferred is Modality.VIDEO
        if desired_video and (
            not art_direction.motion_is_meaningful
            or art_direction.motion_state_path is None
            or state_count < 3
        ):
            warnings.append(
                "Generated editorial motion rejected because trusted direction must "
                "confirm that motion adds meaning, select an exact motion_state_path, "
                "and the payload must supply at least three meaningful states; "
                "downgraded to a static editorial image."
            )
            desired_video = False
        desired_modality = Modality.VIDEO if desired_video else Modality.IMAGE
        carrier_available = (
            feature_gate.videos if desired_video else feature_gate.images
        )
        if (
            not narrative_roles
            or not evidence
            or not carrier_available
            or not model_gate.supports_generation(desired_modality)
        ):
            warnings.append(
                "Generated representation rejected because source evidence, narrative "
                "roles, carrier, planner, generator, vision critic, or OCR capability "
                "is unavailable; use deterministic evidence/text."
            )
            return (
                RepresentationRole.EVIDENCE,
                (),
                model_gate,
                scores,
                tuple(warnings),
            )
        if desired_video:
            text = min(text, 85)
            image = min(image, 85)
            video = max(video, max(text, image) + 15)
        else:
            text = min(text, 99)
            image = max(image, text + 1)
            video = min(video, image + 14)
        adjusted = ModalityScores(
            min(text, 100), min(image, 100), min(video, 100)
        )
        return role, tuple(narrative_roles), model_gate, adjusted, tuple(warnings)

    # Documentary media must be bound to one exact trusted receipt and one exact
    # source URL in the inspected payload. A filename, URL, or boolean assertion
    # is not sufficient proof.
    if source_media_receipt is None:
        warnings.append(
            "Documentary representation rejected because no valid hash-bound "
            "source_media_receipt was supplied."
        )
        return RepresentationRole.EVIDENCE, (), model_gate, scores, tuple(warnings)
    if not _receipt_matches_evidence(source_media_receipt, evidence):
        warnings.append(
            "Documentary representation rejected because source_media_receipt.source_url "
            "does not exact-match an original-payload value."
        )
        return RepresentationRole.EVIDENCE, (), model_gate, scores, tuple(warnings)
    receipt_modality = Modality(source_media_receipt.media_kind.value)
    desired_modality = preferred or receipt_modality
    if desired_modality is not receipt_modality:
        warnings.append(
            "Documentary representation rejected because requested carrier does not "
            "exact-match the byte-verified source_media_receipt.media_kind; use "
            "source-bound evidence text."
        )
        return (
            RepresentationRole.EVIDENCE,
            (),
            model_gate,
            ModalityScores(100, min(image, 99), min(video, 100)),
            tuple(warnings),
        )
    if not feature_gate.supports(receipt_modality):
        warnings.append(
            "Documentary representation rejected because its exact source-media "
            "carrier is unavailable; use source-bound evidence text."
        )
        return (
            RepresentationRole.EVIDENCE,
            (),
            model_gate,
            ModalityScores(100, min(image, 99), min(video, 100)),
            tuple(warnings),
        )
    if receipt_modality is Modality.VIDEO:
        text = min(text, 85)
        image = min(image, 85)
        video = max(video, max(text, image) + 15)
    else:
        text = min(text, 99)
        image = max(image, text + 1)
        video = min(video, image + 14)
    return (
        role,
        (),
        model_gate,
        ModalityScores(min(text, 100), min(image, 100), min(video, 100)),
        tuple(warnings),
    )


def _first_string(payload: Mapping[str, Any], keys: Sequence[str]) -> str:
    for key in keys:
        value = payload.get(key)
        if isinstance(value, str) and normalize_visible_semantic_text(value):
            return value.strip()
    return ""


def _default_question(intents: Sequence[VisualIntent]) -> str:
    intent_set = set(intents)
    choices = (
        (VisualIntent.VALUE_ANCHOR, "How far is the current value from its anchor?"),
        (VisualIntent.THRESHOLD_DISTANCE, "How close is the current value to its threshold?"),
        (VisualIntent.DISTANCE_ROUTE, "Where is the route and how does distance change?"),
        (VisualIntent.GEO_LOCATION, "Where is the reported item?"),
        (VisualIntent.TREND, "How is the value changing over time?"),
        (VisualIntent.NETWORK, "How are the reported components connected?"),
        (VisualIntent.TIMELINE, "What happened, and in what order?"),
        (VisualIntent.RANKING, "Which items lead or lag?"),
        (VisualIntent.COMPOSITION, "What makes up the reported total?"),
        (VisualIntent.UNCERTAINTY, "What range of outcomes is supported?"),
    )
    for intent, question in choices:
        if intent in intent_set:
            return question
    return "What does this output say right now?"


def inspect_payload(
    payload: Mapping[str, Any],
    *,
    primary_question: str = "",
    trusted_semantic_paths: Sequence[str] = (),
    trust_top_level_schema: bool = True,
    feature_gate: Optional[FeatureGate] = None,
    runtime_policy: Optional[Mapping[str, Any]] = None,
    art_direction: Optional[ArtDirection] = None,
) -> VisualSpec:
    """Inspect content using capability/privacy policy supplied out of band."""

    if not isinstance(payload, Mapping):
        raise TypeError("payload must be a JSON object")
    validate_semantic_json_object_keys(payload)
    policy_warnings = _payload_policy_warnings(payload)
    art_direction_warnings = _payload_art_direction_warnings(payload)
    planner_payload = _scrub_payload(payload, planner_view=True)
    # Evidence always resolves against the untouched payload. Filtering occurs
    # path-by-path in _flatten so no sanitized aggregate can masquerade as an
    # exact original-payload value.
    evidence_payload = payload
    direction = art_direction or ArtDirection()
    if not isinstance(direction, ArtDirection):
        raise TypeError("art_direction must be an ArtDirection")
    model_gate, source_media_receipt, runtime_warnings = _parse_runtime_policy(
        runtime_policy
    )
    question_candidate = primary_question.strip()
    question = (
        question_candidate
        if normalize_visible_semantic_text(question_candidate)
        else ""
    )
    semantic_fields = _semantic_fields(
        planner_payload,
        evidence_payload,
        trusted_semantic_paths,
        trust_top_level_schema,
    )
    planner_roles = _detect_roles(semantic_fields)
    inferred_state_bindings = _meaningful_state_bindings(
        semantic_fields,
        evidence_payload,
    )
    state_bindings = (
        _motion_bindings_for_exact_path(
            evidence_payload,
            direction.motion_state_path,
        )
        if direction.motion_state_path is not None
        else inferred_state_bindings
    )
    state_count = len(state_bindings)
    intents = _detect_intents(
        semantic_fields,
        planner_roles,
        question,
        state_count=state_count,
    )
    evidence = _extract_evidence(
        evidence_payload,
        semantic_fields,
        trusted_semantic_paths,
    )
    representation_evidence = tuple(
        datum
        for datum in evidence
        if visual_datum_has_representation_evidence(datum)
    )
    scores = _score_modalities(
        planner_roles,
        intents,
        _planner_density_count(semantic_fields, trusted_semantic_paths),
        direction,
        state_count,
    )
    representation_role = direction.representation_role
    narrative_roles = direction.narrative_roles
    gate = feature_gate or FeatureGate()
    (
        representation_role,
        narrative_roles,
        model_gate,
        scores,
        representation_warnings,
    ) = _admit_representation(
        representation_role,
        narrative_roles,
        model_gate,
        scores,
        gate,
        direction,
        source_media_receipt,
        representation_evidence,
        state_count,
    )
    scores, signature_warnings = _admit_deterministic_data_signature(
        semantic_fields,
        intents,
        scores,
        representation_role,
        state_count,
    )
    representation_warnings = (
        tuple(signature_warnings) + tuple(representation_warnings)
    )
    selected_modality, _, _ = select_modality(scores, gate)
    motion_admission: Optional[MotionAdmission] = None
    if selected_modality is Modality.VIDEO and representation_role in (
        RepresentationRole.EVIDENCE,
        RepresentationRole.EDITORIAL,
    ):
        if state_count < 3:
            best_static = scores.text
            if gate.images:
                best_static = max(best_static, scores.image)
            scores = ModalityScores(
                scores.text,
                scores.image,
                min(scores.video, best_static + 14),
            )
            selected_modality, _, _ = select_modality(scores, gate)
            representation_warnings = tuple(representation_warnings) + (
                "Motion rejected because fewer than three distinct, non-empty, "
                "source-bound states were supplied.",
            )
        else:
            motion_evidence = _append_motion_evidence(
                evidence,
                state_bindings,
                trusted_semantic_paths,
            )
            motion_by_path = {
                datum.source_path: datum for datum in motion_evidence
            }
            motion_authorized = all(
                state.source_path in motion_by_path
                and evidence_path_is_display_authorized(
                    state.source_path,
                    motion_by_path[state.source_path].representation_authority,
                )
                for state in state_bindings
            )
            if not motion_authorized:
                best_static = scores.text
                if gate.images:
                    best_static = max(best_static, scores.image)
                scores = ModalityScores(
                    scores.text,
                    scores.image,
                    min(scores.video, best_static + 14),
                )
                selected_modality, _, _ = select_modality(scores, gate)
                representation_warnings = tuple(representation_warnings) + (
                    "Motion rejected because one or more source states are not "
                    "display-authorized evidence.",
                )
            else:
                basis = (
                    MotionAdmissionBasis.TRUSTED_ART_DIRECTION
                    if (
                        direction.motion_is_meaningful
                        and direction.motion_state_path is not None
                    )
                    else MotionAdmissionBasis.SOURCE_STATE_CHANGE
                )
                motion_admission = MotionAdmission.build(
                    basis=basis,
                    states=state_bindings,
                )
                evidence = motion_evidence
    declared_roles = tuple(
        dict.fromkeys(
            tuple(planner_roles) + tuple(datum.role for datum in evidence)
        )
    )
    question = question or _default_question(intents)
    headline = _first_string(
        payload, ("headline", "title", "name", "pair", "label")
    )
    if not headline:
        headline = question.rstrip("?")
    answer = _first_string(
        payload, ("summary", "conclusion", "answer", "message", "status")
    )
    if (
        not answer
        and intents[0] is VisualIntent.STATE
        and "value" in payload
        and not isinstance(payload["value"], (Mapping, list, tuple))
    ):
        # A caller-supplied label/value state is already a factual answer. The
        # neutral template exposes it; it does not classify or reinterpret it.
        answer = canonical_source_value(payload["value"])
    warnings: List[str] = (
        list(policy_warnings)
        + list(art_direction_warnings)
        + list(runtime_warnings)
        + list(representation_warnings)
    )
    if not answer:
        warnings.append(
            "No explicit conclusion found; renderer must not infer one from raw values."
        )
    if direction.motion_is_meaningful and state_count < 3:
        warnings.append(
            "Motion direction ignored because fewer than three meaningful states were supplied."
        )
    return make_visual_spec(
        primary_question=question,
        headline=headline,
        answer=answer,
        semantic_roles=declared_roles,
        intents=intents,
        evidence=evidence,
        scores=scores,
        feature_gate=gate,
        representation_role=representation_role,
        narrative_roles=narrative_roles,
        model_gate=model_gate,
        source_media_receipt=(
            source_media_receipt
            if representation_role is RepresentationRole.DOCUMENTARY
            else None
        ),
        motion_admission=motion_admission,
        warnings=warnings,
    )


def _read_payload(path: str) -> Mapping[str, Any]:
    if path == "-":
        raw = json.load(sys.stdin)
    else:
        with Path(path).open("r", encoding="utf-8") as handle:
            raw = json.load(handle)
    if not isinstance(raw, Mapping):
        raise ValueError("input JSON must be an object")
    return raw


def _read_runtime_policy(path: str) -> Mapping[str, Any]:
    with Path(path).open("r", encoding="utf-8") as handle:
        raw = json.load(handle)
    if not isinstance(raw, Mapping):
        raise ValueError("runtime policy JSON must be an object")
    return raw


def _read_art_direction(path: str) -> ArtDirection:
    with Path(path).open("r", encoding="utf-8") as handle:
        raw = json.load(handle)
    if not isinstance(raw, Mapping):
        raise ValueError("art direction JSON must be an object")
    return ArtDirection.from_dict(raw)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Infer a TG Watch VisualSpec from JSON output."
    )
    source = parser.add_mutually_exclusive_group()
    source.add_argument("input", nargs="?", help="JSON file path, or - for stdin")
    source.add_argument("--demo", action="store_true", help="inspect built-in demo")
    parser.add_argument("--question", default="", help="override primary question")
    parser.add_argument(
        "--trusted-semantic-path",
        action="append",
        default=[],
        metavar="JSONPATH",
        help=(
            "host-authored exact nested field path to admit into semantic planning; "
            "repeat for multiple paths"
        ),
    )
    parser.add_argument(
        "--explicit-semantic-schema",
        action="store_true",
        help=(
            "treat every top-level key as untrusted until its exact path is "
            "admitted with --trusted-semantic-path"
        ),
    )
    parser.add_argument(
        "--runtime-policy",
        metavar="JSON_FILE",
        help="trusted capability/privacy policy JSON, separate from inspected input",
    )
    parser.add_argument(
        "--art-direction",
        metavar="JSON_FILE",
        help="trusted host-authored visual direction JSON, separate from inspected input",
    )
    rich = parser.add_mutually_exclusive_group()
    rich.add_argument(
        "--rich-messages",
        action="store_true",
        help="enable only after Bot API, library, and target-client verification",
    )
    rich.add_argument(
        "--no-rich-messages",
        action="store_false",
        dest="rich_messages",
        help=argparse.SUPPRESS,
    )
    parser.set_defaults(rich_messages=False)
    parser.add_argument("--no-images", action="store_true")
    parser.add_argument("--no-videos", action="store_true")
    parser.add_argument("--compact", action="store_true", help="emit compact JSON")
    return parser


def main(argv: Optional[Sequence[str]] = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    if args.demo or args.input is None:
        payload = DEMO_PAYLOAD
    else:
        try:
            payload = _read_payload(args.input)
        except (OSError, ValueError, json.JSONDecodeError) as exc:
            parser.error(str(exc))
    runtime_policy = None
    if args.runtime_policy:
        try:
            runtime_policy = _read_runtime_policy(args.runtime_policy)
        except (OSError, ValueError, json.JSONDecodeError) as exc:
            parser.error(str(exc))
    art_direction = None
    if args.art_direction:
        try:
            art_direction = _read_art_direction(args.art_direction)
        except (OSError, TypeError, ValueError, json.JSONDecodeError) as exc:
            parser.error(str(exc))
    gate = FeatureGate(
        rich_messages=args.rich_messages,
        images=not args.no_images,
        videos=not args.no_videos,
    )
    try:
        spec = inspect_payload(
            payload,
            primary_question=args.question,
            trusted_semantic_paths=args.trusted_semantic_path,
            trust_top_level_schema=not args.explicit_semantic_schema,
            feature_gate=gate,
            runtime_policy=runtime_policy,
            art_direction=art_direction,
        )
    except (TypeError, ValueError) as exc:
        parser.error(str(exc))
    json.dump(
        spec.to_dict(),
        sys.stdout,
        ensure_ascii=False,
        indent=None if args.compact else 2,
        sort_keys=True,
    )
    sys.stdout.write("\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
