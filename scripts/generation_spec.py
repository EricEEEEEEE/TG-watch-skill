#!/usr/bin/env python3
"""Truth-grounded contracts for AI-generated TG Watch visuals.

The image/video model receives only metaphor-bound scene beats. Exact facts
remain in native Telegram text or deterministic overlays. This module is
provider-neutral and intentionally performs no model or network calls.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from enum import Enum
import hashlib
import json
import re
from string import Formatter
from typing import Any, Dict, Mapping, Optional, Sequence, Tuple
import unicodedata

try:
    from .jsonpath_utils import (
        canonical_source_value,
        is_canonical_jsonpath,
        jsonpath_ancestry_overlaps,
    )
    from .visual_spec import (
        Modality,
        RepresentationRole,
        VisualSpec,
        normalize_visible_semantic_text,
    )
except ImportError:  # pragma: no cover - direct script imports
    from jsonpath_utils import (  # type: ignore
        canonical_source_value,
        is_canonical_jsonpath,
        jsonpath_ancestry_overlaps,
    )
    from visual_spec import (  # type: ignore
        Modality,
        RepresentationRole,
        VisualSpec,
        normalize_visible_semantic_text,
    )


_ID_RE = re.compile(r"^[A-Za-z][A-Za-z0-9_.-]{0,63}$")
_SHA256_RE = re.compile(r"^[0-9a-f]{64}$")
_CLAIM_RISKS = {"exact", "descriptive", "identity", "location"}
_CLAIM_ROLES = {"fact", "identity", "location", "metric", "status"}
_DEPICTION_PERMISSIONS = {"text-only", "metaphor-source"}
_CAPABILITY_WHITELIST = {
    "llm_planner",
    "image_generator",
    "video_generator",
    "vision_critic",
    "ocr",
    "reference_images",
    "image_editing",
    "seed_control",
    "batch_candidates",
    "aspect_ratio_control",
    "resolution_control",
    "moderation",
}
_REFERENCE_ROLES = {"style", "character", "location", "brand", "composition"}
_MODEL_ENTITY_CLASSES = {"symbol", "person", "location", "brand", "logo", "flag"}
_MODEL_ENTITY_INTENTS = {"include", "exclude"}
_PROVIDER_PROMPT_MODES = {"separate-negative", "single-field"}
_PROTECTED_ENTITY_ROLES = {
    "person": "identity",
    "location": "location",
    "brand": "identity",
    "logo": "identity",
    "flag": "identity",
}
_DOCUMENTARY_MARKERS = (
    "documentary",
    "photorealistic",
    "photo-realistic",
    "photo realistic",
    "hyperrealistic",
    "hyper-realistic",
    "lifelike",
    "news photo",
    "news photograph",
    "press photo",
    "press photograph",
    "eyewitness photo",
    "eyewitness photograph",
    "journalistic",
    "photograph",
    "photographs",
    "photographic",
    "photo",
    "photos",
    "realistic",
    "footage",
    "authentic footage",
    "cctv",
    "surveillance footage",
    "security camera footage",
    "现场照片",
    "现场图像",
    "新闻现场",
    "新闻摄影",
    "纪实摄影",
    "实拍",
    "逼真",
    "监控录像",
    "监控视频",
)
_POSITIVE_NEGATION_RE = re.compile(
    r"(?i)(?:\b(?:no|never|without|exclude|excluding|avoid|forbid|forbidden|"
    r"must\s+not|do\s+not|does\s+not|cannot|can't|don't)\b|"
    r"不要|不得|禁止|避免|不含|不可|不能|没有)"
)
_MISSING = object()


def _require_rfc3339(value: str, label: str) -> datetime:
    _require_text(value, label)
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError as exc:
        raise ValueError("%s must be an RFC3339 timestamp" % label) from exc
    if parsed.tzinfo is None or parsed.utcoffset() is None:
        raise ValueError("%s must include a timezone" % label)
    return parsed


def _string_field(
    raw: Mapping[str, Any],
    key: str,
    default: Any = _MISSING,
) -> str:
    if key not in raw:
        if default is _MISSING:
            raise KeyError(key)
        value = default
    else:
        value = raw[key]
    if not isinstance(value, str):
        raise TypeError("%s must be a string" % key)
    return value


def _requests_documentary_look(value: str) -> bool:
    """Return true when a positive model-facing field contains a documentary marker.

    Natural-language negation is not a safe policy boundary: double negatives
    and punctuation variants are unbounded. Documentary exclusions belong in
    ``negative_prompt``; positive model fields fail closed on any marker.
    """

    def canonicalize(raw: str, *, remove_punctuation: bool) -> str:
        folded = unicodedata.normalize("NFKC", raw).casefold()
        documentary_chars = []
        for character in folded:
            category = unicodedata.category(character)
            if category == "Cf" or 0xFE00 <= ord(character) <= 0xFE0F:
                continue
            if category.startswith("P"):
                documentary_chars.append("" if remove_punctuation else " ")
            else:
                documentary_chars.append(character)
        return "".join(documentary_chars)

    for remove_punctuation in (False, True):
        lowered = canonicalize(value, remove_punctuation=remove_punctuation)
        for marker in _DOCUMENTARY_MARKERS:
            normalized_marker = canonicalize(
                marker,
                remove_punctuation=remove_punctuation,
            )
            index = lowered.find(normalized_marker)
            while index >= 0:
                if not marker.isascii() or (
                    (index == 0 or not lowered[index - 1].isalnum())
                    and (
                        index + len(normalized_marker) == len(lowered)
                        or not lowered[index + len(normalized_marker)].isalnum()
                    )
                ):
                    return True
                index = lowered.find(
                    normalized_marker,
                    index + len(normalized_marker),
                )
    return False


def _normalized_text(value: str) -> str:
    """Normalize prompt comparisons without weakening exact-claim ownership."""

    folded = normalize_visible_semantic_text(value).casefold()
    canonical = []
    for character in folded:
        category = unicodedata.category(character)
        codepoint = ord(character)
        if category == "Cf" or 0xFE00 <= codepoint <= 0xFE0F:
            continue
        if category.startswith(("P", "Z")):
            canonical.append(" ")
        else:
            canonical.append(character)
    return " ".join("".join(canonical).split())


def _contains_east_asian_script(value: str) -> bool:
    return any(
        (0x3400 <= ord(character) <= 0x9FFF)
        or (0x3040 <= ord(character) <= 0x30FF)
        or (0xAC00 <= ord(character) <= 0xD7AF)
        for character in value
    )


def _model_entity_occurrence_spans(
    text: str,
    surface: str,
) -> Tuple[Tuple[int, int], ...]:
    """Return normalized exact-phrase spans without accepting Latin substrings.

    Space-delimited scripts use alphanumeric boundaries so short names such as
    ``Li`` cannot be laundered through words such as ``light``. CJK/Hangul
    phrases remain substring-matchable because those scripts do not reliably
    expose word boundaries without a language-specific segmenter.
    """

    haystack = _normalized_text(text)
    needle = _normalized_text(surface)
    if not needle:
        return ()
    spans = []
    east_asian = _contains_east_asian_script(needle)
    start = haystack.find(needle)
    while start >= 0:
        end = start + len(needle)
        if east_asian or (
            (start == 0 or not haystack[start - 1].isalnum())
            and (end == len(haystack) or not haystack[end].isalnum())
        ):
            spans.append((start, end))
        start = haystack.find(needle, start + 1)
    return tuple(spans)


def model_entity_surface_occurs(text: str, surface: str) -> bool:
    """Match a normalized entity phrase without accepting Latin substrings."""

    return bool(_model_entity_occurrence_spans(text, surface))


def model_entity_occurrence_fields(
    fields: Mapping[str, str],
    surface: str,
) -> Tuple[str, ...]:
    """Return the canonical field labels containing an exact entity phrase."""

    return tuple(
        sorted(
            label
            for label, value in fields.items()
            if model_entity_surface_occurs(value, surface)
        )
    )


_PROMPT_SENTENCE_TERMINATORS = frozenset(".!?。！？")
_EXPLICIT_ENGLISH_NEGATION_RE = re.compile(
    r"\b(?:does\s+not|not|no|never|cannot)\b",
    re.IGNORECASE,
)
_EXPLICIT_CHINESE_NEGATIONS = frozenset("不非未无否")
_COMPOUND_INFERENCE_RE = re.compile(
    r"(?:、|以及|或者|或|/|\b(?:and|or)\b)",
    re.IGNORECASE,
)
_GENERATED_MEDIA_DISCLOSURE_RE = re.compile(
    r"^(?:"
    r"AI-generated\s+(?:editorial\s+)?(?:illustration|comic|animation|video)"
    r"|AI\s+(?:illustration|comic|animation|video)"
    r"|AI(?:插画|漫画|动画|视频)"
    r")(?:\s|[|｜:：;；]|$)",
    re.IGNORECASE,
)


def _prompt_excerpt_is_unique_bounded_segment(prompt: str, excerpt: str) -> bool:
    """Require one literal complete sentence or complete labeled line."""

    if (
        not excerpt
        or excerpt != excerpt.strip()
        or "\n" in excerpt
        or "\r" in excerpt
        or prompt.count(excerpt) != 1
        or len(_model_entity_occurrence_spans(prompt, excerpt)) != 1
    ):
        return False
    start = prompt.find(excerpt)
    end = start + len(excerpt)
    line_start = prompt.rfind("\n", 0, start) + 1
    next_newline = prompt.find("\n", end)
    line_end = len(prompt) if next_newline < 0 else next_newline
    line = prompt[line_start:line_end]
    stripped_line = line.strip()
    trimmed_line_start = line_start + len(line) - len(line.lstrip())
    trimmed_line_end = line_end - (len(line) - len(line.rstrip()))
    terminator_positions = [
        index
        for index, character in enumerate(excerpt)
        if character in _PROMPT_SENTENCE_TERMINATORS
    ]
    single_segment_shape = not terminator_positions or terminator_positions == [
        len(excerpt) - 1
    ]
    full_line = (
        excerpt == stripped_line
        and start == trimmed_line_start
        and end == trimmed_line_end
        and single_segment_shape
    )

    before = prompt[line_start:start]
    after = prompt[end:line_end]
    stripped_before = before.rstrip()
    complete_sentence = (
        terminator_positions == [len(excerpt) - 1]
        and (
            not stripped_before
            or stripped_before[-1] in _PROMPT_SENTENCE_TERMINATORS
        )
        and (not after or after[0].isspace())
    )
    return full_line or complete_sentence


_NAMED_CLAIM_LABELS = {
    "location",
    "name",
    "person",
    "subject",
    "地点",
    "姓名",
    "对象",
    "人物",
}
_NAMED_SINGLE_TOKEN_AMBIGUOUS = {"white", "house", "city", "state"}

_PERSON_PROMPT_CUE_RE = re.compile(
    r"\b(?i:portrait|likeness|caricature|bust)\s+"
    r"(?i:of\s+)?(?P<person>(?:[A-Z][\w'’-]+(?:\s+[A-Z][\w'’-]+){0,3})|"
    r"[\u3400-\u9fff·]{2,24})",
)
_PROPER_PERSON_PROMPT_CUE_RE = re.compile(
    r"\b(?:depiction|illustration|image|painting|drawing|comic|scene)\s+of\s+"
    r"(?P<person>[A-Z][\w'’.-]+(?:\s+[A-Z][\w'’.-]+){0,3})"
)
_LOCATION_PROMPT_CUE_RE = re.compile(
    r"\b(?:at|in|near|outside|inside|toward|around)\s+(?:the\s+)?"
    r"(?P<location>[A-Z][\w'’.-]+(?:\s+[A-Z][\w'’.-]+){0,3})"
)
_SHOW_ENTITY_CUE_RE = re.compile(
    r"\b(?:show|depict|feature|include|place)\s+(?:the\s+)?"
    r"(?P<entity>[A-Z][\w'’.-]+(?:\s+[A-Z][\w'’.-]+){0,3})"
)
_MULTI_PROPER_NAME_RE = re.compile(
    r"(?<![\w])(?P<entity>[A-Z][\w'’.-]+(?:\s+[A-Z][\w'’.-]+)+)(?![\w])"
)
_SINGLE_PERSON_ACTION_RE = re.compile(
    r"(?<![\w])(?P<entity>[A-Z][A-Za-z'’.-]+)\s+"
    r"(?:holds?|stands?|sits?|walks?|speaks?|orders?|commands?|meets?|visits?|"
    r"addresses?|points?|carries?|wears?|faces?)\b"
)
_SINGLE_LOCATION_CONTEXT_RE = re.compile(
    r"(?<![\w])(?P<entity>[A-Z][A-Za-z'’.-]+)\s+"
    r"(?:skyline|landmark|street|road|square|palace|airport|station|harbor|"
    r"at\s+(?:dawn|dusk|night)|map\b)"
)
_CJK_PERSON_ACTION_RE = re.compile(
    r"(?:^|[，。；;,:：])(?P<entity>[\u3400-\u9fff·]{2,24})"
    r"(?:站在|坐在|走向|手持|命令|讲话|发言|下令|会见|访问)"
)
_CJK_NAMED_LOCATION_RE = re.compile(
    r"(?P<entity>白宫|王宫|皇宫|[\u3400-\u9fff]{2,16}(?:大厦|广场|机场|"
    r"车站|港口|岛|山|河|海|街|路|塔|桥|城|市|省|州|国))"
)


def _prompt_entity_cues(value: str) -> Tuple[Tuple[str, str], ...]:
    """Extract high-confidence protected-entity cues from model-facing text.

    This is a deterministic supplement to the independent entity audit.  A
    cue is never suppressed merely because an agent copied it into an
    allowlist: its declared class and source authorization must also match.
    """

    candidates = []
    for entity_class, pattern in (
        ("person", _PERSON_PROMPT_CUE_RE),
        ("person", _PROPER_PERSON_PROMPT_CUE_RE),
        ("location", _LOCATION_PROMPT_CUE_RE),
        ("protected", _SHOW_ENTITY_CUE_RE),
        ("protected", _MULTI_PROPER_NAME_RE),
        ("person", _SINGLE_PERSON_ACTION_RE),
        ("location", _SINGLE_LOCATION_CONTEXT_RE),
        ("person", _CJK_PERSON_ACTION_RE),
        ("location", _CJK_NAMED_LOCATION_RE),
    ):
        for match in pattern.finditer(value):
            candidate = next(
                group for group in match.groupdict().values() if group is not None
            )
            tokens = candidate.split()
            while tokens and tokens[-1].casefold() in {
                "at",
                "in",
                "near",
                "outside",
                "inside",
                "standing",
                "sitting",
                "walking",
                "with",
            }:
                tokens.pop()
            normalized = _normalized_text(" ".join(tokens))
            if normalized:
                candidates.append((entity_class, normalized))
    return tuple(sorted(set(candidates)))


def _named_claim_prompt_leaks(claim: "Claim", normalized_prompt: str) -> Tuple[str, ...]:
    """Find source-derived identity/location phrases exposed to the generator."""

    if claim.risk not in {"identity", "location"} and claim.role not in {
        "identity",
        "location",
    }:
        return ()
    allowed = {_normalized_text(item) for item in claim.allowed_entities}
    normalized_claim = _normalized_text(claim.text)
    tokens = normalized_claim.split()
    if tokens and tokens[0] in _NAMED_CLAIM_LABELS:
        tokens = tokens[1:]
    candidates = {" ".join(tokens)} if tokens else set()
    candidates.update(
        token
        for token in tokens
        if token not in _NAMED_SINGLE_TOKEN_AMBIGUOUS
        and (len(token) >= 4 or any(ord(ch) > 127 for ch in token))
    )
    for size in range(2, min(4, len(tokens)) + 1):
        candidates.update(
            " ".join(tokens[index : index + size])
            for index in range(len(tokens) - size + 1)
        )
    leaks = {
        phrase
        for phrase in candidates
        if phrase in normalized_prompt
        and not any(phrase == entity or phrase in entity for entity in allowed)
    }
    return tuple(sorted(leaks))


def _literal_is_punctuation_or_whitespace(value: str) -> bool:
    return all(
        character.isspace()
        or unicodedata.category(character).startswith("P")
        for character in value
    )


def _require_id(value: str, label: str) -> None:
    if not isinstance(value, str) or not _ID_RE.fullmatch(value):
        raise ValueError("%s must be a stable identifier" % label)


def _require_text(value: str, label: str) -> None:
    if not isinstance(value, str) or not normalize_visible_semantic_text(value):
        raise ValueError("%s must not be empty" % label)


def _require_sha256(value: str, label: str) -> None:
    if not isinstance(value, str) or not _SHA256_RE.fullmatch(value):
        raise ValueError("%s must be a lowercase SHA-256 digest" % label)


def _string_tuple(raw: Any, label: str, *, allow_empty: bool = True) -> Tuple[str, ...]:
    if isinstance(raw, str) or not isinstance(raw, (list, tuple)):
        raise TypeError("%s must be an array of strings" % label)
    result = tuple(raw)
    if not allow_empty and not result:
        raise ValueError("%s must not be empty" % label)
    if not all(
        isinstance(value, str) and normalize_visible_semantic_text(value)
        for value in result
    ):
        raise ValueError("%s entries must be non-empty strings" % label)
    if len({normalize_visible_semantic_text(value) for value in result}) != len(result):
        raise ValueError("%s entries must be unique" % label)
    return result


def _canonical(value: Mapping[str, Any]) -> str:
    return json.dumps(
        value,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
    )


def _sha256_text(value: str) -> str:
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


def prompt_digest(prompt: str, negative_prompt: str) -> str:
    """Hash one actual model prompt pair using canonical JSON.

    Seeds and reference assets are recorded separately in the manifest and are
    deliberately excluded from this digest. Provider adapters that expose only
    one merged prompt record an empty string for ``negative_prompt``.
    """

    _require_text(prompt, "prompt")
    if not isinstance(negative_prompt, str):
        raise TypeError("negative_prompt must be a string")
    return _sha256_text(
        _canonical({"prompt": prompt, "negative_prompt": negative_prompt})
    )


class Sensitivity(str, Enum):
    STANDARD = "standard"
    SENSITIVE = "sensitive"
    HIGH_RISK = "high-risk"


class Tone(str, Enum):
    NEUTRAL = "neutral"
    SERIOUS = "serious"
    SOLEMN = "solemn"


@dataclass(frozen=True)
class Layout:
    mode: str
    panel_count: int
    safe_margin_pct: float

    def __post_init__(self) -> None:
        if self.mode not in ("single-panel", "grid", "storyboard"):
            raise ValueError("layout mode must be single-panel, grid, or storyboard")
        if isinstance(self.panel_count, bool) or not isinstance(self.panel_count, int):
            raise TypeError("panel_count must be an integer")
        if self.mode == "single-panel" and self.panel_count != 1:
            raise ValueError("single-panel layout requires panel_count=1")
        if self.mode == "grid" and not 2 <= self.panel_count <= 4:
            raise ValueError("grid layout requires 2..4 panels")
        if self.mode == "storyboard" and not 2 <= self.panel_count <= 12:
            raise ValueError("storyboard layout requires 2..12 panels")
        if isinstance(self.safe_margin_pct, bool) or not isinstance(
            self.safe_margin_pct, (int, float)
        ):
            raise TypeError("safe_margin_pct must be numeric")
        if not 0 <= float(self.safe_margin_pct) <= 20:
            raise ValueError("safe_margin_pct must be between 0 and 20")

    def to_dict(self) -> Dict[str, Any]:
        return {
            "mode": self.mode,
            "panel_count": self.panel_count,
            "safe_margin_pct": self.safe_margin_pct,
        }

    @classmethod
    def from_dict(cls, raw: Mapping[str, Any]) -> "Layout":
        return cls(
            mode=_string_field(raw, "mode"),
            panel_count=raw["panel_count"],
            safe_margin_pct=raw["safe_margin_pct"],
        )


@dataclass(frozen=True)
class StyleBible:
    style: str
    palette: Tuple[str, ...]
    continuity_keys: Tuple[str, ...]

    def __post_init__(self) -> None:
        _require_text(self.style, "style_bible.style")
        _string_tuple(self.palette, "style_bible.palette", allow_empty=False)
        _string_tuple(
            self.continuity_keys,
            "style_bible.continuity_keys",
            allow_empty=False,
        )
        if _requests_documentary_look(self.style):
            raise ValueError("style_bible must not request documentary-looking media")

    def to_dict(self) -> Dict[str, Any]:
        return {
            "style": self.style,
            "palette": list(self.palette),
            "continuity_keys": list(self.continuity_keys),
        }

    @classmethod
    def from_dict(cls, raw: Mapping[str, Any]) -> "StyleBible":
        return cls(
            style=_string_field(raw, "style"),
            palette=_string_tuple(
                raw.get("palette", ()), "style_bible.palette", allow_empty=False
            ),
            continuity_keys=_string_tuple(
                raw.get("continuity_keys", ()),
                "style_bible.continuity_keys",
                allow_empty=False,
            ),
        )


@dataclass(frozen=True)
class ReferenceEntityDetection:
    """Protected entity independently detected in one reference image."""

    surface: str
    entity_class: str

    def __post_init__(self) -> None:
        _require_text(self.surface, "reference entity surface")
        if not _normalized_text(self.surface):
            raise ValueError("reference entity surface must contain searchable text")
        if self.entity_class not in _PROTECTED_ENTITY_ROLES:
            raise ValueError(
                "reference entity_class must be person, location, brand, logo, or flag"
            )

    def to_dict(self) -> Dict[str, str]:
        return {"surface": self.surface, "entity_class": self.entity_class}

    @classmethod
    def from_dict(cls, raw: Mapping[str, Any]) -> "ReferenceEntityDetection":
        return cls(
            surface=_string_field(raw, "surface"),
            entity_class=_string_field(raw, "entity_class"),
        )


@dataclass(frozen=True)
class ReferenceEntityAudit:
    """Artifact-bound, independent protected-entity preflight for a reference."""

    artifact_sha256: str
    detected_entities: Tuple[ReferenceEntityDetection, ...]
    execution_mode: str
    provider: str
    model: str
    run_id: str

    def __post_init__(self) -> None:
        _require_sha256(self.artifact_sha256, "reference audit artifact_sha256")
        if not all(
            isinstance(item, ReferenceEntityDetection)
            for item in self.detected_entities
        ):
            raise TypeError(
                "reference audit detected_entities must be ReferenceEntityDetection values"
            )
        identities = [
            (_normalized_text(item.surface), item.entity_class)
            for item in self.detected_entities
        ]
        if len(set(identities)) != len(identities):
            raise ValueError("reference audit detected_entities must be unique")
        if self.execution_mode not in {"mock", "live"}:
            raise ValueError("reference audit execution_mode must be mock or live")
        for label, value in (
            ("provider", self.provider),
            ("model", self.model),
            ("run_id", self.run_id),
        ):
            _require_text(value, "reference audit %s" % label)

    def to_dict(self) -> Dict[str, Any]:
        return {
            "artifact_sha256": self.artifact_sha256,
            "input_scope": "artifact_only",
            "detected_entities": [
                item.to_dict() for item in self.detected_entities
            ],
            "provenance": {
                "execution_mode": self.execution_mode,
                "provider": self.provider,
                "model": self.model,
                "run_id": self.run_id,
            },
        }

    def digest(self) -> str:
        return _sha256_text(_canonical(self.to_dict()))

    @classmethod
    def from_dict(cls, raw: Mapping[str, Any]) -> "ReferenceEntityAudit":
        if raw.get("input_scope") != "artifact_only":
            raise ValueError("reference audit input_scope must be artifact_only")
        detected = raw.get("detected_entities")
        provenance = raw.get("provenance")
        if not isinstance(detected, list) or not all(
            isinstance(item, Mapping) for item in detected
        ):
            raise TypeError("reference audit detected_entities must be an array")
        if not isinstance(provenance, Mapping):
            raise TypeError("reference audit provenance must be an object")
        return cls(
            artifact_sha256=_string_field(raw, "artifact_sha256"),
            detected_entities=tuple(
                ReferenceEntityDetection.from_dict(item) for item in detected
            ),
            execution_mode=_string_field(provenance, "execution_mode"),
            provider=_string_field(provenance, "provider"),
            model=_string_field(provenance, "model"),
            run_id=_string_field(provenance, "run_id"),
        )


@dataclass(frozen=True)
class ReferenceAsset:
    id: str
    role: str
    sha256: str
    rights_confirmed: bool
    authorized_entity_surfaces: Tuple[str, ...]
    entity_audit: ReferenceEntityAudit

    def __post_init__(self) -> None:
        _require_id(self.id, "reference asset id")
        if self.role not in _REFERENCE_ROLES:
            raise ValueError("reference asset role is not supported")
        _require_sha256(self.sha256, "reference asset sha256")
        if not isinstance(self.rights_confirmed, bool):
            raise TypeError("rights_confirmed must be a boolean")
        if not self.rights_confirmed:
            raise ValueError("reference assets require confirmed usage rights")
        _string_tuple(
            self.authorized_entity_surfaces,
            "reference asset authorized_entity_surfaces",
        )
        normalized = [
            _normalized_text(surface) for surface in self.authorized_entity_surfaces
        ]
        if any(not surface for surface in normalized) or len(set(normalized)) != len(
            normalized
        ):
            raise ValueError(
                "reference asset authorized_entity_surfaces must be unique searchable text"
            )
        if not isinstance(self.entity_audit, ReferenceEntityAudit):
            raise TypeError("reference asset entity_audit is required")
        if self.entity_audit.artifact_sha256 != self.sha256:
            raise ValueError("reference entity audit must bind the exact asset hash")
        audited_surfaces = {
            _normalized_text(item.surface)
            for item in self.entity_audit.detected_entities
        }
        if audited_surfaces != set(normalized):
            raise ValueError(
                "reference authorized_entity_surfaces must exactly match its entity audit"
            )

    def to_dict(self) -> Dict[str, Any]:
        return {
            "id": self.id,
            "role": self.role,
            "sha256": self.sha256,
            "rights_confirmed": self.rights_confirmed,
            "authorized_entity_surfaces": list(self.authorized_entity_surfaces),
            "entity_audit": self.entity_audit.to_dict(),
        }

    @classmethod
    def from_dict(cls, raw: Mapping[str, Any]) -> "ReferenceAsset":
        return cls(
            id=_string_field(raw, "id"),
            role=_string_field(raw, "role"),
            sha256=_string_field(raw, "sha256"),
            rights_confirmed=raw["rights_confirmed"],
            authorized_entity_surfaces=_string_tuple(
                raw.get("authorized_entity_surfaces", ()),
                "reference asset authorized_entity_surfaces",
            ),
            entity_audit=ReferenceEntityAudit.from_dict(raw["entity_audit"]),
        )


@dataclass(frozen=True)
class ModelEntityBinding:
    """One concrete model-visible entity bound to an authorized metaphor source."""

    surface: str
    metaphor_id: str
    source_claim_id: str
    entity_class: str = "symbol"
    depiction_intent: str = "include"
    authorization_source_paths: Tuple[str, ...] = ()

    def __post_init__(self) -> None:
        _require_text(self.surface, "model entity surface")
        if not _normalized_text(self.surface):
            raise ValueError("model entity surface must contain searchable text")
        _require_id(self.metaphor_id, "model entity metaphor_id")
        _require_id(self.source_claim_id, "model entity source_claim_id")
        if self.entity_class not in _MODEL_ENTITY_CLASSES:
            raise ValueError(
                "model entity_class must be one of: "
                + ", ".join(sorted(_MODEL_ENTITY_CLASSES))
            )
        if self.depiction_intent not in _MODEL_ENTITY_INTENTS:
            raise ValueError("model entity depiction_intent must be include or exclude")
        _string_tuple(
            self.authorization_source_paths,
            "model entity authorization_source_paths",
        )
        for path in self.authorization_source_paths:
            if not is_canonical_jsonpath(path):
                raise ValueError(
                    "model entity authorization_source_paths must be canonical "
                    "original-payload JSONPaths"
                )

    def to_dict(self) -> Dict[str, Any]:
        return {
            "surface": self.surface,
            "metaphor_id": self.metaphor_id,
            "source_claim_id": self.source_claim_id,
            "entity_class": self.entity_class,
            "depiction_intent": self.depiction_intent,
            "authorization_source_paths": list(self.authorization_source_paths),
        }

    @classmethod
    def from_dict(cls, raw: Mapping[str, Any]) -> "ModelEntityBinding":
        return cls(
            surface=_string_field(raw, "surface"),
            metaphor_id=_string_field(raw, "metaphor_id"),
            source_claim_id=_string_field(raw, "source_claim_id"),
            entity_class=_string_field(raw, "entity_class", "symbol"),
            depiction_intent=_string_field(raw, "depiction_intent", "include"),
            authorization_source_paths=_string_tuple(
                raw.get("authorization_source_paths", ()),
                "model entity authorization_source_paths",
            ),
        )


@dataclass(frozen=True)
class ModelEntityDetection:
    """One independently classified entity found in model-facing text."""

    surface: str
    entity_class: str
    occurrence_fields: Tuple[str, ...]
    field_metaphor_bindings: Tuple[Tuple[str, str], ...]
    depiction_intent: str = "include"

    def __post_init__(self) -> None:
        _require_text(self.surface, "detected model entity surface")
        if not _normalized_text(self.surface):
            raise ValueError("detected model entity surface must contain searchable text")
        if self.entity_class not in _MODEL_ENTITY_CLASSES:
            raise ValueError(
                "detected model entity_class must be one of: "
                + ", ".join(sorted(_MODEL_ENTITY_CLASSES))
            )
        if self.depiction_intent not in _MODEL_ENTITY_INTENTS:
            raise ValueError(
                "detected model entity depiction_intent must be include or exclude"
            )
        _string_tuple(
            self.occurrence_fields,
            "detected model entity occurrence_fields",
            allow_empty=False,
        )
        if tuple(sorted(set(self.occurrence_fields))) != self.occurrence_fields:
            raise ValueError(
                "detected model entity occurrence_fields must be unique and canonical"
            )
        binding_labels = []
        for entry in self.field_metaphor_bindings:
            if (
                not isinstance(entry, tuple)
                or len(entry) != 2
                or not isinstance(entry[0], str)
                or not entry[0]
                or not isinstance(entry[1], str)
            ):
                raise TypeError(
                    "detected entity field_metaphor_bindings must be field/id pairs"
                )
            _require_id(entry[1], "detected entity field metaphor id")
            binding_labels.append(entry[0])
        if (
            tuple(sorted(self.field_metaphor_bindings))
            != self.field_metaphor_bindings
            or len(set(binding_labels)) != len(binding_labels)
        ):
            raise ValueError(
                "detected entity field_metaphor_bindings must be unique and canonical"
            )
        expected_binding_labels = {
            label for label in self.occurrence_fields if label != "negative_prompt"
        }
        if set(binding_labels) != expected_binding_labels:
            raise ValueError(
                "detected entity field_metaphor_bindings must cover every positive occurrence"
            )
        if self.depiction_intent == "exclude" and self.field_metaphor_bindings:
            raise ValueError("excluded entities cannot claim positive metaphor bindings")

    def to_dict(self) -> Dict[str, Any]:
        return {
            "surface": self.surface,
            "entity_class": self.entity_class,
            "occurrence_fields": list(self.occurrence_fields),
            "field_metaphor_bindings": dict(self.field_metaphor_bindings),
            "depiction_intent": self.depiction_intent,
        }

    @classmethod
    def from_dict(cls, raw: Mapping[str, Any]) -> "ModelEntityDetection":
        field_bindings = raw.get("field_metaphor_bindings")
        if not isinstance(field_bindings, Mapping):
            raise TypeError(
                "detected entity field_metaphor_bindings must be an object"
            )
        return cls(
            surface=_string_field(raw, "surface"),
            entity_class=_string_field(raw, "entity_class"),
            occurrence_fields=_string_tuple(
                raw.get("occurrence_fields", ()),
                "detected model entity occurrence_fields",
                allow_empty=False,
            ),
            field_metaphor_bindings=tuple(
                sorted(
                    (str(label), str(metaphor_id))
                    for label, metaphor_id in field_bindings.items()
                )
            ),
            depiction_intent=_string_field(raw, "depiction_intent", "include"),
        )


@dataclass(frozen=True)
class ModelEntityAudit:
    """Independent, hash-bound entity extraction over every model-facing field."""

    audited_model_fields: Tuple[Tuple[str, str], ...]
    detected_entities: Tuple[ModelEntityDetection, ...]
    input_sha256: str
    execution_mode: str
    provider: str
    model: str
    run_id: str
    issued_at: str = ""

    def __post_init__(self) -> None:
        if not self.audited_model_fields:
            raise ValueError("model entity audit requires audited_model_fields")
        labels = []
        for entry in self.audited_model_fields:
            if (
                not isinstance(entry, tuple)
                or len(entry) != 2
                or not isinstance(entry[0], str)
                or not entry[0]
                or not isinstance(entry[1], str)
            ):
                raise TypeError(
                    "model entity audit fields must be (label, text) string pairs"
                )
            labels.append(entry[0])
        if len(set(labels)) != len(labels):
            raise ValueError("model entity audit field labels must be unique")
        if tuple(sorted(self.audited_model_fields)) != self.audited_model_fields:
            raise ValueError("model entity audit fields must use canonical label order")
        if not all(
            isinstance(item, ModelEntityDetection) for item in self.detected_entities
        ):
            raise TypeError(
                "model entity detected_entities must be ModelEntityDetection values"
            )
        normalized = [
            _normalized_text(item.surface) for item in self.detected_entities
        ]
        if len(set(normalized)) != len(normalized):
            raise ValueError("model entity detected_entities must be unique")
        _require_sha256(self.input_sha256, "model entity audit input_sha256")
        expected = _sha256_text(_canonical(dict(self.audited_model_fields)))
        if self.input_sha256 != expected:
            raise ValueError("model entity audit input_sha256 mismatch")
        if self.execution_mode not in {"mock", "live"}:
            raise ValueError("model entity audit execution_mode must be mock or live")
        for label, value in (
            ("provider", self.provider),
            ("model", self.model),
            ("run_id", self.run_id),
        ):
            _require_text(value, "model entity audit %s" % label)
        if self.execution_mode == "live" and not self.issued_at:
            raise ValueError("live model entity audit requires issued_at")
        if self.issued_at:
            _require_rfc3339(self.issued_at, "model entity audit issued_at")

    @classmethod
    def from_fields(
        cls,
        fields: Mapping[str, str],
        detected_entities: Sequence[ModelEntityDetection],
        *,
        execution_mode: str,
        provider: str,
        model: str,
        run_id: str,
        issued_at: str = "",
    ) -> "ModelEntityAudit":
        pairs = tuple(sorted((str(key), str(value)) for key, value in fields.items()))
        return cls(
            audited_model_fields=pairs,
            detected_entities=tuple(detected_entities),
            input_sha256=_sha256_text(_canonical(dict(pairs))),
            execution_mode=execution_mode,
            provider=provider,
            model=model,
            run_id=run_id,
            issued_at=issued_at,
        )

    def to_dict(self) -> Dict[str, Any]:
        provenance = {
            "execution_mode": self.execution_mode,
            "provider": self.provider,
            "model": self.model,
            "run_id": self.run_id,
        }
        if self.issued_at:
            provenance["issued_at"] = self.issued_at
        return {
            "audited_model_fields": dict(self.audited_model_fields),
            "detected_entities": [
                item.to_dict() for item in self.detected_entities
            ],
            "input_sha256": self.input_sha256,
            "provenance": provenance,
        }

    @classmethod
    def from_dict(cls, raw: Mapping[str, Any]) -> "ModelEntityAudit":
        fields = raw.get("audited_model_fields")
        provenance = raw.get("provenance")
        if not isinstance(fields, Mapping):
            raise TypeError("model entity audit audited_model_fields must be an object")
        if not isinstance(provenance, Mapping):
            raise TypeError("model entity audit provenance must be an object")
        if not all(isinstance(key, str) and isinstance(value, str) for key, value in fields.items()):
            raise TypeError("model entity audit field keys and values must be strings")
        detected = raw.get("detected_entities")
        if not isinstance(detected, list):
            raise TypeError("model entity detected_entities must be an array")
        if not all(isinstance(item, Mapping) for item in detected):
            raise TypeError("model entity detected_entities entries must be objects")
        return cls(
            audited_model_fields=tuple(sorted(fields.items())),
            detected_entities=tuple(
                ModelEntityDetection.from_dict(item) for item in detected
            ),
            input_sha256=_string_field(raw, "input_sha256"),
            execution_mode=_string_field(provenance, "execution_mode"),
            provider=_string_field(provenance, "provider"),
            model=_string_field(provenance, "model"),
            run_id=_string_field(provenance, "run_id"),
            issued_at=_string_field(provenance, "issued_at", ""),
        )


@dataclass(frozen=True)
class Claim:
    id: str
    text: str
    source_paths: Tuple[str, ...]
    source_template: str = "{0}"
    risk: str = "descriptive"
    role: str = "fact"
    sensitivity: Sensitivity = Sensitivity.STANDARD
    depiction_permission: str = "metaphor-source"
    allowed_entities: Tuple[str, ...] = ()
    prohibited_inferences: Tuple[str, ...] = ()

    def __post_init__(self) -> None:
        _require_id(self.id, "claim id")
        _require_text(self.text, "claim text")
        _string_tuple(self.source_paths, "claim source_paths", allow_empty=False)
        for path in self.source_paths:
            if not is_canonical_jsonpath(path):
                raise ValueError(
                    "claim source_paths must be canonical original-payload JSONPaths"
                )
        _require_text(self.source_template, "claim source_template")
        fields = []
        try:
            for literal, field_name, format_spec, conversion in Formatter().parse(
                self.source_template
            ):
                if not _literal_is_punctuation_or_whitespace(literal):
                    raise ValueError(
                        "claim source_template literal text must contain punctuation "
                        "or whitespace only"
                    )
                if field_name is None:
                    continue
                if not field_name.isdigit() or format_spec or conversion:
                    raise ValueError(
                        "claim source_template supports positional placeholders only"
                    )
                fields.append(int(field_name))
        except ValueError as exc:
            raise ValueError("invalid claim source_template: %s" % exc) from exc
        if fields != list(range(len(self.source_paths))):
            raise ValueError(
                "claim source_template must bind every source_path exactly once in order"
            )
        if self.risk not in _CLAIM_RISKS:
            raise ValueError("claim risk must be one of: " + ", ".join(sorted(_CLAIM_RISKS)))
        if self.role not in _CLAIM_ROLES:
            raise ValueError("claim role is not supported")
        if not isinstance(self.sensitivity, Sensitivity):
            raise TypeError("claim sensitivity must be a Sensitivity value")
        if (
            self.risk in {"identity", "location"}
            or self.role in {"identity", "location"}
        ) and self.sensitivity is Sensitivity.STANDARD:
            raise ValueError(
                "identity/location claims require sensitive or high-risk sensitivity"
            )
        if self.depiction_permission not in _DEPICTION_PERMISSIONS:
            raise ValueError("claim depiction_permission is not supported")
        _string_tuple(self.allowed_entities, "claim allowed_entities")
        _string_tuple(
            self.prohibited_inferences, "claim prohibited_inferences"
        )

    def to_dict(self) -> Dict[str, Any]:
        return {
            "id": self.id,
            "text": self.text,
            "source_paths": list(self.source_paths),
            "source_template": self.source_template,
            "risk": self.risk,
            "role": self.role,
            "sensitivity": self.sensitivity.value,
            "depiction_permission": self.depiction_permission,
            "allowed_entities": list(self.allowed_entities),
            "prohibited_inferences": list(self.prohibited_inferences),
        }

    @classmethod
    def from_dict(cls, raw: Mapping[str, Any]) -> "Claim":
        return cls(
            id=_string_field(raw, "id"),
            text=_string_field(raw, "text"),
            source_paths=_string_tuple(
                raw.get("source_paths", ()), "claim source_paths", allow_empty=False
            ),
            source_template=_string_field(raw, "source_template", "{0}"),
            risk=_string_field(raw, "risk", "descriptive"),
            role=_string_field(raw, "role", "fact"),
            sensitivity=Sensitivity(_string_field(raw, "sensitivity", "standard")),
            depiction_permission=_string_field(
                raw, "depiction_permission", "metaphor-source"
            ),
            allowed_entities=_string_tuple(
                raw.get("allowed_entities", ()), "claim allowed_entities"
            ),
            prohibited_inferences=_string_tuple(
                raw.get("prohibited_inferences", ()),
                "claim prohibited_inferences",
            ),
        )

    @staticmethod
    def _source_value_text(value: Any) -> str:
        return canonical_source_value(value)

    def compile_source_values(self, values: Sequence[Any]) -> str:
        if len(values) != len(self.source_paths):
            raise ValueError("claim source value count does not match source_paths")
        return self.source_template.format(
            *(self._source_value_text(value) for value in values)
        )


@dataclass(frozen=True)
class Metaphor:
    id: str
    meaning: str
    source_claim_ids: Tuple[str, ...]
    must_not_imply: Tuple[str, ...] = ()

    def __post_init__(self) -> None:
        _require_id(self.id, "metaphor id")
        _require_text(self.meaning, "metaphor meaning")
        _string_tuple(
            self.source_claim_ids, "metaphor source_claim_ids", allow_empty=False
        )
        _string_tuple(self.must_not_imply, "metaphor must_not_imply")

    def to_dict(self) -> Dict[str, Any]:
        return {
            "id": self.id,
            "meaning": self.meaning,
            "source_claim_ids": list(self.source_claim_ids),
            "must_not_imply": list(self.must_not_imply),
        }

    @classmethod
    def from_dict(cls, raw: Mapping[str, Any]) -> "Metaphor":
        return cls(
            id=_string_field(raw, "id"),
            meaning=_string_field(raw, "meaning"),
            source_claim_ids=_string_tuple(
                raw.get("source_claim_ids", ()),
                "metaphor source_claim_ids",
                allow_empty=False,
            ),
            must_not_imply=_string_tuple(
                raw.get("must_not_imply", ()), "metaphor must_not_imply"
            ),
        )


@dataclass(frozen=True)
class TruthContract:
    claims: Tuple[Claim, ...]
    metaphors: Tuple[Metaphor, ...]
    forbidden_depictions: Tuple[str, ...]
    required_disclosures: Tuple[str, ...]
    documentary_boundaries: Tuple[str, ...]

    def __post_init__(self) -> None:
        if not self.claims:
            raise ValueError("TruthContract requires at least one claim")
        if not self.metaphors:
            raise ValueError("TruthContract requires at least one metaphor")
        _string_tuple(
            self.forbidden_depictions,
            "forbidden_depictions",
            allow_empty=False,
        )
        _string_tuple(
            self.required_disclosures,
            "required_disclosures",
            allow_empty=False,
        )
        _string_tuple(
            self.documentary_boundaries,
            "documentary_boundaries",
            allow_empty=False,
        )
        claim_ids = [claim.id for claim in self.claims]
        metaphor_ids = [metaphor.id for metaphor in self.metaphors]
        if len(set(claim_ids)) != len(claim_ids):
            raise ValueError("claim ids must be unique")
        if len(set(metaphor_ids)) != len(metaphor_ids):
            raise ValueError("metaphor ids must be unique")
        if set(claim_ids) & set(metaphor_ids):
            raise ValueError("claim and metaphor ids must use separate namespaces")
        known_claims = set(claim_ids)
        claim_by_id = {claim.id: claim for claim in self.claims}
        for metaphor in self.metaphors:
            missing = set(metaphor.source_claim_ids) - known_claims
            if missing:
                raise ValueError(
                    "metaphor %s references unknown claim ids: %s"
                    % (metaphor.id, ", ".join(sorted(missing)))
                )
            blocked = [
                claim_id
                for claim_id in metaphor.source_claim_ids
                if claim_by_id[claim_id].depiction_permission != "metaphor-source"
            ]
            if blocked:
                raise ValueError(
                    "metaphor %s uses text-only claims: %s"
                    % (metaphor.id, ", ".join(sorted(blocked)))
                )

    @property
    def claim_ids(self) -> Tuple[str, ...]:
        return tuple(claim.id for claim in self.claims)

    @property
    def metaphor_ids(self) -> Tuple[str, ...]:
        return tuple(metaphor.id for metaphor in self.metaphors)

    def to_dict(self) -> Dict[str, Any]:
        return {
            "claims": [claim.to_dict() for claim in self.claims],
            "metaphors": [metaphor.to_dict() for metaphor in self.metaphors],
            "forbidden_depictions": list(self.forbidden_depictions),
            "required_disclosures": list(self.required_disclosures),
            "documentary_boundaries": list(self.documentary_boundaries),
        }

    @classmethod
    def from_dict(cls, raw: Mapping[str, Any]) -> "TruthContract":
        return cls(
            claims=tuple(Claim.from_dict(value) for value in raw.get("claims", ())),
            metaphors=tuple(
                Metaphor.from_dict(value) for value in raw.get("metaphors", ())
            ),
            forbidden_depictions=_string_tuple(
                raw.get("forbidden_depictions", ()),
                "forbidden_depictions",
                allow_empty=False,
            ),
            required_disclosures=_string_tuple(
                raw.get("required_disclosures", ()),
                "required_disclosures",
                allow_empty=False,
            ),
            documentary_boundaries=_string_tuple(
                raw.get("documentary_boundaries", ()),
                "documentary_boundaries",
                allow_empty=False,
            ),
        )


@dataclass(frozen=True)
class ContentPartition:
    native_text_claim_ids: Tuple[str, ...]
    deterministic_overlay_claim_ids: Tuple[str, ...]
    generated_metaphor_ids: Tuple[str, ...]
    allowed_shared_claim_ids: Tuple[str, ...] = ()

    def __post_init__(self) -> None:
        _string_tuple(
            self.native_text_claim_ids,
            "native_text_claim_ids",
            allow_empty=False,
        )
        _string_tuple(
            self.deterministic_overlay_claim_ids,
            "deterministic_overlay_claim_ids",
        )
        _string_tuple(
            self.generated_metaphor_ids,
            "generated_metaphor_ids",
            allow_empty=False,
        )
        _string_tuple(self.allowed_shared_claim_ids, "allowed_shared_claim_ids")

    def validate_against(self, truth: TruthContract) -> None:
        known_claims = set(truth.claim_ids)
        known_metaphors = set(truth.metaphor_ids)
        factual_ids = set(self.native_text_claim_ids) | set(
            self.deterministic_overlay_claim_ids
        )
        unknown_claims = factual_ids - known_claims
        if unknown_claims:
            raise ValueError(
                "ContentPartition references unknown claim ids: "
                + ", ".join(sorted(unknown_claims))
            )
        unassigned_claims = known_claims - factual_ids
        if unassigned_claims:
            raise ValueError(
                "every factual claim must be assigned to native text or "
                "deterministic overlay: " + ", ".join(sorted(unassigned_claims))
            )
        unknown_metaphors = set(self.generated_metaphor_ids) - known_metaphors
        if unknown_metaphors:
            raise ValueError(
                "ContentPartition references unknown metaphor ids: "
                + ", ".join(sorted(unknown_metaphors))
            )
        shared = set(self.native_text_claim_ids) & set(
            self.deterministic_overlay_claim_ids
        )
        allowed = set(self.allowed_shared_claim_ids)
        if shared != allowed:
            raise ValueError(
                "allowed_shared_claim_ids must exactly declare native/overlay overlap"
            )
        if not allowed <= known_claims:
            raise ValueError("allowed_shared_claim_ids must reference known claims")

    def to_dict(self) -> Dict[str, Any]:
        return {
            "native_text_claim_ids": list(self.native_text_claim_ids),
            "deterministic_overlay_claim_ids": list(
                self.deterministic_overlay_claim_ids
            ),
            "generated_metaphor_ids": list(self.generated_metaphor_ids),
            "allowed_shared_claim_ids": list(self.allowed_shared_claim_ids),
        }

    @classmethod
    def from_dict(cls, raw: Mapping[str, Any]) -> "ContentPartition":
        return cls(
            native_text_claim_ids=_string_tuple(
                raw.get("native_text_claim_ids", ()),
                "native_text_claim_ids",
                allow_empty=False,
            ),
            deterministic_overlay_claim_ids=_string_tuple(
                raw.get("deterministic_overlay_claim_ids", ()),
                "deterministic_overlay_claim_ids",
            ),
            generated_metaphor_ids=_string_tuple(
                raw.get("generated_metaphor_ids", ()),
                "generated_metaphor_ids",
                allow_empty=False,
            ),
            allowed_shared_claim_ids=_string_tuple(
                raw.get("allowed_shared_claim_ids", ()),
                "allowed_shared_claim_ids",
            ),
        )


@dataclass(frozen=True)
class SceneBeat:
    id: str
    description: str
    metaphor_ids: Tuple[str, ...]
    prompt_excerpts: Tuple[str, ...] = ()
    depiction_mode: str = "symbolic"

    def __post_init__(self) -> None:
        _require_id(self.id, "scene beat id")
        _require_text(self.description, "scene beat description")
        _string_tuple(self.metaphor_ids, "scene beat metaphor_ids", allow_empty=False)
        _string_tuple(self.prompt_excerpts, "scene beat prompt_excerpts")
        if len(set(self.prompt_excerpts)) != len(self.prompt_excerpts):
            raise ValueError("SceneBeat prompt_excerpts must be unique")
        if any(
            excerpt != excerpt.strip() or not _normalized_text(excerpt)
            for excerpt in self.prompt_excerpts
        ):
            raise ValueError(
                "SceneBeat prompt_excerpts must be trimmed searchable text"
            )
        if self.depiction_mode not in ("symbolic", "editorial"):
            raise ValueError("SceneBeat depiction_mode must be symbolic or editorial")

    def to_dict(self) -> Dict[str, Any]:
        return {
            "id": self.id,
            "description": self.description,
            "metaphor_ids": list(self.metaphor_ids),
            "prompt_excerpts": list(self.prompt_excerpts),
            "depiction_mode": self.depiction_mode,
        }

    @classmethod
    def from_dict(cls, raw: Mapping[str, Any]) -> "SceneBeat":
        if "claim_ids" in raw or "bindings" in raw:
            raise ValueError("SceneBeat accepts metaphor_ids only")
        if "prompt_excerpt" in raw:
            raise ValueError("SceneBeat requires plural prompt_excerpts")
        return cls(
            id=_string_field(raw, "id"),
            description=_string_field(raw, "description"),
            metaphor_ids=_string_tuple(
                raw.get("metaphor_ids", ()),
                "scene beat metaphor_ids",
                allow_empty=False,
            ),
            prompt_excerpts=_string_tuple(
                raw.get("prompt_excerpts", ()),
                "scene beat prompt_excerpts",
            ),
            depiction_mode=_string_field(raw, "depiction_mode", "symbolic"),
        )


@dataclass(frozen=True)
class DisclosureMitigation:
    id: str
    source_id: str
    prohibited_inference: str
    negating_excerpt: str

    def __post_init__(self) -> None:
        _require_id(self.id, "disclosure mitigation id")
        _require_id(self.source_id, "disclosure mitigation source_id")
        _require_text(
            self.prohibited_inference,
            "disclosure mitigation prohibited_inference",
        )
        _require_text(
            self.negating_excerpt,
            "disclosure mitigation negating_excerpt",
        )
        if _COMPOUND_INFERENCE_RE.search(self.prohibited_inference):
            raise ValueError(
                "disclosure mitigation prohibited_inference must be one atomic "
                "risk; split compound inferences into separate mitigations"
            )

    def to_dict(self) -> Dict[str, str]:
        return {
            "id": self.id,
            "source_id": self.source_id,
            "prohibited_inference": self.prohibited_inference,
            "negating_excerpt": self.negating_excerpt,
        }

    @classmethod
    def from_dict(cls, raw: Mapping[str, Any]) -> "DisclosureMitigation":
        return cls(
            id=_string_field(raw, "id"),
            source_id=_string_field(raw, "source_id"),
            prohibited_inference=_string_field(raw, "prohibited_inference"),
            negating_excerpt=_string_field(raw, "negating_excerpt"),
        )


@dataclass(frozen=True)
class TextPolicy:
    in_model_text: str
    deterministic_overlay_claim_ids: Tuple[str, ...]
    disclosure: str
    disclosure_mitigations: Tuple[DisclosureMitigation, ...] = ()

    def __post_init__(self) -> None:
        if self.in_model_text != "forbidden":
            raise ValueError("in_model_text must be 'forbidden'")
        _string_tuple(
            self.deterministic_overlay_claim_ids,
            "TextPolicy deterministic_overlay_claim_ids",
        )
        _require_text(self.disclosure, "AI disclosure")
        if not _GENERATED_MEDIA_DISCLOSURE_RE.search(self.disclosure):
            raise ValueError(
                "AI disclosure must start with a controlled generated-media "
                "label (AI illustration/comic/animation/video or the Chinese "
                "equivalent)"
            )
        if not all(
            isinstance(item, DisclosureMitigation)
            for item in self.disclosure_mitigations
        ):
            raise TypeError(
                "TextPolicy disclosure_mitigations entries must be "
                "DisclosureMitigation values"
            )

    def to_dict(self) -> Dict[str, Any]:
        result: Dict[str, Any] = {
            "in_model_text": self.in_model_text,
            "deterministic_overlay_claim_ids": list(
                self.deterministic_overlay_claim_ids
            ),
            "disclosure": self.disclosure,
        }
        if self.disclosure_mitigations:
            result["disclosure_mitigations"] = [
                mitigation.to_dict()
                for mitigation in self.disclosure_mitigations
            ]
        return result

    @classmethod
    def from_dict(cls, raw: Mapping[str, Any]) -> "TextPolicy":
        raw_mitigations = raw.get("disclosure_mitigations", ())
        if isinstance(raw_mitigations, str) or not isinstance(
            raw_mitigations,
            (list, tuple),
        ):
            raise TypeError("TextPolicy disclosure_mitigations must be an array")
        if not all(isinstance(item, Mapping) for item in raw_mitigations):
            raise TypeError(
                "TextPolicy disclosure_mitigations entries must be objects"
            )
        return cls(
            in_model_text=_string_field(raw, "in_model_text", ""),
            deterministic_overlay_claim_ids=_string_tuple(
                raw.get("deterministic_overlay_claim_ids", ()),
                "TextPolicy deterministic_overlay_claim_ids",
            ),
            disclosure=_string_field(raw, "disclosure", ""),
            disclosure_mitigations=tuple(
                DisclosureMitigation.from_dict(item)
                for item in raw_mitigations
            ),
        )


class GenerationKind(str, Enum):
    EDITORIAL_COMIC = "editorial-comic"
    EDITORIAL_ILLUSTRATION = "editorial-illustration"
    EDITORIAL_MOTION = "editorial-motion"
    ILLUSTRATED_INFOGRAPHIC = "illustrated-infographic"
    HYBRID_MOTION = "hybrid-motion"


def compile_model_facing_fields(
    *,
    prompt: str,
    negative_prompt: str,
    truth_contract: TruthContract,
    content_partition: ContentPartition,
    scene_beats: Sequence[SceneBeat],
    style_bible: StyleBible,
) -> Dict[str, str]:
    """Compile the exact text surfaces covered by the independent entity audit."""

    generated_ids = set(content_partition.generated_metaphor_ids)
    prompt_ranges = []
    prompt_excerpt_fields = {}
    for beat in scene_beats:
        for index, excerpt in enumerate(beat.prompt_excerpts):
            if prompt.count(excerpt) != 1:
                raise ValueError(
                    "SceneBeat prompt excerpt must occur literally once in prompt: "
                    + beat.id
                )
            start = prompt.find(excerpt)
            end = start + len(excerpt)
            label = "prompt_excerpts[%s][%d]" % (beat.id, index)
            prompt_ranges.append((start, end, label))
            prompt_excerpt_fields[label] = excerpt
    prompt_ranges.sort()
    for previous, current in zip(prompt_ranges, prompt_ranges[1:]):
        if current[0] < previous[1]:
            raise ValueError("SceneBeat prompt excerpts must not overlap")
    prompt_global_parts = []
    cursor = 0
    for start, end, label in prompt_ranges:
        prompt_global_parts.append(prompt[cursor:start])
        prompt_global_parts.append("[[%s]]" % label)
        cursor = end
    prompt_global_parts.append(prompt[cursor:])
    fields = {
        "prompt.global": "".join(prompt_global_parts),
        **prompt_excerpt_fields,
        "negative_prompt": negative_prompt,
        "style_bible.style": style_bible.style,
        **{
            "style_bible.palette[%d]" % index: value
            for index, value in enumerate(style_bible.palette)
        },
        **{
            "style_bible.continuity_keys[%d]" % index: value
            for index, value in enumerate(style_bible.continuity_keys)
        },
        **{
            "scene_beats[%s]" % beat.id: beat.description
            for beat in scene_beats
        },
        **{
            "metaphors[%s]" % metaphor.id: metaphor.meaning
            for metaphor in truth_contract.metaphors
            if metaphor.id in generated_ids
        },
    }
    return fields


@dataclass(frozen=True)
class GenerationSpec:
    representation_role: RepresentationRole
    kind: GenerationKind
    aspect_ratio: str
    prompt: str
    negative_prompt: str
    truth_contract: TruthContract
    content_partition: ContentPartition
    scene_beats: Tuple[SceneBeat, ...]
    text_policy: TextPolicy
    layout: Layout
    style_bible: StyleBible
    model_entity_audit: ModelEntityAudit
    required_capabilities: Tuple[str, ...]
    sensitivity: Sensitivity
    tone: Tone
    latency_budget_ms: int
    model_entity_inventory: Tuple[ModelEntityBinding, ...] = ()
    reference_assets: Tuple[ReferenceAsset, ...] = ()
    minimum_complementarity_score: int = 70
    minimum_mobile_score: int = 70
    candidate_count: int = 3
    max_generation_rounds: int = 2
    provider_prompt_mode: str = "separate-negative"
    version: str = "1.0"

    def __post_init__(self) -> None:
        if self.version != "1.0":
            raise ValueError("unsupported GenerationSpec version")
        if self.representation_role not in (
            RepresentationRole.EDITORIAL,
            RepresentationRole.HYBRID,
        ):
            raise ValueError("GenerationSpec requires editorial or hybrid representation")
        editorial_kinds = {
            GenerationKind.EDITORIAL_COMIC,
            GenerationKind.EDITORIAL_ILLUSTRATION,
            GenerationKind.EDITORIAL_MOTION,
        }
        hybrid_kinds = {
            GenerationKind.ILLUSTRATED_INFOGRAPHIC,
            GenerationKind.HYBRID_MOTION,
        }
        if (
            self.representation_role is RepresentationRole.EDITORIAL
            and self.kind not in editorial_kinds
        ) or (
            self.representation_role is RepresentationRole.HYBRID
            and self.kind not in hybrid_kinds
        ):
            raise ValueError("GenerationSpec kind conflicts with representation_role")
        if self.kind is GenerationKind.HYBRID_MOTION:
            raise ValueError(
                "hybrid-motion is unsupported until a deterministic motion "
                "compositor and release gate are available"
            )
        match = re.fullmatch(r"([1-9][0-9]*):([1-9][0-9]*)", self.aspect_ratio)
        if match is None:
            raise ValueError("aspect_ratio must use positive W:H integers")
        _require_text(self.prompt, "generation prompt")
        if not isinstance(self.negative_prompt, str):
            raise TypeError("negative prompt must be a string")
        if self.provider_prompt_mode not in _PROVIDER_PROMPT_MODES:
            raise ValueError(
                "provider_prompt_mode must be separate-negative or single-field"
            )
        generated_metaphor_ids = set(
            self.content_partition.generated_metaphor_ids
        )
        generated_metaphors = tuple(
            metaphor
            for metaphor in self.truth_contract.metaphors
            if metaphor.id in generated_metaphor_ids
        )
        generated_source_claim_ids = {
            claim_id
            for metaphor in generated_metaphors
            for claim_id in metaphor.source_claim_ids
        }
        scoped_allowed_entities = tuple(
            entity
            for claim in self.truth_contract.claims
            if claim.id in generated_source_claim_ids
            and claim.depiction_permission == "metaphor-source"
            for entity in claim.allowed_entities
        )
        claim_by_id = {claim.id: claim for claim in self.truth_contract.claims}
        metaphor_by_id = {
            metaphor.id: metaphor for metaphor in generated_metaphors
        }
        inventory_surfaces = []
        inventory_bindings: Dict[str, ModelEntityBinding] = {}
        for binding in self.model_entity_inventory:
            if not isinstance(binding, ModelEntityBinding):
                raise TypeError(
                    "model_entity_inventory entries must be ModelEntityBinding values"
                )
            metaphor = metaphor_by_id.get(binding.metaphor_id)
            if metaphor is None:
                raise ValueError(
                    "model entity binding must reference a generated metaphor"
                )
            if binding.source_claim_id not in metaphor.source_claim_ids:
                raise ValueError(
                    "model entity binding source claim is not owned by its metaphor"
                )
            claim = claim_by_id.get(binding.source_claim_id)
            if claim is None or claim.depiction_permission != "metaphor-source":
                raise ValueError(
                    "model entity binding source claim cannot authorize depiction"
                )
            normalized_surface = _normalized_text(binding.surface)
            if binding.depiction_intent == "include" and normalized_surface not in {
                _normalized_text(entity) for entity in claim.allowed_entities
            }:
                raise ValueError(
                    "included model entity surface must exactly match its source claim "
                    "allowed_entities"
                )
            if binding.depiction_intent == "exclude":
                if binding.authorization_source_paths:
                    raise ValueError(
                        "excluded model entities cannot claim source authorization paths"
                    )
            elif binding.entity_class == "symbol":
                if binding.authorization_source_paths:
                    raise ValueError(
                        "symbol entities must not claim source authorization paths"
                    )
            else:
                required_role = _PROTECTED_ENTITY_ROLES[binding.entity_class]
                if claim.role != required_role:
                    raise ValueError(
                        "protected model entity class %s requires a %s claim"
                        % (binding.entity_class, required_role)
                    )
                if not binding.authorization_source_paths:
                    raise ValueError(
                        "protected model entities require authorization_source_paths"
                    )
                if not set(binding.authorization_source_paths).issubset(
                    set(claim.source_paths)
                ):
                    raise ValueError(
                        "model entity authorization paths must belong to its source claim"
                    )
                if not model_entity_surface_occurs(claim.text, binding.surface):
                    raise ValueError(
                        "protected model entity must occur in its source-bound claim text"
                    )
            inventory_surfaces.append(binding.surface)
            inventory_bindings[normalized_surface] = binding
        normalized_inventory = [_normalized_text(item) for item in inventory_surfaces]
        if len(set(normalized_inventory)) != len(normalized_inventory):
            raise ValueError("model_entity_inventory surfaces must be unique")
        model_fields = compile_model_facing_fields(
            prompt=self.prompt,
            negative_prompt=self.negative_prompt,
            truth_contract=self.truth_contract,
            content_partition=self.content_partition,
            scene_beats=self.scene_beats,
            style_bible=self.style_bible,
        )
        positive_model_fields = {
            label: value
            for label, value in model_fields.items()
            if label != "negative_prompt"
        }
        unowned_global_mentions = set()
        unowned_prompt_mentions = set()
        invalid_prompt_excerpts = {
            "%s[%d]" % (beat.id, index)
            for beat in self.scene_beats
            for index, excerpt in enumerate(beat.prompt_excerpts)
            if not _prompt_excerpt_is_unique_bounded_segment(
                self.prompt,
                excerpt,
            )
        }
        if invalid_prompt_excerpts:
            raise ValueError(
                "each SceneBeat prompt excerpt must be one unique, verbatim, "
                "complete sentence or complete trimmed line: "
                + ", ".join(sorted(invalid_prompt_excerpts))
            )
        repeated_excerpt_entities = set()
        for binding in self.model_entity_inventory:
            if binding.depiction_intent != "include":
                continue
            for label, value in positive_model_fields.items():
                if label.startswith("style_bible.") and model_entity_surface_occurs(
                    value,
                    binding.surface,
                ):
                    unowned_global_mentions.add(
                        "%s@%s" % (binding.surface, label)
                    )

            prompt_occurrences = _model_entity_occurrence_spans(
                self.prompt,
                binding.surface,
            )
            if not prompt_occurrences:
                continue
            beat_ranges = []
            for beat in self.scene_beats:
                for excerpt in beat.prompt_excerpts:
                    if len(
                        _model_entity_occurrence_spans(
                            excerpt,
                            binding.surface,
                        )
                    ) > 1:
                        repeated_excerpt_entities.add(binding.surface)
                    for start, end in _model_entity_occurrence_spans(
                        self.prompt,
                        excerpt,
                    ):
                        beat_ranges.append((start, end, beat))
            for entity_start, entity_end in prompt_occurrences:
                owners = [
                    beat
                    for start, end, beat in beat_ranges
                    if start <= entity_start and entity_end <= end
                ]
                if not owners or any(
                    beat.metaphor_ids != (binding.metaphor_id,)
                    for beat in owners
                ):
                    unowned_prompt_mentions.add(binding.surface)
        if repeated_excerpt_entities:
            raise ValueError(
                "one prompt excerpt cannot repeat a model entity surface: "
                + ", ".join(sorted(repeated_excerpt_entities))
            )
        if unowned_global_mentions:
            raise ValueError(
                "model entity occurs in an unowned global style field: "
                + ", ".join(sorted(unowned_global_mentions))
            )
        if unowned_prompt_mentions:
            raise ValueError(
                "model entity prompt occurrence lacks an exact single-metaphor "
                "SceneBeat owner: "
                + ", ".join(sorted(unowned_prompt_mentions))
            )
        scoped_mentions = {
            entity
            for entity in scoped_allowed_entities
            if any(
                model_entity_surface_occurs(value, entity)
                for value in model_fields.values()
            )
        }
        missing_inventory = {
            entity
            for entity in scoped_mentions
            if _normalized_text(entity) not in set(normalized_inventory)
        }
        stale_inventory = {
            binding.surface
            for binding in self.model_entity_inventory
            if (
                binding.depiction_intent == "include"
                and not any(
                    model_entity_surface_occurs(value, binding.surface)
                    for value in positive_model_fields.values()
                )
            )
            or (
                binding.depiction_intent == "exclude"
                and not model_entity_surface_occurs(
                    self.negative_prompt,
                    binding.surface,
                )
            )
        }
        contradictory_inventory = {
            binding.surface
            for binding in self.model_entity_inventory
            if (
                any(
                    model_entity_surface_occurs(value, binding.surface)
                    for value in positive_model_fields.values()
                )
                and model_entity_surface_occurs(
                    self.negative_prompt,
                    binding.surface,
                )
            )
            or (
                binding.depiction_intent == "exclude"
                and any(
                    model_entity_surface_occurs(value, binding.surface)
                    for value in positive_model_fields.values()
                )
            )
        }
        if missing_inventory:
            raise ValueError(
                "model-facing allowed entity mentions require model_entity_inventory: "
                + ", ".join(sorted(missing_inventory))
            )
        if stale_inventory:
            raise ValueError(
                "model_entity_inventory contains unused surfaces: "
                + ", ".join(sorted(stale_inventory))
            )
        if contradictory_inventory:
            raise ValueError(
                "model entities must not conflict between positive and negative fields: "
                + ", ".join(sorted(contradictory_inventory))
            )
        forbidden_inventory = {
            binding.surface
            for binding in self.model_entity_inventory
            if binding.depiction_intent == "include"
            for forbidden in self.truth_contract.forbidden_depictions
            if model_entity_surface_occurs(forbidden, binding.surface)
            or model_entity_surface_occurs(binding.surface, forbidden)
        }
        forbidden_positive_fields = {
            "%s=%s" % (label, forbidden)
            for label, value in positive_model_fields.items()
            for forbidden in self.truth_contract.forbidden_depictions
            if model_entity_surface_occurs(value, forbidden)
        }
        if forbidden_inventory or forbidden_positive_fields:
            details = sorted(forbidden_inventory | forbidden_positive_fields)
            raise ValueError(
                "truth-contract forbidden depictions override positive model content: "
                + ", ".join(details)
            )
        documentary_fields = [
            label
            for label, value in positive_model_fields.items()
            if _requests_documentary_look(value)
        ]
        if documentary_fields:
            raise ValueError(
                "model-facing fields must not request documentary-looking media: "
                + ", ".join(documentary_fields)
            )
        negative_instruction_fields = [
            label
            for label, value in positive_model_fields.items()
            if _POSITIVE_NEGATION_RE.search(value)
        ]
        if negative_instruction_fields:
            raise ValueError(
                "positive model-facing fields must move exclusions to negative_prompt: "
                + ", ".join(negative_instruction_fields)
            )
        leaked_claims = [
            claim.id
            for claim in self.truth_contract.claims
            if any(
                model_entity_surface_occurs(value, claim.text)
                for value in model_fields.values()
            )
            and not any(
                binding.entity_class != "symbol"
                and binding.source_claim_id == claim.id
                and _normalized_text(binding.surface) == _normalized_text(claim.text)
                for binding in self.model_entity_inventory
            )
        ]
        if leaked_claims:
            raise ValueError(
                "model-facing fields contain exact claim text: "
                + ", ".join(leaked_claims)
            )
        named_phrase_leaks = [
            "%s:%s=%s" % (label, claim.id, phrase)
            for label, value in model_fields.items()
            for claim in self.truth_contract.claims
            for phrase in _named_claim_prompt_leaks(claim, _normalized_text(value))
        ]
        if named_phrase_leaks:
            raise ValueError(
                "model-facing fields contain source-derived identity/location phrases: "
                + ", ".join(named_phrase_leaks)
            )
        def cue_has_typed_binding(cue_class: str, phrase: str) -> bool:
            return any(
                binding.entity_class != "symbol"
                and (
                    cue_class == "protected"
                    or binding.entity_class == cue_class
                )
                and model_entity_surface_occurs(binding.surface, phrase)
                for binding in self.model_entity_inventory
            )

        undeclared_entities = [
            "%s=%s:%s" % (label, cue_class, phrase)
            for label, value in model_fields.items()
            for cue_class, phrase in _prompt_entity_cues(value)
            if not cue_has_typed_binding(cue_class, phrase)
        ]
        if undeclared_entities:
            raise ValueError(
                "model-facing fields contain undeclared person/location cues: "
                + ", ".join(undeclared_entities)
            )
        prohibited_phrases = tuple(
            phrase
            for claim in self.truth_contract.claims
            for phrase in claim.prohibited_inferences
        ) + tuple(
            phrase
            for metaphor in generated_metaphors
            for phrase in metaphor.must_not_imply
        )
        prohibited_model_fields = [
            "%s=%s" % (label, phrase)
            for label, value in positive_model_fields.items()
            for phrase in prohibited_phrases
            if _normalized_text(phrase)
            and _normalized_text(phrase) in _normalized_text(value)
        ]
        if prohibited_model_fields:
            raise ValueError(
                "model-facing fields contain prohibited inferences: "
                + ", ".join(prohibited_model_fields)
            )
        if not isinstance(self.model_entity_audit, ModelEntityAudit):
            raise TypeError("model_entity_audit must be a ModelEntityAudit")
        if dict(self.model_entity_audit.audited_model_fields) != model_fields:
            raise ValueError(
                "model entity audit must cover the exact current model-facing fields"
            )
        audited_entity_classes = {
            _normalized_text(item.surface): (
                item.entity_class,
                item.depiction_intent,
                item.occurrence_fields,
            )
            for item in self.model_entity_audit.detected_entities
        }
        inventory_entity_classes = {
            _normalized_text(binding.surface): (
                binding.entity_class,
                binding.depiction_intent,
                model_entity_occurrence_fields(model_fields, binding.surface),
            )
            for binding in self.model_entity_inventory
        }
        if audited_entity_classes != inventory_entity_classes:
            raise ValueError(
                "model entity audit surfaces, classes, intents, and occurrence fields "
                "must exactly match model_entity_inventory"
            )
        audited_by_surface = {
            _normalized_text(item.surface): item
            for item in self.model_entity_audit.detected_entities
        }
        scene_beats_by_id = {beat.id: beat for beat in self.scene_beats}
        for binding in self.model_entity_inventory:
            if binding.depiction_intent != "include":
                continue
            detection = audited_by_surface[_normalized_text(binding.surface)]
            for label, audited_metaphor_id in detection.field_metaphor_bindings:
                if audited_metaphor_id != binding.metaphor_id:
                    raise ValueError(
                        "model entity field occurrence is attributed to an unrelated metaphor: "
                        + binding.surface
                    )
                excerpt_match = re.fullmatch(
                    r"prompt_excerpts\[([^\]]+)\]\[([0-9]+)\]",
                    label,
                )
                if excerpt_match:
                    beat = scene_beats_by_id.get(excerpt_match.group(1))
                    index = int(excerpt_match.group(2))
                    if (
                        beat is None
                        or index >= len(beat.prompt_excerpts)
                        or beat.metaphor_ids != (audited_metaphor_id,)
                    ):
                        raise ValueError(
                            "model entity prompt excerpt lacks one exact audited metaphor: "
                            + binding.surface
                        )
                elif label.startswith("scene_beats[") and label.endswith("]"):
                    beat_id = label[len("scene_beats[") : -1]
                    beat = scene_beats_by_id.get(beat_id)
                    if beat is None or beat.metaphor_ids != (audited_metaphor_id,):
                        raise ValueError(
                            "model entity scene occurrence lacks one exact audited metaphor: "
                            + binding.surface
                        )
                elif label.startswith("metaphors[") and label.endswith("]"):
                    metaphor_id = label[len("metaphors[") : -1]
                    if metaphor_id != audited_metaphor_id:
                        raise ValueError(
                            "model entity occurrence is bound to an unrelated metaphor: "
                            + binding.surface
                        )
        if self.layout.panel_count != len(self.scene_beats):
            raise ValueError("layout.panel_count must equal the number of SceneBeats")
        _string_tuple(
            self.required_capabilities,
            "required_capabilities",
            allow_empty=False,
        )
        unknown_capabilities = set(self.required_capabilities) - _CAPABILITY_WHITELIST
        if unknown_capabilities:
            raise ValueError(
                "unsupported required_capabilities: "
                + ", ".join(sorted(unknown_capabilities))
            )
        expected_generator = "video_generator" if self.is_motion else "image_generator"
        baseline_capabilities = {
            "llm_planner",
            expected_generator,
            "vision_critic",
            "ocr",
        }
        missing_capabilities = baseline_capabilities - set(self.required_capabilities)
        if missing_capabilities:
            raise ValueError(
                "required_capabilities missing generation gates: "
                + ", ".join(sorted(missing_capabilities))
            )
        reference_ids = [asset.id for asset in self.reference_assets]
        if len(set(reference_ids)) != len(reference_ids):
            raise ValueError("reference asset ids must be unique")
        if self.reference_assets and "reference_images" not in self.required_capabilities:
            raise ValueError("reference assets require the reference_images capability")
        reference_role_classes = {
            "character": {"person"},
            "location": {"location"},
            "brand": {"brand", "logo"},
        }
        reference_audit_runs = []
        for asset in self.reference_assets:
            required_classes = reference_role_classes.get(asset.role)
            detected_classes = {
                item.entity_class for item in asset.entity_audit.detected_entities
            }
            if required_classes is not None and not (
                required_classes & detected_classes
            ):
                raise ValueError(
                    "reference role %s requires a matching protected entity audit"
                    % asset.role
                )
            for detected in asset.entity_audit.detected_entities:
                binding = inventory_bindings.get(
                    _normalized_text(detected.surface)
                )
                if (
                    binding is None
                    or binding.depiction_intent != "include"
                    or binding.entity_class != detected.entity_class
                ):
                    raise ValueError(
                        "reference protected entity lacks an exact typed, source-authorized model binding"
                    )
            reference_audit_runs.append(asset.entity_audit.run_id)
        if len(set(reference_audit_runs)) != len(reference_audit_runs):
            raise ValueError("reference entity audit run_ids must be unique")
        if self.model_entity_audit.run_id in set(reference_audit_runs):
            raise ValueError(
                "reference entity audits must be independent from the model text entity audit"
            )
        if not isinstance(self.sensitivity, Sensitivity):
            raise TypeError("sensitivity must be a Sensitivity value")
        if not isinstance(self.tone, Tone):
            raise TypeError("tone must be a Tone value")
        if self.sensitivity is Sensitivity.HIGH_RISK and self.tone is not Tone.SOLEMN:
            raise ValueError("high-risk generation requires solemn tone")
        sensitivity_rank = {
            Sensitivity.STANDARD: 0,
            Sensitivity.SENSITIVE: 1,
            Sensitivity.HIGH_RISK: 2,
        }
        if any(
            sensitivity_rank[claim.sensitivity] > sensitivity_rank[self.sensitivity]
            for claim in self.truth_contract.claims
        ):
            raise ValueError("GenerationSpec sensitivity understates a source claim")
        if isinstance(self.latency_budget_ms, bool) or not isinstance(
            self.latency_budget_ms, int
        ):
            raise TypeError("latency_budget_ms must be an integer")
        if self.latency_budget_ms < 0:
            raise ValueError("latency_budget_ms must be non-negative")
        for name, score in (
            ("minimum_complementarity_score", self.minimum_complementarity_score),
            ("minimum_mobile_score", self.minimum_mobile_score),
        ):
            if isinstance(score, bool) or not isinstance(score, int):
                raise TypeError("%s must be an integer" % name)
            if not 0 <= score <= 100:
                raise ValueError("%s must be between 0 and 100" % name)
        if isinstance(self.candidate_count, bool) or not isinstance(
            self.candidate_count, int
        ):
            raise TypeError("candidate_count must be an integer")
        if not 2 <= self.candidate_count <= 4:
            raise ValueError("candidate_count must be between 2 and 4")
        if isinstance(self.max_generation_rounds, bool) or not isinstance(
            self.max_generation_rounds, int
        ):
            raise TypeError("max_generation_rounds must be an integer")
        if not 1 <= self.max_generation_rounds <= 2:
            raise ValueError("max_generation_rounds must be between 1 and 2")
        if not self.scene_beats:
            raise ValueError("GenerationSpec requires at least one SceneBeat")
        if len(self.scene_beats) > 12:
            raise ValueError("GenerationSpec supports at most 12 SceneBeats")
        beat_ids = [beat.id for beat in self.scene_beats]
        if len(set(beat_ids)) != len(beat_ids):
            raise ValueError("SceneBeat ids must be unique")
        self.content_partition.validate_against(self.truth_contract)
        known_metaphors = set(self.truth_contract.metaphor_ids)
        bound_metaphors = set()
        for beat in self.scene_beats:
            unknown = set(beat.metaphor_ids) - known_metaphors
            if unknown:
                raise ValueError(
                    "SceneBeat %s binds non-metaphor ids: %s"
                    % (beat.id, ", ".join(sorted(unknown)))
                )
            bound_metaphors.update(beat.metaphor_ids)
        if bound_metaphors != set(self.content_partition.generated_metaphor_ids):
            raise ValueError(
                "SceneBeats must bind exactly ContentPartition.generated_metaphor_ids"
            )
        if (
            self.text_policy.deterministic_overlay_claim_ids
            != self.content_partition.deterministic_overlay_claim_ids
        ):
            raise ValueError(
                "TextPolicy overlay claims must match ContentPartition overlay claims"
            )
        if (
            self.representation_role is RepresentationRole.EDITORIAL
            and self.content_partition.deterministic_overlay_claim_ids
        ):
            raise ValueError(
                "editorial generation cannot own deterministic overlay claims; "
                "use hybrid representation"
            )
        if (
            self.representation_role is RepresentationRole.HYBRID
            and not self.content_partition.deterministic_overlay_claim_ids
        ):
            raise ValueError(
                "hybrid generation requires at least one deterministic overlay claim"
            )
        if self.text_policy.disclosure not in self.truth_contract.required_disclosures:
            raise ValueError("TextPolicy disclosure must be required by TruthContract")
        mitigation_ids = [
            mitigation.id
            for mitigation in self.text_policy.disclosure_mitigations
        ]
        if len(set(mitigation_ids)) != len(mitigation_ids):
            raise ValueError("disclosure mitigation ids must be unique")
        mitigation_pairs = [
            (mitigation.source_id, mitigation.prohibited_inference)
            for mitigation in self.text_policy.disclosure_mitigations
        ]
        if len(set(mitigation_pairs)) != len(mitigation_pairs):
            raise ValueError(
                "disclosure mitigation source/inference pairs must be unique"
            )
        if self.text_policy.disclosure_mitigations and (
            self.representation_role is not RepresentationRole.HYBRID
            or not self.content_partition.deterministic_overlay_claim_ids
        ):
            raise ValueError(
                "disclosure mitigations require hybrid representation with "
                "deterministic overlay claims"
            )
        generated_metaphor_by_id = {
            metaphor.id: metaphor for metaphor in generated_metaphors
        }
        for mitigation in self.text_policy.disclosure_mitigations:
            if mitigation.source_id in generated_metaphor_by_id:
                allowed_inferences = generated_metaphor_by_id[
                    mitigation.source_id
                ].must_not_imply
            elif mitigation.source_id in generated_source_claim_ids:
                allowed_inferences = claim_by_id[
                    mitigation.source_id
                ].prohibited_inferences
            else:
                raise ValueError(
                    "disclosure mitigation source_id must reference a generated "
                    "metaphor or one of its source claims: "
                    + mitigation.source_id
                )
            if mitigation.prohibited_inference not in allowed_inferences:
                raise ValueError(
                    "disclosure mitigation prohibited_inference must exactly match "
                    "its source contract: %s/%s"
                    % (
                        mitigation.source_id,
                        mitigation.prohibited_inference,
                    )
                )
            if mitigation.negating_excerpt not in self.text_policy.disclosure:
                raise ValueError(
                    "disclosure mitigation negating_excerpt must be an exact "
                    "nonempty substring of disclosure"
                )
            if not (
                _EXPLICIT_ENGLISH_NEGATION_RE.search(
                    mitigation.negating_excerpt
                )
                or any(
                    marker in mitigation.negating_excerpt
                    for marker in _EXPLICIT_CHINESE_NEGATIONS
                )
            ):
                raise ValueError(
                    "disclosure mitigation negating_excerpt must contain an "
                    "explicit negation"
                )

    @property
    def is_motion(self) -> bool:
        return self.kind in (
            GenerationKind.EDITORIAL_MOTION,
            GenerationKind.HYBRID_MOTION,
        )

    def to_dict(self) -> Dict[str, Any]:
        return {
            "version": self.version,
            "representation_role": self.representation_role.value,
            "kind": self.kind.value,
            "aspect_ratio": self.aspect_ratio,
            "prompt": self.prompt,
            "negative_prompt": self.negative_prompt,
            "provider_prompt_mode": self.provider_prompt_mode,
            "candidate_count": self.candidate_count,
            "max_generation_rounds": self.max_generation_rounds,
            "truth_contract": self.truth_contract.to_dict(),
            "content_partition": self.content_partition.to_dict(),
            "scene_beats": [beat.to_dict() for beat in self.scene_beats],
            "text_policy": self.text_policy.to_dict(),
            "layout": self.layout.to_dict(),
            "style_bible": self.style_bible.to_dict(),
            "model_entity_audit": self.model_entity_audit.to_dict(),
            "reference_assets": [asset.to_dict() for asset in self.reference_assets],
            "model_entity_inventory": [
                binding.to_dict() for binding in self.model_entity_inventory
            ],
            "required_capabilities": list(self.required_capabilities),
            "sensitivity": self.sensitivity.value,
            "tone": self.tone.value,
            "latency_budget_ms": self.latency_budget_ms,
            "minimum_complementarity_score": self.minimum_complementarity_score,
            "minimum_mobile_score": self.minimum_mobile_score,
        }

    @classmethod
    def from_dict(cls, raw: Mapping[str, Any]) -> "GenerationSpec":
        return cls(
            version=_string_field(raw, "version", "1.0"),
            representation_role=RepresentationRole(
                _string_field(raw, "representation_role")
            ),
            kind=GenerationKind(_string_field(raw, "kind")),
            aspect_ratio=_string_field(raw, "aspect_ratio"),
            prompt=_string_field(raw, "prompt"),
            negative_prompt=_string_field(raw, "negative_prompt"),
            provider_prompt_mode=_string_field(
                raw, "provider_prompt_mode", "separate-negative"
            ),
            candidate_count=raw.get("candidate_count", 3),
            max_generation_rounds=raw.get("max_generation_rounds", 2),
            truth_contract=TruthContract.from_dict(raw["truth_contract"]),
            content_partition=ContentPartition.from_dict(raw["content_partition"]),
            scene_beats=tuple(
                SceneBeat.from_dict(value) for value in raw.get("scene_beats", ())
            ),
            text_policy=TextPolicy.from_dict(raw["text_policy"]),
            layout=Layout.from_dict(raw["layout"]),
            style_bible=StyleBible.from_dict(raw["style_bible"]),
            model_entity_audit=ModelEntityAudit.from_dict(
                raw["model_entity_audit"]
            ),
            reference_assets=tuple(
                ReferenceAsset.from_dict(value)
                for value in raw.get("reference_assets", ())
            ),
            model_entity_inventory=tuple(
                ModelEntityBinding.from_dict(value)
                for value in raw.get("model_entity_inventory", ())
            ),
            required_capabilities=_string_tuple(
                raw.get("required_capabilities", ()),
                "required_capabilities",
                allow_empty=False,
            ),
            sensitivity=Sensitivity(_string_field(raw, "sensitivity")),
            tone=Tone(_string_field(raw, "tone")),
            latency_budget_ms=raw["latency_budget_ms"],
            minimum_complementarity_score=raw.get(
                "minimum_complementarity_score", 70
            ),
            minimum_mobile_score=raw.get("minimum_mobile_score", 70),
        )

    def canonical_json(self) -> str:
        return _canonical(self.to_dict())

    def digest(self) -> str:
        return _sha256_text(self.canonical_json())

    def preflight_plan_digest(self) -> str:
        payload = self.to_dict()
        payload.pop("model_entity_audit", None)
        return _sha256_text(_canonical(payload))

    def prompt_digest(self) -> str:
        return prompt_digest(
            self.compiled_provider_prompt(),
            self.compiled_provider_negative_prompt(),
        )

    def compiled_provider_prompt(self) -> str:
        if self.provider_prompt_mode == "single-field" and self.negative_prompt:
            return "%s\nNegative constraints:\n%s" % (
                self.prompt.rstrip(),
                self.negative_prompt.strip(),
            )
        return self.prompt

    def compiled_provider_negative_prompt(self) -> str:
        if self.provider_prompt_mode == "single-field":
            return ""
        return self.negative_prompt

    def validate_against_visual_spec(self, visual_spec: VisualSpec) -> None:
        if visual_spec.schema_version != "2.0":
            raise ValueError("GenerationSpec requires VisualSpec 2.0")
        if visual_spec.representation_role is not self.representation_role:
            raise ValueError("GenerationSpec representation_role conflicts with VisualSpec")
        expected_modality = Modality.VIDEO if self.is_motion else Modality.IMAGE
        if visual_spec.selected_modality is not expected_modality:
            raise ValueError("GenerationSpec kind conflicts with VisualSpec carrier")
        if self.is_motion:
            if visual_spec.motion_admission is None:
                raise ValueError(
                    "generated motion requires VisualSpec motion_admission"
                )
            visual_spec.motion_admission.validate_against_evidence(
                visual_spec.evidence
            )
            active_metaphor_ids = {
                metaphor_id
                for beat in self.scene_beats
                for metaphor_id in beat.metaphor_ids
            }
            active_claim_ids = {
                claim_id
                for metaphor in self.truth_contract.metaphors
                if metaphor.id in active_metaphor_ids
                for claim_id in metaphor.source_claim_ids
            }
            active_claim_paths = tuple(
                path
                for claim in self.truth_contract.claims
                if claim.id in active_claim_ids
                for path in claim.source_paths
            )

            def claim_owns_state(state_path: str) -> bool:
                return any(
                    jsonpath_ancestry_overlaps(claim_path, state_path)
                    for claim_path in active_claim_paths
                )

            unowned_motion_states = tuple(
                state.source_path
                for state in visual_spec.motion_admission.states
                if not claim_owns_state(state.source_path)
            )
            if unowned_motion_states:
                raise ValueError(
                    "generated motion states are not owned by an active "
                    "claim-to-metaphor-to-scene-beat chain: "
                    + ", ".join(unowned_motion_states)
                )
        if not visual_spec.model_gate.supports_generation(expected_modality):
            raise ValueError("VisualSpec model gate does not support GenerationSpec")
        if self.reference_assets and not visual_spec.model_gate.external_payload_allowed:
            raise ValueError(
                "reference assets require VisualSpec external_payload_allowed=true"
            )
        if any(
            binding.entity_class != "symbol"
            for binding in self.model_entity_inventory
        ) and not visual_spec.model_gate.external_payload_allowed:
            raise ValueError(
                "protected model entities require VisualSpec external_payload_allowed=true"
            )
        resolved_models = visual_spec.model_gate.to_dict()
        unresolved = {
            capability
            for capability in self.required_capabilities
            if capability in resolved_models and not resolved_models[capability]
        }
        if unresolved:
            raise ValueError(
                "VisualSpec model gate lacks required capabilities: "
                + ", ".join(sorted(unresolved))
            )
        evidence_paths = {item.source_path for item in visual_spec.evidence}
        claim_paths = {
            path
            for claim in self.truth_contract.claims
            for path in claim.source_paths
        }
        missing = claim_paths - evidence_paths
        if missing:
            raise ValueError(
                "TruthContract claim paths are absent from VisualSpec evidence: "
                + ", ".join(sorted(missing))
            )


def _validated_reports(
    raw: Any, label: str, candidate_hashes: Tuple[str, ...]
) -> Dict[str, Mapping[str, Any]]:
    if not isinstance(raw, Mapping):
        raise TypeError("%s must be an object keyed by candidate hash" % label)
    reports: Dict[str, Mapping[str, Any]] = {}
    for key, value in raw.items():
        if not isinstance(key, str) or not isinstance(value, Mapping) or not value:
            raise ValueError("%s entries must be non-empty report objects" % label)
        reports[key] = dict(value)
    if set(reports) != set(candidate_hashes):
        raise ValueError("%s must cover every candidate exactly" % label)
    return reports


@dataclass(frozen=True)
class GenerationPreflightReceipt:
    generation_plan_sha256: str
    visual_spec_sha256: str
    source_payload_sha256: str
    compiled_prompt_sha256: str
    reference_sha256_by_id: Mapping[str, str]
    reference_audit_sha256_by_id: Mapping[str, str]
    runtime_policy_sha256: str
    capability_snapshot_sha256: str
    execution_mode: str
    run_id: str
    issued_at: str
    status: str = "passed"
    validator_name: str = "tg-watch-generation-preflight"
    validator_version: str = "1.1"
    version: str = "1.1"

    def __post_init__(self) -> None:
        if self.version not in {"1.0", "1.1"} or self.status != "passed":
            raise ValueError("preflight receipt must be a passed version 1.0 or 1.1 receipt")
        for label, value in (
            ("generation_plan_sha256", self.generation_plan_sha256),
            ("visual_spec_sha256", self.visual_spec_sha256),
            ("source_payload_sha256", self.source_payload_sha256),
            ("compiled_prompt_sha256", self.compiled_prompt_sha256),
            ("runtime_policy_sha256", self.runtime_policy_sha256),
            ("capability_snapshot_sha256", self.capability_snapshot_sha256),
        ):
            _require_sha256(value, label)
        for label, mapping in (
            ("reference_sha256_by_id", self.reference_sha256_by_id),
            ("reference_audit_sha256_by_id", self.reference_audit_sha256_by_id),
        ):
            if not isinstance(mapping, Mapping) or not all(
                isinstance(key, str)
                and bool(key)
                and isinstance(value, str)
                for key, value in mapping.items()
            ):
                raise TypeError("%s must map reference ids to hashes" % label)
            for key, value in mapping.items():
                _require_sha256(value, "%s[%s]" % (label, key))
        if set(self.reference_sha256_by_id) != set(
            self.reference_audit_sha256_by_id
        ):
            raise ValueError("preflight reference and audit ids must match exactly")
        if self.execution_mode not in {"mock", "live"}:
            raise ValueError("preflight execution_mode must be mock or live")
        for label, value in (
            ("run_id", self.run_id),
            ("validator_name", self.validator_name),
            ("validator_version", self.validator_version),
        ):
            _require_text(value, "preflight %s" % label)
        if self.version == "1.1":
            _require_rfc3339(self.issued_at, "preflight issued_at")
        elif self.issued_at:
            raise ValueError("legacy preflight receipt 1.0 cannot contain issued_at")

    def payload_dict(self) -> Dict[str, Any]:
        result = {
            "version": self.version,
            "status": self.status,
            "generation_plan_sha256": self.generation_plan_sha256,
            "visual_spec_sha256": self.visual_spec_sha256,
            "source_payload_sha256": self.source_payload_sha256,
            "compiled_prompt_sha256": self.compiled_prompt_sha256,
            "reference_sha256_by_id": dict(self.reference_sha256_by_id),
            "reference_audit_sha256_by_id": dict(
                self.reference_audit_sha256_by_id
            ),
            "runtime_policy_sha256": self.runtime_policy_sha256,
            "capability_snapshot_sha256": self.capability_snapshot_sha256,
            "execution_mode": self.execution_mode,
            "run_id": self.run_id,
            "validator": {
                "name": self.validator_name,
                "version": self.validator_version,
            },
        }
        if self.version == "1.1":
            result["issued_at"] = self.issued_at
        return result

    def digest(self) -> str:
        return _sha256_text(_canonical(self.payload_dict()))

    def to_dict(self) -> Dict[str, Any]:
        result = self.payload_dict()
        result["receipt_sha256"] = self.digest()
        return result

    @classmethod
    def from_dict(cls, raw: Mapping[str, Any]) -> "GenerationPreflightReceipt":
        validator = raw.get("validator")
        if not isinstance(validator, Mapping):
            raise TypeError("preflight validator must be an object")
        reference_hashes = raw.get("reference_sha256_by_id")
        reference_audits = raw.get("reference_audit_sha256_by_id")
        if not isinstance(reference_hashes, Mapping) or not isinstance(
            reference_audits, Mapping
        ):
            raise TypeError("preflight reference bindings must be objects")
        version = _string_field(raw, "version", "1.0")
        receipt = cls(
            version=version,
            status=_string_field(raw, "status"),
            generation_plan_sha256=_string_field(raw, "generation_plan_sha256"),
            visual_spec_sha256=_string_field(raw, "visual_spec_sha256"),
            source_payload_sha256=_string_field(raw, "source_payload_sha256"),
            compiled_prompt_sha256=_string_field(raw, "compiled_prompt_sha256"),
            reference_sha256_by_id=dict(reference_hashes),
            reference_audit_sha256_by_id=dict(reference_audits),
            runtime_policy_sha256=_string_field(raw, "runtime_policy_sha256"),
            capability_snapshot_sha256=_string_field(
                raw,
                "capability_snapshot_sha256",
            ),
            execution_mode=_string_field(raw, "execution_mode"),
            run_id=_string_field(raw, "run_id"),
            issued_at=_string_field(raw, "issued_at", ""),
            validator_name=_string_field(validator, "name"),
            validator_version=_string_field(validator, "version"),
        )
        if raw.get("receipt_sha256") != receipt.digest():
            raise ValueError("preflight receipt_sha256 mismatch")
        return receipt

    def validate_against(
        self,
        visual_spec: VisualSpec,
        generation_spec: GenerationSpec,
        *,
        source_payload_sha256: str,
        runtime_policy_sha256: str,
        capability_snapshot_sha256: str,
    ) -> None:
        visual_digest = _sha256_text(_canonical(visual_spec.to_dict()))
        expected_references = {
            asset.id: asset.sha256 for asset in generation_spec.reference_assets
        }
        expected_audits = {
            asset.id: asset.entity_audit.digest()
            for asset in generation_spec.reference_assets
        }
        expected_prompt = generation_spec.prompt_digest()
        checks = {
            "generation plan": self.generation_plan_sha256
            == generation_spec.preflight_plan_digest(),
            "VisualSpec": self.visual_spec_sha256 == visual_digest,
            "source payload": self.source_payload_sha256
            == source_payload_sha256,
            "compiled prompt": self.compiled_prompt_sha256 == expected_prompt,
            "reference assets": dict(self.reference_sha256_by_id)
            == expected_references,
            "reference audits": dict(self.reference_audit_sha256_by_id)
            == expected_audits,
            "runtime policy": self.runtime_policy_sha256
            == runtime_policy_sha256,
            "capability snapshot": self.capability_snapshot_sha256
            == capability_snapshot_sha256,
        }
        failed = [label for label, passed in checks.items() if not passed]
        if failed:
            raise ValueError(
                "preflight receipt binding mismatch: " + ", ".join(failed)
            )


@dataclass(frozen=True)
class GenerationManifest:
    generation_spec_sha256: str
    model: Mapping[str, str]
    prompt_sha256: str
    preflight_receipt_sha256: str
    source_payload_sha256: str
    reference_sha256_by_id: Mapping[str, str]
    reference_audit_sha256_by_id: Mapping[str, str]
    request_preflight_receipt_sha256: Mapping[str, str]
    reference_hashes: Tuple[str, ...]
    candidate_hashes: Tuple[str, ...]
    request_ids: Tuple[str, ...]
    candidate_seeds: Mapping[str, Any]
    candidate_prompt_sha256: Mapping[str, str]
    candidate_rounds: Mapping[str, int]
    latency_ms: int
    generation_rounds: int
    capability_resolution: Mapping[str, bool]
    blind_vlm_reports: Mapping[str, Mapping[str, Any]]
    ocr_reports: Mapping[str, Mapping[str, Any]]
    critic_reports: Mapping[str, Mapping[str, Any]]
    safety_reports: Mapping[str, Mapping[str, Any]]
    moderation_reports: Mapping[str, Mapping[str, Any]]
    outcome: str
    selected_candidate_hash: Optional[str]
    final_artifact_sha256: str
    rejection_reasons: Mapping[str, Tuple[str, ...]]
    selection_reason: str
    execution_mode: str
    version: str = "1.0"

    def __post_init__(self) -> None:
        if self.version != "1.0":
            raise ValueError("unsupported GenerationManifest version")
        _require_sha256(self.generation_spec_sha256, "generation_spec_sha256")
        _require_sha256(self.prompt_sha256, "prompt_sha256")
        _require_sha256(
            self.preflight_receipt_sha256,
            "preflight_receipt_sha256",
        )
        _require_sha256(self.source_payload_sha256, "source_payload_sha256")
        if not isinstance(self.model, Mapping):
            raise TypeError("model must be an object")
        if not all(
            isinstance(key, str) and isinstance(value, str)
            for key, value in self.model.items()
        ):
            raise TypeError("model keys and values must be strings")
        for key in ("provider", "id", "version"):
            _require_text(self.model.get(key, ""), "model.%s" % key)
        _string_tuple(self.reference_hashes, "reference_hashes")
        _string_tuple(self.candidate_hashes, "candidate_hashes", allow_empty=False)
        if len(self.candidate_hashes) < 2:
            raise ValueError("GenerationManifest requires at least two candidates")
        for index, digest in enumerate(self.reference_hashes):
            _require_sha256(digest, "reference_hashes[%d]" % index)
        for index, digest in enumerate(self.candidate_hashes):
            _require_sha256(digest, "candidate_hashes[%d]" % index)
        _string_tuple(self.request_ids, "request_ids", allow_empty=False)
        for label, mapping in (
            ("reference_sha256_by_id", self.reference_sha256_by_id),
            ("reference_audit_sha256_by_id", self.reference_audit_sha256_by_id),
            (
                "request_preflight_receipt_sha256",
                self.request_preflight_receipt_sha256,
            ),
        ):
            if not isinstance(mapping, Mapping) or not all(
                isinstance(key, str)
                and bool(key)
                and isinstance(value, str)
                for key, value in mapping.items()
            ):
                raise TypeError("%s must map ids to hashes" % label)
            for key, value in mapping.items():
                _require_sha256(value, "%s[%s]" % (label, key))
        if set(self.reference_sha256_by_id) != set(
            self.reference_audit_sha256_by_id
        ):
            raise ValueError("reference asset and audit id mappings must match")
        if set(self.reference_hashes) != set(self.reference_sha256_by_id.values()):
            raise ValueError("reference_hashes must match reference_sha256_by_id")
        if isinstance(self.generation_rounds, bool) or not isinstance(
            self.generation_rounds, int
        ):
            raise TypeError("generation_rounds must be an integer")
        if not 1 <= self.generation_rounds <= 2:
            raise ValueError("generation_rounds must be between 1 and 2")
        if len(self.request_ids) != self.generation_rounds:
            raise ValueError("request_ids must record every generation round")
        if set(self.request_preflight_receipt_sha256) != set(self.request_ids):
            raise ValueError("every request_id must bind one preflight receipt")
        if set(self.request_preflight_receipt_sha256.values()) != {
            self.preflight_receipt_sha256
        }:
            raise ValueError("every generation request must use the manifest preflight receipt")
        if isinstance(self.latency_ms, bool) or not isinstance(self.latency_ms, int):
            raise TypeError("latency_ms must be an integer")
        if self.latency_ms < 0:
            raise ValueError("latency_ms must be non-negative")
        if not isinstance(self.candidate_seeds, Mapping):
            raise TypeError("candidate_seeds must be an object keyed by candidate hash")
        if set(self.candidate_seeds) != set(self.candidate_hashes):
            raise ValueError("candidate_seeds must cover every candidate exactly")
        for seed in self.candidate_seeds.values():
            if seed is None or seed == "not_exposed":
                continue
            if isinstance(seed, bool) or not isinstance(seed, int):
                raise TypeError(
                    "candidate seed must be an integer, null, or not_exposed"
                )
        if not isinstance(self.candidate_prompt_sha256, Mapping):
            raise TypeError(
                "candidate_prompt_sha256 must be an object keyed by candidate hash"
            )
        if set(self.candidate_prompt_sha256) != set(self.candidate_hashes):
            raise ValueError(
                "candidate_prompt_sha256 must cover every candidate exactly"
            )
        for candidate, prompt_digest in self.candidate_prompt_sha256.items():
            _require_sha256(
                str(prompt_digest),
                "candidate_prompt_sha256[%s]" % str(candidate)[:12],
            )
        if not isinstance(self.candidate_rounds, Mapping):
            raise TypeError("candidate_rounds must be an object keyed by candidate hash")
        if set(self.candidate_rounds) != set(self.candidate_hashes):
            raise ValueError("candidate_rounds must cover every candidate exactly")
        for candidate, round_number in self.candidate_rounds.items():
            if isinstance(round_number, bool) or not isinstance(round_number, int):
                raise TypeError("candidate_rounds values must be integers")
            if not 1 <= round_number <= self.generation_rounds:
                raise ValueError(
                    "candidate_rounds[%s] is outside generation_rounds"
                    % str(candidate)[:12]
                )
        if set(self.candidate_rounds.values()) != set(
            range(1, self.generation_rounds + 1)
        ):
            raise ValueError("every generation round must contain at least one candidate")
        if not isinstance(self.capability_resolution, Mapping) or not self.capability_resolution:
            raise TypeError("capability_resolution must be a non-empty object")
        if not all(
            isinstance(key, str) and key in _CAPABILITY_WHITELIST
            and isinstance(value, bool)
            for key, value in self.capability_resolution.items()
        ):
            raise ValueError(
                "capability_resolution must explicitly map supported capabilities to booleans"
            )
        if self.outcome not in ("selected", "fallback"):
            raise ValueError("outcome must be 'selected' or 'fallback'")
        if self.outcome == "selected":
            if self.selected_candidate_hash is None:
                raise ValueError("selected outcome requires selected_candidate_hash")
            _require_sha256(
                self.selected_candidate_hash, "selected_candidate_hash"
            )
            if self.selected_candidate_hash not in self.candidate_hashes:
                raise ValueError(
                    "selected_candidate_hash must be one of candidate_hashes"
                )
        elif self.selected_candidate_hash is not None:
            raise ValueError("fallback outcome requires selected_candidate_hash=null")
        _require_sha256(self.final_artifact_sha256, "final_artifact_sha256")
        _validated_reports(
            self.blind_vlm_reports, "blind_vlm_reports", self.candidate_hashes
        )
        _validated_reports(self.ocr_reports, "ocr_reports", self.candidate_hashes)
        _validated_reports(
            self.critic_reports, "critic_reports", self.candidate_hashes
        )
        _validated_reports(
            self.safety_reports, "safety_reports", self.candidate_hashes
        )
        _validated_reports(
            self.moderation_reports,
            "moderation_reports",
            self.candidate_hashes,
        )
        if not isinstance(self.rejection_reasons, Mapping):
            raise TypeError("rejection_reasons must be an object")
        expected_rejections = set(self.candidate_hashes)
        if self.outcome == "selected":
            expected_rejections.remove(self.selected_candidate_hash)
        elif self.final_artifact_sha256 in self.candidate_hashes:
            raise ValueError(
                "fallback final_artifact_sha256 must identify a non-candidate artifact"
            )
        if set(self.rejection_reasons) != expected_rejections:
            raise ValueError(
                "rejection_reasons must cover every unselected candidate exactly"
            )
        for digest, reasons in self.rejection_reasons.items():
            _require_sha256(str(digest), "rejection candidate hash")
            _string_tuple(reasons, "rejection reasons", allow_empty=False)
        _require_text(self.selection_reason, "selection_reason")
        if self.execution_mode not in ("live", "mock"):
            raise ValueError("execution_mode must be 'live' or 'mock'")

    def to_dict(self) -> Dict[str, Any]:
        return {
            "version": self.version,
            "generation_spec_sha256": self.generation_spec_sha256,
            "model": dict(self.model),
            "prompt_sha256": self.prompt_sha256,
            "preflight_receipt_sha256": self.preflight_receipt_sha256,
            "source_payload_sha256": self.source_payload_sha256,
            "reference_sha256_by_id": dict(self.reference_sha256_by_id),
            "reference_audit_sha256_by_id": dict(
                self.reference_audit_sha256_by_id
            ),
            "request_preflight_receipt_sha256": dict(
                self.request_preflight_receipt_sha256
            ),
            "reference_hashes": list(self.reference_hashes),
            "candidate_hashes": list(self.candidate_hashes),
            "request_ids": list(self.request_ids),
            "candidate_seeds": dict(self.candidate_seeds),
            "candidate_prompt_sha256": dict(self.candidate_prompt_sha256),
            "candidate_rounds": dict(self.candidate_rounds),
            "latency_ms": self.latency_ms,
            "generation_rounds": self.generation_rounds,
            "capability_resolution": dict(self.capability_resolution),
            "blind_vlm_reports": {
                key: dict(value) for key, value in self.blind_vlm_reports.items()
            },
            "ocr_reports": {
                key: dict(value) for key, value in self.ocr_reports.items()
            },
            "critic_reports": {
                key: dict(value) for key, value in self.critic_reports.items()
            },
            "safety_reports": {
                key: dict(value) for key, value in self.safety_reports.items()
            },
            "moderation_reports": {
                key: dict(value) for key, value in self.moderation_reports.items()
            },
            "outcome": self.outcome,
            "selected_candidate_hash": self.selected_candidate_hash,
            "final_artifact_sha256": self.final_artifact_sha256,
            "rejection_reasons": {
                key: list(value) for key, value in self.rejection_reasons.items()
            },
            "selection_reason": self.selection_reason,
            "execution_mode": self.execution_mode,
        }

    @classmethod
    def from_dict(cls, raw: Mapping[str, Any]) -> "GenerationManifest":
        candidate_hashes = _string_tuple(
            raw.get("candidate_hashes", ()), "candidate_hashes", allow_empty=False
        )
        rejection_raw = raw.get("rejection_reasons", {})
        if not isinstance(rejection_raw, Mapping):
            raise TypeError("rejection_reasons must be an object")
        return cls(
            version=_string_field(raw, "version", "1.0"),
            generation_spec_sha256=_string_field(raw, "generation_spec_sha256"),
            model=dict(raw["model"]),
            prompt_sha256=_string_field(raw, "prompt_sha256"),
            preflight_receipt_sha256=_string_field(
                raw,
                "preflight_receipt_sha256",
            ),
            source_payload_sha256=_string_field(raw, "source_payload_sha256"),
            reference_sha256_by_id=dict(raw["reference_sha256_by_id"]),
            reference_audit_sha256_by_id=dict(
                raw["reference_audit_sha256_by_id"]
            ),
            request_preflight_receipt_sha256=dict(
                raw["request_preflight_receipt_sha256"]
            ),
            reference_hashes=_string_tuple(
                raw.get("reference_hashes", ()), "reference_hashes"
            ),
            candidate_hashes=candidate_hashes,
            request_ids=_string_tuple(
                raw.get("request_ids", ()), "request_ids", allow_empty=False
            ),
            candidate_seeds=dict(raw["candidate_seeds"]),
            candidate_prompt_sha256=dict(raw["candidate_prompt_sha256"]),
            candidate_rounds=dict(raw["candidate_rounds"]),
            latency_ms=raw["latency_ms"],
            generation_rounds=raw["generation_rounds"],
            capability_resolution=dict(raw["capability_resolution"]),
            blind_vlm_reports=_validated_reports(
                raw.get("blind_vlm_reports", {}),
                "blind_vlm_reports",
                candidate_hashes,
            ),
            ocr_reports=_validated_reports(
                raw.get("ocr_reports", {}), "ocr_reports", candidate_hashes
            ),
            critic_reports=_validated_reports(
                raw.get("critic_reports", {}),
                "critic_reports",
                candidate_hashes,
            ),
            safety_reports=_validated_reports(
                raw.get("safety_reports", {}),
                "safety_reports",
                candidate_hashes,
            ),
            moderation_reports=_validated_reports(
                raw.get("moderation_reports", {}),
                "moderation_reports",
                candidate_hashes,
            ),
            outcome=_string_field(raw, "outcome"),
            selected_candidate_hash=(
                _string_field(raw, "selected_candidate_hash")
                if raw.get("selected_candidate_hash") is not None
                else None
            ),
            final_artifact_sha256=_string_field(raw, "final_artifact_sha256"),
            rejection_reasons={
                key: _string_tuple(value, "rejection reasons", allow_empty=False)
                for key, value in rejection_raw.items()
                if isinstance(key, str)
            },
            selection_reason=_string_field(raw, "selection_reason"),
            execution_mode=_string_field(raw, "execution_mode"),
        )

    def validate_against(self, spec: GenerationSpec) -> None:
        if self.generation_spec_sha256 != spec.digest():
            raise ValueError("generation_spec_sha256 does not match GenerationSpec")
        if self.prompt_sha256 != spec.prompt_digest():
            raise ValueError("prompt_sha256 does not match GenerationSpec prompts")
        if len(self.candidate_hashes) != spec.candidate_count:
            raise ValueError("candidate count does not match GenerationSpec")
        if self.generation_rounds > spec.max_generation_rounds:
            raise ValueError("generation_rounds exceeds GenerationSpec maximum")
        if self.latency_ms > spec.latency_budget_ms:
            raise ValueError("latency_ms exceeds GenerationSpec budget")
        if set(self.reference_hashes) != {
            asset.sha256 for asset in spec.reference_assets
        }:
            raise ValueError("reference_hashes do not match GenerationSpec assets")
        if dict(self.reference_sha256_by_id) != {
            asset.id: asset.sha256 for asset in spec.reference_assets
        }:
            raise ValueError(
                "reference_sha256_by_id does not match GenerationSpec assets"
            )
        if dict(self.reference_audit_sha256_by_id) != {
            asset.id: asset.entity_audit.digest()
            for asset in spec.reference_assets
        }:
            raise ValueError(
                "reference_audit_sha256_by_id does not match GenerationSpec audits"
            )
        unresolved = {
            capability
            for capability in spec.required_capabilities
            if self.capability_resolution.get(capability) is not True
        }
        if unresolved:
            raise ValueError(
                "capability_resolution lacks required live capabilities: "
                + ", ".join(sorted(unresolved))
            )
