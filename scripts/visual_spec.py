#!/usr/bin/env python3
"""Validated intermediate representation for TG Watch visual decisions.

The module is deliberately renderer-neutral and standard-library only.  It
turns semantic roles and media scores into a deterministic delivery decision
that every renderer can consume.
"""
from __future__ import annotations

import hashlib
import json
import re
import unicodedata
from dataclasses import dataclass, field
from datetime import datetime
from decimal import Decimal
from enum import Enum
from typing import Any, Dict, Iterable, Mapping, Optional, Sequence, Tuple
from urllib.parse import urlparse

try:
    from .jsonpath_utils import (
        canonical_source_json,
        canonical_source_value,
        canonicalize_legacy_jsonpath,
        encode_jsonpath,
        is_canonical_jsonpath,
        parse_jsonpath,
    )
except ImportError:  # pragma: no cover - direct script imports
    from jsonpath_utils import (  # type: ignore
        canonical_source_json,
        canonical_source_value,
        canonicalize_legacy_jsonpath,
        encode_jsonpath,
        is_canonical_jsonpath,
        parse_jsonpath,
    )


class SemanticRole(str, Enum):
    """Domain-independent roles that values play in a visual explanation."""

    SCALAR = "scalar"
    DELTA = "delta"
    ANCHOR = "anchor"
    THRESHOLD = "threshold"
    INTERVAL = "interval"
    SERIES = "series"
    CATEGORY = "category"
    GEO_POINT = "geo_point"
    GEO_PATH = "geo_path"
    GEO_REGION = "geo_region"
    NETWORK = "network"
    SEQUENCE = "sequence"
    UNCERTAINTY = "uncertainty"
    STATUS = "status"
    SOURCE = "source"
    TIME = "time"
    UNIT = "unit"


class VisualIntent(str, Enum):
    """Questions a visual can answer, independent of business domain."""

    STATE = "state"
    STATE_CHANGE = "state_change"
    COMPARISON = "comparison"
    RANKING = "ranking"
    TREND = "trend"
    COMPOSITION = "composition"
    THRESHOLD_DISTANCE = "threshold_distance"
    VALUE_ANCHOR = "value_anchor"
    DISCOUNT_PREMIUM = "discount_premium"
    SPREAD = "spread"
    TIMELINE = "timeline"
    GEO_LOCATION = "geo_location"
    DISTANCE_ROUTE = "distance_route"
    NETWORK = "network"
    BEFORE_AFTER = "before_after"
    UNCERTAINTY = "uncertainty"
    DIGEST = "digest"


class Modality(str, Enum):
    TEXT = "text"
    IMAGE = "image"
    VIDEO = "video"


class RepresentationRole(str, Enum):
    """How the selected carrier contributes to the user's understanding."""

    EVIDENCE = "evidence"
    EDITORIAL = "editorial"
    HYBRID = "hybrid"
    DOCUMENTARY = "documentary"


class NarrativeRole(str, Enum):
    """Source-supported narrative functions kept separate from data roles."""

    ACTOR = "actor"
    ACTION = "action"
    SETTING = "setting"
    MECHANISM = "mechanism"
    TENSION = "tension"
    CONSEQUENCE = "consequence"
    THEME = "theme"


class EvidenceAuthority(str, Enum):
    """Why one source datum may or may not authorize visible pixels."""

    SOURCE = "source"
    TRUSTED_SCHEMA = "trusted-schema"
    AUDIT_ONLY = "audit-only"


class SourceMediaKind(str, Enum):
    """Byte-sniffed carrier type asserted by the documentary verifier."""

    IMAGE = "image"
    VIDEO = "video"


class SourceMediaTransform(str, Enum):
    """Non-generative documentary transforms accepted by the receipt schema."""

    ORIGINAL_BYTES = "original-bytes"
    CROP = "crop"
    RESIZE = "resize"
    ROTATE = "rotate"
    COLORSPACE = "colorspace"
    TRANSCODE = "transcode"
    COMPRESSION = "compression"
    FRAME_EXTRACTION = "frame-extraction"
    REDACTION = "redaction"
    DETERMINISTIC_ANNOTATION = "deterministic-annotation"


class MotionAdmissionBasis(str, Enum):
    """Auditable reason that motion, rather than decoration, was admitted."""

    SOURCE_STATE_CHANGE = "source-state-change"
    TRUSTED_ART_DIRECTION = "trusted-art-direction"


@dataclass(frozen=True)
class ArtDirection:
    """Trusted, host-authored visual direction kept outside inspected data."""

    representation_role: RepresentationRole = RepresentationRole.EVIDENCE
    narrative_roles: Tuple[NarrativeRole, ...] = ()
    preferred_modality: Optional[Modality] = None
    motion_is_meaningful: bool = False
    motion_state_path: Optional[str] = None

    def __post_init__(self) -> None:
        if not isinstance(self.representation_role, RepresentationRole):
            raise TypeError("art direction representation_role is invalid")
        if len(set(self.narrative_roles)) != len(self.narrative_roles):
            raise ValueError("art direction narrative_roles must be unique")
        if not all(isinstance(value, NarrativeRole) for value in self.narrative_roles):
            raise TypeError("art direction narrative_roles are invalid")
        if self.preferred_modality is not None and not isinstance(
            self.preferred_modality, Modality
        ):
            raise TypeError("art direction preferred_modality is invalid")
        if not isinstance(self.motion_is_meaningful, bool):
            raise TypeError("art direction motion_is_meaningful must be a boolean")
        if self.motion_state_path is not None:
            if not isinstance(self.motion_state_path, str) or not is_canonical_jsonpath(
                self.motion_state_path,
                allow_root=False,
            ):
                raise ValueError(
                    "art direction motion_state_path must be a canonical non-root JSONPath"
                )
            if not self.motion_is_meaningful:
                raise ValueError(
                    "art direction motion_state_path requires motion_is_meaningful=true"
                )
        if (
            self.representation_role is RepresentationRole.HYBRID
            and self.preferred_modality is Modality.VIDEO
        ):
            raise ValueError(
                "generated hybrid-motion is unsupported; use a static hybrid image, "
                "deterministic evidence motion, or editorial generated motion"
            )

    @classmethod
    def from_dict(cls, raw: Optional[Mapping[str, Any]]) -> "ArtDirection":
        if raw is None:
            return cls()
        if not isinstance(raw, Mapping):
            raise TypeError("art_direction must be an object")
        allowed = {
            "representation_role",
            "narrative_roles",
            "preferred_modality",
            "motion_is_meaningful",
            "motion_state_path",
        }
        unknown = set(raw) - allowed
        if unknown:
            raise ValueError(
                "unknown art_direction fields: " + ", ".join(sorted(unknown))
            )
        raw_narrative = raw.get("narrative_roles", ())
        if isinstance(raw_narrative, str) or not isinstance(
            raw_narrative, (list, tuple)
        ):
            raise TypeError("art_direction.narrative_roles must be an array")
        preferred = raw.get("preferred_modality")
        return cls(
            representation_role=RepresentationRole(
                str(raw.get("representation_role", "evidence"))
            ),
            narrative_roles=tuple(
                NarrativeRole(str(value)) for value in raw_narrative
            ),
            preferred_modality=(
                Modality(str(preferred)) if preferred is not None else None
            ),
            motion_is_meaningful=raw.get("motion_is_meaningful", False),
            motion_state_path=raw.get("motion_state_path"),
        )


_SHA256_RE = re.compile(r"^[0-9a-f]{64}$")


def _timezone_aware_iso8601(value: str, field_name: str) -> None:
    if not value.strip():
        raise ValueError("%s must not be empty" % field_name)
    normalized = value[:-1] + "+00:00" if value.endswith("Z") else value
    try:
        parsed = datetime.fromisoformat(normalized)
    except ValueError as exc:
        raise ValueError("%s must be ISO 8601" % field_name) from exc
    if parsed.tzinfo is None or parsed.utcoffset() is None:
        raise ValueError("%s must include a timezone" % field_name)


@dataclass(frozen=True)
class SourceMediaTransformation:
    """One typed, hash-chained, non-generative documentary transform."""

    kind: SourceMediaTransform
    input_sha256: str
    output_sha256: str
    parameters_sha256: str
    version: str = "1.0"

    def __post_init__(self) -> None:
        if self.version != "1.0":
            raise ValueError("unsupported source media transformation version")
        if not isinstance(self.kind, SourceMediaTransform):
            raise TypeError("source media transformation kind is invalid")
        for field_name, value in (
            ("input_sha256", self.input_sha256),
            ("output_sha256", self.output_sha256),
            ("parameters_sha256", self.parameters_sha256),
        ):
            if not isinstance(value, str) or not _SHA256_RE.fullmatch(value):
                raise ValueError(
                    "source media transformation %s must be lowercase SHA-256"
                    % field_name
                )
        if self.kind is SourceMediaTransform.ORIGINAL_BYTES:
            empty_parameters = hashlib.sha256(b"{}").hexdigest()
            if self.input_sha256 != self.output_sha256:
                raise ValueError(
                    "original-bytes transformation must preserve the byte digest"
                )
            if self.parameters_sha256 != empty_parameters:
                raise ValueError(
                    "original-bytes transformation requires empty parameters"
                )

    @classmethod
    def build(
        cls,
        *,
        kind: SourceMediaTransform,
        input_sha256: str,
        output_sha256: str,
        parameters: Mapping[str, Any],
    ) -> "SourceMediaTransformation":
        if not isinstance(parameters, Mapping):
            raise TypeError("source media transformation parameters must be an object")
        try:
            encoded = json.dumps(
                dict(parameters),
                ensure_ascii=False,
                sort_keys=True,
                separators=(",", ":"),
                allow_nan=False,
            ).encode("utf-8")
        except (TypeError, ValueError) as exc:
            raise ValueError(
                "source media transformation parameters must be strict JSON"
            ) from exc
        return cls(
            kind=kind,
            input_sha256=input_sha256,
            output_sha256=output_sha256,
            parameters_sha256=hashlib.sha256(encoded).hexdigest(),
        )

    @classmethod
    def from_dict(cls, raw: Mapping[str, Any]) -> "SourceMediaTransformation":
        if not isinstance(raw, Mapping):
            raise TypeError("source media transformation must be an object")
        required = {
            "version",
            "kind",
            "input_sha256",
            "output_sha256",
            "parameters_sha256",
        }
        if set(raw) != required:
            raise ValueError(
                "source media transformation requires exactly: "
                + ", ".join(sorted(required))
            )
        if not all(isinstance(raw[key], str) for key in required):
            raise TypeError("source media transformation fields must be strings")
        return cls(
            version=raw["version"],
            kind=SourceMediaTransform(raw["kind"]),
            input_sha256=raw["input_sha256"],
            output_sha256=raw["output_sha256"],
            parameters_sha256=raw["parameters_sha256"],
        )

    def to_dict(self) -> Dict[str, str]:
        return {
            "version": self.version,
            "kind": self.kind.value,
            "input_sha256": self.input_sha256,
            "output_sha256": self.output_sha256,
            "parameters_sha256": self.parameters_sha256,
        }


@dataclass(frozen=True)
class SourceMediaReceipt:
    """Hash-bound proof that one exact source-media asset may be documentary."""

    source_url: str
    source_identity: str
    media_kind: SourceMediaKind
    media_kind_verified_from_bytes: bool
    media_sha256: str
    transformation_log: Tuple[SourceMediaTransformation, ...]
    non_generative_transforms_only: bool
    verification_authority: str
    verified_at: str
    rights_confirmed: bool
    receipt_sha256: str
    capture_or_event_time: Optional[str] = None
    version: str = "2.0"

    def _signed_payload(self) -> Dict[str, Any]:
        return {
            "version": self.version,
            "source_url": self.source_url,
            "source_identity": self.source_identity,
            "media_kind": self.media_kind.value,
            "media_kind_verified_from_bytes": self.media_kind_verified_from_bytes,
            "media_sha256": self.media_sha256,
            "transformation_log": [item.to_dict() for item in self.transformation_log],
            "non_generative_transforms_only": self.non_generative_transforms_only,
            "verification_authority": self.verification_authority,
            "verified_at": self.verified_at,
            "rights_confirmed": self.rights_confirmed,
            "capture_or_event_time": self.capture_or_event_time,
        }

    def expected_receipt_sha256(self) -> str:
        encoded = json.dumps(
            self._signed_payload(),
            ensure_ascii=False,
            sort_keys=True,
            separators=(",", ":"),
        ).encode("utf-8")
        return hashlib.sha256(encoded).hexdigest()

    def __post_init__(self) -> None:
        for field_name, value in (
            ("version", self.version),
            ("source_url", self.source_url),
            ("source_identity", self.source_identity),
            ("media_sha256", self.media_sha256),
            ("verification_authority", self.verification_authority),
            ("verified_at", self.verified_at),
            ("receipt_sha256", self.receipt_sha256),
        ):
            if not isinstance(value, str):
                raise TypeError("source media receipt %s must be a string" % field_name)
        if self.version != "2.0":
            raise ValueError("unsupported source media receipt version")
        if not isinstance(self.media_kind, SourceMediaKind):
            raise TypeError("source media receipt media_kind is invalid")
        if type(self.media_kind_verified_from_bytes) is not bool:
            raise TypeError(
                "source media receipt media_kind_verified_from_bytes must be a boolean"
            )
        if self.media_kind_verified_from_bytes is not True:
            raise ValueError(
                "source media receipt requires media_kind_verified_from_bytes=true"
            )
        if not isinstance(self.transformation_log, tuple) or not all(
            isinstance(item, SourceMediaTransformation)
            for item in self.transformation_log
        ):
            raise TypeError(
                "source media receipt transformation_log must contain typed transformations"
            )
        if not self.transformation_log:
            raise ValueError("source media receipt transformation_log must not be empty")
        if self.transformation_log[0].kind is not SourceMediaTransform.ORIGINAL_BYTES:
            raise ValueError(
                "source media receipt transformation_log must start with original-bytes"
            )
        if any(
            item.kind is SourceMediaTransform.ORIGINAL_BYTES
            for item in self.transformation_log[1:]
        ):
            raise ValueError(
                "source media receipt original-bytes may appear only as the first transform"
            )
        for previous, current in zip(
            self.transformation_log,
            self.transformation_log[1:],
        ):
            if previous.output_sha256 != current.input_sha256:
                raise ValueError("source media receipt transformation hash chain is broken")
        if self.transformation_log[-1].output_sha256 != self.media_sha256:
            raise ValueError(
                "source media receipt final transform digest must equal media_sha256"
            )
        if type(self.non_generative_transforms_only) is not bool:
            raise TypeError(
                "source media receipt non_generative_transforms_only must be a boolean"
            )
        if self.non_generative_transforms_only is not True:
            raise ValueError(
                "documentary receipt rejects generative or semantic media edits"
            )
        if self.capture_or_event_time is not None and not isinstance(
            self.capture_or_event_time, str
        ):
            raise TypeError(
                "source media receipt capture_or_event_time must be a string or null"
            )
        if type(self.rights_confirmed) is not bool:
            raise TypeError("source media receipt rights_confirmed must be a boolean")
        parsed_url = urlparse(self.source_url)
        if parsed_url.scheme not in ("http", "https") or not parsed_url.netloc:
            raise ValueError("source media receipt requires an absolute HTTP(S) source_url")
        if not normalize_visible_semantic_text(self.source_identity):
            raise ValueError("source media receipt source_identity must not be empty")
        if not _SHA256_RE.fullmatch(self.media_sha256):
            raise ValueError("source media receipt media_sha256 must be lowercase SHA-256")
        if not normalize_visible_semantic_text(self.verification_authority):
            raise ValueError(
                "source media receipt verification_authority must not be empty"
            )
        _timezone_aware_iso8601(self.verified_at, "source media receipt verified_at")
        if self.capture_or_event_time is not None:
            _timezone_aware_iso8601(
                self.capture_or_event_time,
                "source media receipt capture_or_event_time",
            )
        if self.rights_confirmed is not True:
            raise ValueError("source media receipt requires rights_confirmed=true")
        if not _SHA256_RE.fullmatch(self.receipt_sha256):
            raise ValueError("source media receipt receipt_sha256 must be lowercase SHA-256")
        if self.receipt_sha256 != self.expected_receipt_sha256():
            raise ValueError("source media receipt digest mismatch")

    def to_dict(self) -> Dict[str, Any]:
        result = self._signed_payload()
        result["receipt_sha256"] = self.receipt_sha256
        return result

    @classmethod
    def build(
        cls,
        *,
        source_url: str,
        source_identity: str,
        media_kind: SourceMediaKind,
        media_kind_verified_from_bytes: bool,
        media_sha256: str,
        transformation_log: Sequence[SourceMediaTransformation],
        non_generative_transforms_only: bool,
        verification_authority: str,
        verified_at: str,
        rights_confirmed: bool,
        capture_or_event_time: Optional[str] = None,
    ) -> "SourceMediaReceipt":
        if isinstance(transformation_log, (str, bytes)) or not isinstance(
            transformation_log, (list, tuple)
        ):
            raise TypeError(
                "source media receipt transformation_log must be an array"
            )
        transformations = tuple(transformation_log)
        if not all(
            isinstance(item, SourceMediaTransformation)
            for item in transformations
        ):
            raise TypeError(
                "source media receipt transformation_log must contain typed transformations"
            )
        unsigned = {
            "version": "2.0",
            "source_url": source_url,
            "source_identity": source_identity,
            "media_kind": media_kind.value
            if isinstance(media_kind, SourceMediaKind)
            else media_kind,
            "media_kind_verified_from_bytes": media_kind_verified_from_bytes,
            "media_sha256": media_sha256,
            "transformation_log": [
                item.to_dict() if isinstance(item, SourceMediaTransformation) else item
                for item in transformations
            ],
            "non_generative_transforms_only": non_generative_transforms_only,
            "verification_authority": verification_authority,
            "verified_at": verified_at,
            "rights_confirmed": rights_confirmed,
            "capture_or_event_time": capture_or_event_time,
        }
        digest = hashlib.sha256(
            json.dumps(
                unsigned,
                ensure_ascii=False,
                sort_keys=True,
                separators=(",", ":"),
            ).encode("utf-8")
        ).hexdigest()
        return cls(
            source_url=source_url,
            source_identity=source_identity,
            media_kind=media_kind,
            media_kind_verified_from_bytes=media_kind_verified_from_bytes,
            media_sha256=media_sha256,
            transformation_log=transformations,
            non_generative_transforms_only=non_generative_transforms_only,
            verification_authority=verification_authority,
            verified_at=verified_at,
            rights_confirmed=rights_confirmed,
            receipt_sha256=digest,
            capture_or_event_time=capture_or_event_time,
        )

    @classmethod
    def from_dict(cls, raw: Mapping[str, Any]) -> "SourceMediaReceipt":
        if not isinstance(raw, Mapping):
            raise TypeError("source_media_receipt must be an object")
        required = {
            "version",
            "source_url",
            "source_identity",
            "media_kind",
            "media_kind_verified_from_bytes",
            "media_sha256",
            "transformation_log",
            "non_generative_transforms_only",
            "verification_authority",
            "verified_at",
            "rights_confirmed",
            "capture_or_event_time",
            "receipt_sha256",
        }
        missing = required - set(raw)
        unknown = set(raw) - required
        if missing:
            raise ValueError(
                "source_media_receipt missing fields: " + ", ".join(sorted(missing))
            )
        if unknown:
            raise ValueError(
                "unknown source_media_receipt fields: " + ", ".join(sorted(unknown))
            )
        for key in (
            "version",
            "source_url",
            "source_identity",
            "media_kind",
            "media_sha256",
            "verification_authority",
            "verified_at",
            "receipt_sha256",
        ):
            if not isinstance(raw[key], str):
                raise TypeError("source_media_receipt.%s must be a string" % key)
        for key in (
            "media_kind_verified_from_bytes",
            "non_generative_transforms_only",
            "rights_confirmed",
        ):
            if type(raw[key]) is not bool:
                raise TypeError("source_media_receipt.%s must be a boolean" % key)
        log = raw["transformation_log"]
        if isinstance(log, (str, bytes)) or not isinstance(log, (list, tuple)):
            raise TypeError("source_media_receipt transformation_log must be an array")
        if not all(isinstance(value, Mapping) for value in log):
            raise TypeError(
                "source_media_receipt transformation_log entries must be objects"
            )
        capture = raw["capture_or_event_time"]
        if capture is not None and not isinstance(capture, str):
            raise TypeError(
                "source_media_receipt capture_or_event_time must be a string or null"
            )
        return cls(
            version=raw["version"],
            source_url=raw["source_url"],
            source_identity=raw["source_identity"],
            media_kind=SourceMediaKind(raw["media_kind"]),
            media_kind_verified_from_bytes=raw["media_kind_verified_from_bytes"],
            media_sha256=raw["media_sha256"],
            transformation_log=tuple(
                SourceMediaTransformation.from_dict(value) for value in log
            ),
            non_generative_transforms_only=raw[
                "non_generative_transforms_only"
            ],
            verification_authority=raw["verification_authority"],
            verified_at=raw["verified_at"],
            rights_confirmed=raw["rights_confirmed"],
            capture_or_event_time=capture,
            receipt_sha256=raw["receipt_sha256"],
        )


@dataclass(frozen=True)
class ModelGate:
    """Model capabilities available to a generation workflow.

    Carrier support remains in :class:`FeatureGate`; these flags only control
    whether an editorial or hybrid representation can be admitted.
    """

    llm_planner: bool = False
    image_generator: bool = False
    video_generator: bool = False
    vision_critic: bool = False
    ocr: bool = False
    external_payload_allowed: bool = False

    def __post_init__(self) -> None:
        for name, value in self.to_dict().items():
            if not isinstance(value, bool):
                raise TypeError("%s model gate must be a boolean" % name)

    def supports_generation(self, modality: Modality) -> bool:
        generator = (
            self.image_generator
            if modality is Modality.IMAGE
            else self.video_generator
            if modality is Modality.VIDEO
            else False
        )
        return self.llm_planner and generator and self.vision_critic and self.ocr

    def to_dict(self) -> Dict[str, bool]:
        return {
            "llm_planner": self.llm_planner,
            "image_generator": self.image_generator,
            "video_generator": self.video_generator,
            "vision_critic": self.vision_critic,
            "ocr": self.ocr,
            "external_payload_allowed": self.external_payload_allowed,
        }

    @classmethod
    def from_dict(cls, raw: Optional[Mapping[str, Any]]) -> "ModelGate":
        if raw is None:
            return cls()
        if not isinstance(raw, Mapping):
            raise TypeError("model_gate must be an object")
        allowed = {
            "llm_planner",
            "image_generator",
            "video_generator",
            "vision_critic",
            "ocr",
            "external_payload_allowed",
        }
        unknown = set(raw) - allowed
        if unknown:
            raise ValueError(
                "unknown model_gate fields: " + ", ".join(sorted(unknown))
            )
        for key, value in raw.items():
            if not isinstance(value, bool):
                raise TypeError("%s model gate must be a boolean" % key)
        return cls(**{key: raw.get(key, False) for key in allowed})


@dataclass(frozen=True)
class FeatureGate:
    """Telegram/client capabilities available to the adapter."""

    # Rich Messages are new enough that framework/client support must be
    # verified explicitly. Basic image/video carriers are long-established.
    rich_messages: bool = False
    images: bool = True
    videos: bool = True
    max_rich_text_chars: int = 32768
    max_html_chars: int = 4096

    def __post_init__(self) -> None:
        for name in ("rich_messages", "images", "videos"):
            if type(getattr(self, name)) is not bool:
                raise TypeError("%s feature gate must be a boolean" % name)
        for name, value, ceiling in (
            ("max_rich_text_chars", self.max_rich_text_chars, 32768),
            ("max_html_chars", self.max_html_chars, 4096),
        ):
            if isinstance(value, bool) or not isinstance(value, int):
                raise TypeError("%s must be an integer" % name)
            if value <= 0:
                raise ValueError("%s must be positive" % name)
            if value > ceiling:
                raise ValueError("%s exceeds Telegram's supported ceiling" % name)

    def supports(self, modality: Modality) -> bool:
        if modality is Modality.IMAGE:
            return self.images
        if modality is Modality.VIDEO:
            return self.videos
        return True

    def to_dict(self) -> Dict[str, Any]:
        return {
            "rich_messages": self.rich_messages,
            "images": self.images,
            "videos": self.videos,
            "max_rich_text_chars": self.max_rich_text_chars,
            "max_html_chars": self.max_html_chars,
        }

    @classmethod
    def from_dict(cls, raw: Optional[Mapping[str, Any]]) -> "FeatureGate":
        if raw is None:
            return cls()
        if not isinstance(raw, Mapping):
            raise TypeError("feature_gate must be an object")
        if not all(isinstance(key, str) for key in raw):
            raise TypeError("feature_gate field names must be strings")
        allowed = {
            "rich_messages",
            "images",
            "videos",
            "max_rich_text_chars",
            "max_html_chars",
        }
        unknown = set(raw) - allowed
        if unknown:
            raise ValueError(
                "unknown feature_gate fields: " + ", ".join(sorted(unknown))
            )
        for key in ("rich_messages", "images", "videos"):
            if key in raw and type(raw[key]) is not bool:
                raise TypeError("%s feature gate must be a boolean" % key)
        return cls(
            rich_messages=raw.get("rich_messages", False),
            images=raw.get("images", True),
            videos=raw.get("videos", True),
            max_rich_text_chars=raw.get("max_rich_text_chars", 32768),
            max_html_chars=raw.get("max_html_chars", 4096),
        )


@dataclass(frozen=True)
class ModalityScores:
    """Comparable 0–100 usefulness scores for each delivery medium."""

    text: int
    image: int
    video: int

    def __post_init__(self) -> None:
        for name, value in self.to_dict().items():
            if isinstance(value, bool) or not isinstance(value, int):
                raise TypeError("%s score must be an integer" % name)
            if not 0 <= value <= 100:
                raise ValueError("%s score must be between 0 and 100" % name)

    def for_modality(self, modality: Modality) -> int:
        return int(getattr(self, modality.value))

    def to_dict(self) -> Dict[str, int]:
        return {"text": self.text, "image": self.image, "video": self.video}

    @classmethod
    def from_dict(cls, raw: Mapping[str, Any]) -> "ModalityScores":
        return cls(
            text=raw["text"],
            image=raw["image"],
            video=raw["video"],
        )


@dataclass(frozen=True)
class VisualDatum:
    """One traceable item that may be shown as visual evidence."""

    label: str
    value: str
    role: SemanticRole
    source_path: str
    unit: Optional[str] = None
    source_value_json: Optional[str] = None
    representation_authority: Optional[EvidenceAuthority] = None

    def __post_init__(self) -> None:
        if not isinstance(self.label, str) or not isinstance(self.value, str):
            raise TypeError("datum label and value must be strings")
        if not _normalize_motion_semantic_string(self.label):
            raise ValueError("datum label must not be empty")
        if not isinstance(self.source_path, str):
            raise TypeError("datum source_path must be a string")
        if not self.source_path.strip():
            raise ValueError("datum source_path must not be empty")
        if not is_canonical_jsonpath(self.source_path):
            raise ValueError(
                "datum source_path must be a canonical original-payload JSONPath"
            )
        if self.source_value_json is not None:
            source_value = _decode_canonical_json_value(self.source_value_json)
            if canonical_source_value(source_value) != self.value:
                raise ValueError(
                    "datum source_value_json conflicts with its display value"
                )
        if (
            self.representation_authority is not None
            and not isinstance(self.representation_authority, EvidenceAuthority)
        ):
            raise TypeError("datum representation_authority is invalid")

    def to_dict(self) -> Dict[str, Any]:
        result: Dict[str, Any] = {
            "label": self.label,
            "value": self.value,
            "role": self.role.value,
            "source_path": self.source_path,
        }
        if self.unit:
            result["unit"] = self.unit
        if self.source_value_json is not None:
            result["source_value_json"] = self.source_value_json
        if self.representation_authority is not None:
            result["representation_authority"] = (
                self.representation_authority.value
            )
        return result

    def matches_source_value(self, source_value: Any) -> bool:
        """Compare source truth without collapsing JSON scalar types."""

        if self.source_value_json is not None:
            return canonical_source_json(source_value) == self.source_value_json
        return canonical_source_value(source_value) == self.value

    @classmethod
    def from_source(
        cls,
        *,
        label: str,
        source_value: Any,
        role: SemanticRole,
        source_path: str,
        unit: Optional[str] = None,
        representation_authority: EvidenceAuthority = EvidenceAuthority.SOURCE,
    ) -> "VisualDatum":
        """Build a datum without erasing its source JSON type."""

        return cls(
            label=label,
            value=canonical_source_value(source_value),
            role=role,
            source_path=source_path,
            unit=unit,
            source_value_json=_canonical_strict_json_value(source_value),
            representation_authority=representation_authority,
        )

    @classmethod
    def from_dict(cls, raw: Mapping[str, Any]) -> "VisualDatum":
        if not isinstance(raw, Mapping):
            raise TypeError("VisualDatum must be an object")
        allowed = {
            "label",
            "value",
            "role",
            "source_path",
            "unit",
            "source_value_json",
            "representation_authority",
        }
        unknown = set(raw) - allowed
        if unknown:
            raise ValueError(
                "VisualDatum contains unsupported fields: "
                + ", ".join(sorted(str(value) for value in unknown))
            )
        return cls(
            label=str(raw["label"]),
            value=str(raw.get("value", "")),
            role=SemanticRole(str(raw["role"])),
            source_path=str(raw["source_path"]),
            unit=str(raw["unit"]) if raw.get("unit") is not None else None,
            source_value_json=(
                raw["source_value_json"]
                if raw.get("source_value_json") is not None
                else None
            ),
            representation_authority=(
                EvidenceAuthority(raw["representation_authority"])
                if raw.get("representation_authority") is not None
                else None
            ),
        )


def _canonical_strict_json_value(value: Any) -> str:
    try:
        return canonical_source_json(value)
    except (TypeError, ValueError) as exc:
        raise ValueError("motion state must be a strict JSON value") from exc


def _reject_nonfinite_json(value: str) -> Any:
    raise ValueError("motion state must not contain non-finite numbers: %s" % value)


def _decode_canonical_json_value(value: str) -> Any:
    if not isinstance(value, str):
        raise TypeError("motion state source_value_json must be a string")
    try:
        decoded = json.loads(value, parse_constant=_reject_nonfinite_json)
    except (json.JSONDecodeError, ValueError) as exc:
        raise ValueError("motion state source_value_json must be strict JSON") from exc
    if _canonical_strict_json_value(decoded) != value:
        raise ValueError("motion state source_value_json must be canonical JSON")
    return decoded


def _has_meaningful_json_leaf(value: Any) -> bool:
    if value is None:
        return False
    if isinstance(value, str):
        return bool(value.strip())
    if isinstance(value, Mapping):
        return any(_has_meaningful_json_leaf(item) for item in value.values())
    if isinstance(value, list):
        return any(_has_meaningful_json_leaf(item) for item in value)
    return True


_DEFAULT_IGNORABLE_CODE_POINT_RANGES = (
    (0x00AD, 0x00AD),
    (0x034F, 0x034F),
    (0x061C, 0x061C),
    (0x115F, 0x1160),
    (0x17B4, 0x17B5),
    (0x180B, 0x180F),
    (0x200B, 0x200F),
    (0x202A, 0x202E),
    (0x2060, 0x206F),
    (0x3164, 0x3164),
    (0xFE00, 0xFE0F),
    (0xFEFF, 0xFEFF),
    (0xFFA0, 0xFFA0),
    (0xFFF0, 0xFFF8),
    (0x1BCA0, 0x1BCA3),
    (0x1D173, 0x1D17A),
    (0xE0000, 0xE0FFF),
)


def _is_default_ignorable_code_point(character: str) -> bool:
    code_point = ord(character)
    return unicodedata.category(character) == "Cf" or any(
        lower <= code_point <= upper
        for lower, upper in _DEFAULT_IGNORABLE_CODE_POINT_RANGES
    )


def _normalize_motion_semantic_string(value: str) -> str:
    normalized = unicodedata.normalize("NFKC", value)
    visible_parts = []
    for character in normalized:
        if unicodedata.category(character) in {"Cn", "Cs", "Co"}:
            # Unassigned, surrogate, and private-use code points do not carry
            # portable visible semantics. Treating them as state differences
            # lets invisible/tofu padding manufacture motion.
            continue
        if ord(character) == 0x2800:  # BRAILLE PATTERN BLANK
            continue
        if unicodedata.category(character) == "Cc":
            if character.isspace():
                visible_parts.append(" ")
            continue
        if _is_default_ignorable_code_point(character):
            continue
        visible_parts.append(character)
    visible = "".join(visible_parts)
    return re.sub(
        r"\s+",
        " ",
        unicodedata.normalize("NFKC", visible).strip(),
    )


def normalize_visible_semantic_text(value: str) -> str:
    """Return the visible semantic form used by all required-text gates."""

    if not isinstance(value, str):
        raise TypeError("visible semantic text must be a string")
    return _normalize_motion_semantic_string(value)


def motion_json_semantic_key(value: Any) -> Tuple[Any, ...]:
    """Return a type-safe JSON equivalence key without changing provenance.

    JSON numbers are mathematical values, so ``0``, ``0.0``, and ``-0.0`` do
    not prove three visual states. Booleans remain distinct from numbers;
    object key order is ignored; array order is preserved.
    """

    if value is None:
        return ("null",)
    if isinstance(value, bool):
        return ("boolean", value)
    if isinstance(value, (int, float)):
        # Decimal equality/hash already coalesces 0, 0.0, -0.0 and 1/1.0.
        # Do not call normalize(): it applies the ambient Decimal precision
        # and can collapse distinct 29+ digit integer values.
        return ("number", Decimal(str(value)))
    if isinstance(value, str):
        return ("string", _normalize_motion_semantic_string(value))
    if isinstance(value, list):
        return (
            "array",
            tuple(motion_json_semantic_key(item) for item in value),
        )
    if isinstance(value, Mapping):
        normalized_items = []
        normalized_keys = set()
        for key, item in value.items():
            normalized_key = normalize_visual_control_key(key)
            if normalized_key in normalized_keys:
                raise ValueError(
                    "motion state contains Unicode-equivalent object keys or semantic aliases"
                )
            normalized_keys.add(normalized_key)
            normalized_items.append(
                (normalized_key, motion_json_semantic_key(item))
            )
        return (
            "object",
            tuple(sorted(normalized_items)),
        )
    raise TypeError("motion state contains a non-JSON value")


_MISSING_SEMANTIC_VALUE = object()

_VISUAL_CONTROL_KEYS = {
    "art_direction",
    "carrier",
    "delivery_format",
    "explicit_semantic_schema",
    "external_payload_allowed",
    "fallback_chain",
    "feature_gate",
    "grammar",
    "intents",
    "model_gate",
    "modality",
    "motion_admission",
    "motion_is_meaningful",
    "motion_state_path",
    "narrative_roles",
    "preferred_modality",
    "primary_question",
    "question",
    "representation_authority",
    "representation_role",
    "runtime_policy",
    "schema_version",
    "schema_path",
    "schema_paths",
    "scores",
    "selected_modality",
    "selection_reason",
    "semantic_path",
    "semantic_paths",
    "semantic_roles",
    "source_media_receipt",
    "source_media_verified",
    "strategy_fallback_chain",
    "trust_top_level_schema",
    "trusted_semantic_path",
    "trusted_semantic_paths",
    "visual_hints",
    "warnings",
}


def normalize_visual_control_key(value: str) -> str:
    """Canonicalize a key for the shared planner/control taxonomy."""

    visible = _normalize_motion_semantic_string(value)
    snake = re.sub(r"([a-z0-9])([A-Z])", r"\1_\2", visible)
    return re.sub(r"[^a-zA-Z0-9\u3400-\u9fff]+", "_", snake).strip("_").lower()


def validate_semantic_json_object_keys(value: Any, path: str = "$") -> None:
    """Reject sibling keys that become identical in the visual semantic layer."""

    if isinstance(value, Mapping):
        seen: Dict[str, str] = {}
        for raw_key, child in value.items():
            if not isinstance(raw_key, str):
                raise TypeError("payload JSON object keys must be strings")
            normalized = normalize_visual_control_key(raw_key)
            if normalized in seen and seen[normalized] != raw_key:
                raise ValueError(
                    "payload contains Unicode-equivalent sibling keys or semantic aliases at %s"
                    % path
                )
            seen[normalized] = raw_key
            validate_semantic_json_object_keys(
                child,
                "%s.%s" % (path, normalized or "<empty>"),
            )
    elif isinstance(value, (list, tuple)):
        for index, child in enumerate(value):
            validate_semantic_json_object_keys(
                child,
                "%s[%d]" % (path, index),
            )


def is_visual_control_key(value: str) -> bool:
    """Recognize normalized aliases of planner/contract control field names."""

    if not isinstance(value, str):
        raise TypeError("visual control key must be a string")
    normalized = normalize_visual_control_key(value)
    return (
        normalized in _VISUAL_CONTROL_KEYS
        or normalized.endswith(
            ("_semantic_path", "_semantic_paths", "_schema_path", "_schema_paths")
        )
    )


def evidence_path_is_display_authorized(
    source_path: str,
    authority: Optional[Any],
) -> bool:
    """Return whether one evidence path may feed visible output.

    Reserved visual/runtime-control paths remain audit-only unless the trusted
    host compiler explicitly marks their exact schema branch ``trusted-schema``.
    Missing authority is accepted only for non-reserved legacy evidence.
    """

    if not isinstance(source_path, str) or not is_canonical_jsonpath(source_path):
        return False
    try:
        normalized_authority = (
            authority
            if isinstance(authority, EvidenceAuthority)
            else EvidenceAuthority(authority)
            if authority is not None
            else None
        )
    except (TypeError, ValueError):
        return False
    if normalized_authority is EvidenceAuthority.AUDIT_ONLY:
        return False
    path_has_control = any(
        isinstance(token, str) and is_visual_control_key(token)
        for token in parse_jsonpath(source_path)
    )
    return not path_has_control or (
        normalized_authority is EvidenceAuthority.TRUSTED_SCHEMA
    )


def motion_semantic_projection(value: Any) -> Any:
    """Derive the exact motion meaning after removing visual-control fields.

    The projection is public so the inspector and serialized contract validator
    use one implementation. Empty control-only containers are removed, while
    the original source value and JSONPath remain untouched for provenance.
    """

    if isinstance(value, Mapping):
        projected: Dict[str, Any] = {}
        normalized_keys = set()
        for raw_key, child in value.items():
            if not isinstance(raw_key, str):
                raise TypeError("motion state JSON object keys must be strings")
            if is_visual_control_key(raw_key):
                continue
            normalized_key = normalize_visual_control_key(raw_key)
            if normalized_key in normalized_keys:
                raise ValueError(
                    "motion state contains Unicode-equivalent object keys or semantic aliases"
                )
            normalized_keys.add(normalized_key)
            child_projection = motion_semantic_projection(child)
            if not _has_meaningful_json_leaf(child_projection):
                continue
            projected[normalized_key] = child_projection
        return projected
    if isinstance(value, list):
        projected_list = []
        for child in value:
            child_projection = motion_semantic_projection(child)
            if not _has_meaningful_json_leaf(child_projection):
                continue
            projected_list.append(child_projection)
        return projected_list
    if isinstance(value, str):
        return _normalize_motion_semantic_string(value)
    return value


def visual_datum_has_representation_evidence(datum: VisualDatum) -> bool:
    """Return whether a datum may authorize a non-text representation.

    Control fields remain lossless audit evidence, but they cannot by
    themselves authorize pixels. Typed source JSON is preferred. Legacy values
    are parsed conservatively so whitespace, null, empty containers, and
    control-only wrappers cannot masquerade as representation evidence.
    """

    if not isinstance(datum, VisualDatum):
        raise TypeError("representation evidence must be a VisualDatum")
    if not evidence_path_is_display_authorized(
        datum.source_path,
        datum.representation_authority,
    ):
        return False
    if datum.source_value_json is not None:
        decoded = _decode_canonical_json_value(datum.source_value_json)
    else:
        raw = datum.value
        stripped = raw.strip()
        try:
            decoded = json.loads(stripped, parse_constant=_reject_nonfinite_json)
        except (json.JSONDecodeError, ValueError):
            normalized = _normalize_motion_semantic_string(raw)
            try:
                decoded = json.loads(
                    normalized,
                    parse_constant=_reject_nonfinite_json,
                )
            except (json.JSONDecodeError, ValueError):
                return bool(normalized)
    return _has_meaningful_json_leaf(motion_semantic_projection(decoded))


@dataclass(frozen=True)
class MotionStateBinding:
    """One exact typed source state admitted into a motion decision."""

    source_path: str
    source_value_json: str
    semantic_value_json: str

    def __post_init__(self) -> None:
        if not is_canonical_jsonpath(self.source_path, allow_root=False):
            raise ValueError(
                "motion state source_path must be a canonical non-root JSONPath"
            )
        source = _decode_canonical_json_value(self.source_value_json)
        semantic = _decode_canonical_json_value(self.semantic_value_json)
        expected_semantic = _canonical_strict_json_value(
            motion_semantic_projection(source)
        )
        if self.semantic_value_json != expected_semantic:
            raise ValueError(
                "motion state semantic_value_json must equal the deterministic "
                "source-value projection"
            )
        if not _has_meaningful_json_leaf(semantic):
            raise ValueError("motion state must contain a meaningful semantic value")

    @classmethod
    def build(
        cls,
        source_path: str,
        source_value: Any,
        semantic_value: Any = _MISSING_SEMANTIC_VALUE,
    ) -> "MotionStateBinding":
        projected = motion_semantic_projection(source_value)
        if (
            semantic_value is not _MISSING_SEMANTIC_VALUE
            and _canonical_strict_json_value(semantic_value)
            != _canonical_strict_json_value(projected)
        ):
            raise ValueError(
                "motion state semantic value conflicts with deterministic projection"
            )
        return cls(
            source_path=source_path,
            source_value_json=_canonical_strict_json_value(source_value),
            semantic_value_json=_canonical_strict_json_value(projected),
        )

    @classmethod
    def from_dict(cls, raw: Mapping[str, Any]) -> "MotionStateBinding":
        if not isinstance(raw, Mapping):
            raise TypeError("motion state binding must be an object")
        allowed = {"source_path", "source_value_json", "semantic_value_json"}
        if set(raw) != allowed:
            raise ValueError(
                "motion state binding requires exactly source_path and "
                "source_value_json, and semantic_value_json"
            )
        if not all(isinstance(raw[key], str) for key in allowed):
            raise TypeError("motion state binding fields must be strings")
        return cls(
            source_path=raw["source_path"],
            source_value_json=raw["source_value_json"],
            semantic_value_json=raw["semantic_value_json"],
        )

    def decoded_value(self) -> Any:
        return _decode_canonical_json_value(self.source_value_json)

    def to_dict(self) -> Dict[str, str]:
        return {
            "source_path": self.source_path,
            "source_value_json": self.source_value_json,
            "semantic_value_json": self.semantic_value_json,
        }


@dataclass(frozen=True)
class MotionAdmission:
    """Hash-bound proof that motion owns at least three exact source states."""

    basis: MotionAdmissionBasis
    state_collection_path: str
    states: Tuple[MotionStateBinding, ...]
    admission_sha256: str
    version: str = "1.0"

    def __post_init__(self) -> None:
        if self.version != "1.0":
            raise ValueError("unsupported motion admission version")
        if not isinstance(self.basis, MotionAdmissionBasis):
            raise TypeError("motion admission basis is invalid")
        if not is_canonical_jsonpath(
            self.state_collection_path,
            allow_root=False,
        ):
            raise ValueError(
                "motion admission state_collection_path must be a canonical non-root JSONPath"
            )
        if not isinstance(self.states, tuple) or not all(
            isinstance(state, MotionStateBinding) for state in self.states
        ):
            raise TypeError(
                "motion admission states must contain MotionStateBinding values"
            )
        if len(self.states) < 3:
            raise ValueError("motion admission requires at least three source states")
        paths = [state.source_path for state in self.states]
        if len(set(paths)) != len(paths):
            raise ValueError("motion admission source state paths must be unique")
        collection_tokens = parse_jsonpath(self.state_collection_path)
        state_indices = []
        for state in self.states:
            state_tokens = parse_jsonpath(state.source_path)
            if (
                len(state_tokens) != len(collection_tokens) + 1
                or state_tokens[: len(collection_tokens)] != collection_tokens
                or not isinstance(state_tokens[-1], int)
            ):
                raise ValueError(
                    "motion admission states must be direct indexed children of "
                    "state_collection_path"
                )
            state_indices.append(state_tokens[-1])
        if state_indices != sorted(state_indices):
            raise ValueError(
                "motion admission states must preserve strictly increasing source array order"
            )
        source_values = [
            motion_json_semantic_key(
                _decode_canonical_json_value(state.source_value_json)
            )
            for state in self.states
        ]
        if len(set(source_values)) < 3:
            raise ValueError(
                "motion admission requires at least three distinct exact source states"
            )
        semantic_values = [
            motion_json_semantic_key(
                _decode_canonical_json_value(state.semantic_value_json)
            )
            for state in self.states
        ]
        if len(set(semantic_values)) < 3:
            raise ValueError(
                "motion admission requires at least three distinct source states"
            )
        if not isinstance(self.admission_sha256, str) or not _SHA256_RE.fullmatch(
            self.admission_sha256
        ):
            raise ValueError(
                "motion admission admission_sha256 must be lowercase SHA-256"
            )
        if self.admission_sha256 != self.expected_admission_sha256():
            raise ValueError("motion admission digest mismatch")

    def expected_admission_sha256(self) -> str:
        encoded = json.dumps(
            {
                "version": self.version,
                "basis": self.basis.value,
                "state_collection_path": self.state_collection_path,
                "states": [state.to_dict() for state in self.states],
            },
            ensure_ascii=False,
            sort_keys=True,
            separators=(",", ":"),
        ).encode("utf-8")
        return hashlib.sha256(encoded).hexdigest()

    @classmethod
    def build(
        cls,
        *,
        basis: MotionAdmissionBasis,
        states: Sequence[MotionStateBinding],
    ) -> "MotionAdmission":
        normalized = tuple(states)
        if not normalized:
            raise ValueError("motion admission requires at least three source states")
        first_tokens = parse_jsonpath(normalized[0].source_path)
        if not first_tokens or not isinstance(first_tokens[-1], int):
            raise ValueError(
                "motion admission states must be indexed source collection children"
            )
        state_collection_path = encode_jsonpath(first_tokens[:-1])
        encoded = json.dumps(
            {
                "version": "1.0",
                "basis": basis.value
                if isinstance(basis, MotionAdmissionBasis)
                else basis,
                "state_collection_path": state_collection_path,
                "states": [state.to_dict() for state in normalized],
            },
            ensure_ascii=False,
            sort_keys=True,
            separators=(",", ":"),
        ).encode("utf-8")
        return cls(
            basis=basis,
            state_collection_path=state_collection_path,
            states=normalized,
            admission_sha256=hashlib.sha256(encoded).hexdigest(),
        )

    @classmethod
    def from_dict(cls, raw: Mapping[str, Any]) -> "MotionAdmission":
        if not isinstance(raw, Mapping):
            raise TypeError("motion_admission must be an object")
        allowed = {
            "version",
            "basis",
            "state_collection_path",
            "states",
            "admission_sha256",
        }
        if set(raw) != allowed:
            raise ValueError(
                "motion_admission requires exactly version, basis, "
                "state_collection_path, states, and admission_sha256"
            )
        for key in (
            "version",
            "basis",
            "state_collection_path",
            "admission_sha256",
        ):
            if not isinstance(raw[key], str):
                raise TypeError("motion_admission.%s must be a string" % key)
        states = raw["states"]
        if isinstance(states, (str, bytes)) or not isinstance(states, (list, tuple)):
            raise TypeError("motion_admission.states must be an array")
        return cls(
            version=raw["version"],
            basis=MotionAdmissionBasis(raw["basis"]),
            state_collection_path=raw["state_collection_path"],
            states=tuple(MotionStateBinding.from_dict(item) for item in states),
            admission_sha256=raw["admission_sha256"],
        )

    def validate_against_evidence(self, evidence: Sequence[VisualDatum]) -> None:
        evidence_by_path = {datum.source_path: datum for datum in evidence}
        for state in self.states:
            if state.source_path not in evidence_by_path:
                raise ValueError(
                    "motion admission state path is absent from VisualSpec evidence: "
                    + state.source_path
                )
            datum = evidence_by_path[state.source_path]
            if not evidence_path_is_display_authorized(
                datum.source_path,
                datum.representation_authority,
            ):
                raise ValueError(
                    "motion admission state is not display-authorized VisualSpec "
                    "evidence: " + state.source_path
                )
            expected_value = state.decoded_value()
            if not datum.matches_source_value(expected_value):
                raise ValueError(
                    "motion admission state value conflicts with VisualSpec evidence: "
                    + state.source_path
                )

    def to_dict(self) -> Dict[str, Any]:
        return {
            "version": self.version,
            "basis": self.basis.value,
            "state_collection_path": self.state_collection_path,
            "states": [state.to_dict() for state in self.states],
            "admission_sha256": self.admission_sha256,
        }


def _unique(values: Iterable[Any]) -> Tuple[Any, ...]:
    result = []
    seen = set()
    for value in values:
        if value not in seen:
            result.append(value)
            seen.add(value)
    return tuple(result)


def select_modality(
    scores: ModalityScores, feature_gate: Optional[FeatureGate] = None
) -> Tuple[Modality, Tuple[Modality, ...], str]:
    """Select a medium and deterministic fallback chain.

    Video has an intentionally high burden of proof: it is selected only when
    available and at least 15 points more useful than the best static
    alternative (text or image). This prevents decorative motion.
    """

    gate = feature_gate or FeatureGate()
    best_supported_static = scores.text
    if gate.images:
        best_supported_static = max(best_supported_static, scores.image)
    video_eligible = (
        gate.videos
        and scores.video >= best_supported_static + 15
    )
    if video_eligible:
        selected = Modality.VIDEO
        reason = (
            "video adds temporal meaning and beats the best static medium "
            "by at least 15 points"
        )
    elif gate.images and scores.image > scores.text:
        selected = Modality.IMAGE
        reason = "image communicates the relationships more efficiently than text"
    else:
        selected = Modality.TEXT
        reason = "text is the clearest supported medium for this payload"

    if selected is Modality.VIDEO:
        fallback = [Modality.VIDEO]
        if gate.images:
            fallback.append(Modality.IMAGE)
        fallback.append(Modality.TEXT)
    elif selected is Modality.IMAGE:
        fallback = [Modality.IMAGE, Modality.TEXT]
    else:
        fallback = [Modality.TEXT]
    return selected, tuple(fallback), reason


def strategy_fallback_for(
    role: RepresentationRole,
    selected: Modality,
    feature_gate: Optional[FeatureGate] = None,
) -> Tuple[str, ...]:
    """Return the canonical representation-aware degradation path."""

    gate = feature_gate or FeatureGate()
    if role is RepresentationRole.HYBRID and selected is Modality.VIDEO:
        raise ValueError(
            "generated hybrid-motion is unsupported; use static hybrid image, "
            "deterministic evidence motion, or editorial generated motion"
        )
    if selected is Modality.TEXT:
        return ("text",)

    prefix = {
        RepresentationRole.EVIDENCE: "deterministic",
        RepresentationRole.EDITORIAL: "editorial",
        RepresentationRole.HYBRID: "hybrid",
        RepresentationRole.DOCUMENTARY: "documentary",
    }[role]
    chain = ["%s-%s" % (prefix, selected.value)]
    if selected is Modality.VIDEO and gate.images:
        chain.append("deterministic-image")
    elif selected is Modality.IMAGE and role in (
        RepresentationRole.EDITORIAL,
        RepresentationRole.HYBRID,
    ):
        chain.append("deterministic-image")
    chain.append("text")
    return tuple(_unique(chain))


def grammar_for(
    selected: Modality,
    intents: Sequence[VisualIntent],
    rich_messages: bool = True,
    representation_role: RepresentationRole = RepresentationRole.EVIDENCE,
) -> str:
    """Choose the first applicable visual grammar in priority order."""

    primary = intents[0] if intents else VisualIntent.STATE
    if selected is Modality.TEXT:
        if primary is VisualIntent.GEO_LOCATION:
            return "native-location"
        if primary is VisualIntent.DIGEST:
            return "rich-digest" if rich_messages else "html-digest"
        return "verdict-key-values"
    if representation_role is RepresentationRole.EDITORIAL:
        return "editorial-story" if selected is Modality.VIDEO else "editorial-comic"
    if representation_role is RepresentationRole.HYBRID:
        if selected is Modality.VIDEO:
            raise ValueError(
                "generated hybrid-motion is unsupported; use static hybrid image, "
                "deterministic evidence motion, or editorial generated motion"
            )
        return "illustrated-infographic"
    if representation_role is RepresentationRole.DOCUMENTARY:
        return "documentary-%s" % selected.value
    if selected is Modality.VIDEO:
        return "sequence-replay"

    image_grammars = {
        VisualIntent.VALUE_ANCHOR: "value-band",
        VisualIntent.DISCOUNT_PREMIUM: "value-band",
        VisualIntent.SPREAD: "value-band",
        VisualIntent.THRESHOLD_DISTANCE: "threshold-bullet",
        VisualIntent.DISTANCE_ROUTE: "route-map",
        VisualIntent.GEO_LOCATION: "point-map",
        VisualIntent.NETWORK: "node-link",
        VisualIntent.STATE_CHANGE: "annotated-line",
        VisualIntent.TREND: "annotated-line",
        VisualIntent.RANKING: "ranked-bars",
        VisualIntent.COMPOSITION: "stacked-composition",
        VisualIntent.UNCERTAINTY: "range-band",
        VisualIntent.BEFORE_AFTER: "aligned-bars",
        VisualIntent.TIMELINE: "event-timeline",
        VisualIntent.COMPARISON: "aligned-bars",
        VisualIntent.STATE: "hero-card",
    }
    if primary in image_grammars:
        return image_grammars[primary]
    for intent in intents[1:]:
        if intent in image_grammars:
            return image_grammars[intent]
    return "hero-evidence-source"


@dataclass(frozen=True)
class VisualSpec:
    """Stable, validated contract between semantic inspection and rendering."""

    primary_question: str
    headline: str
    answer: str
    semantic_roles: Tuple[SemanticRole, ...]
    intents: Tuple[VisualIntent, ...]
    evidence: Tuple[VisualDatum, ...]
    scores: ModalityScores
    selected_modality: Modality
    fallback_chain: Tuple[Modality, ...]
    selection_reason: str
    grammar: str
    feature_gate: FeatureGate
    representation_role: RepresentationRole = RepresentationRole.EVIDENCE
    narrative_roles: Tuple[NarrativeRole, ...] = ()
    model_gate: ModelGate = field(default_factory=ModelGate)
    source_media_receipt: Optional[SourceMediaReceipt] = None
    motion_admission: Optional[MotionAdmission] = None
    strategy_fallback_chain: Tuple[str, ...] = ()
    warnings: Tuple[str, ...] = ()
    schema_version: str = "2.0"
    _allow_legacy_untyped_v2: bool = field(
        default=False,
        repr=False,
        compare=False,
    )

    def __post_init__(self) -> None:
        if not self.strategy_fallback_chain:
            object.__setattr__(
                self,
                "strategy_fallback_chain",
                strategy_fallback_for(
                    self.representation_role,
                    self.selected_modality,
                    self.feature_gate,
                ),
            )
        self.validate()

    @property
    def delivery_format(self) -> str:
        if self.selected_modality is Modality.IMAGE:
            return "photo"
        if self.selected_modality is Modality.VIDEO:
            return "video"
        return "rich_message" if self.feature_gate.rich_messages else "html"

    def validate(self) -> None:
        if self.schema_version not in ("1.0", "2.0"):
            raise ValueError("unsupported VisualSpec schema_version")
        if not normalize_visible_semantic_text(self.primary_question):
            raise ValueError("primary_question must not be empty")
        if not normalize_visible_semantic_text(self.headline):
            raise ValueError("headline must not be empty")
        if self.answer and not normalize_visible_semantic_text(self.answer):
            raise ValueError("answer must be empty or contain visible text")
        if not self.semantic_roles:
            raise ValueError("at least one semantic role is required")
        if not self.intents:
            raise ValueError("at least one visual intent is required")
        if len(self.intents) > 3:
            raise ValueError(
                "VisualSpec supports one primary and at most two secondary intents"
            )
        if len(set(self.semantic_roles)) != len(self.semantic_roles):
            raise ValueError("semantic_roles must be unique")
        if len(set(self.intents)) != len(self.intents):
            raise ValueError("intents must be unique")
        if len(set(self.narrative_roles)) != len(self.narrative_roles):
            raise ValueError("narrative_roles must be unique")
        evidence_paths = [datum.source_path for datum in self.evidence]
        if len(set(evidence_paths)) != len(evidence_paths):
            raise ValueError("evidence source_path values must be unique")
        if self.schema_version == "2.0":
            missing_typed = [
                datum.source_path
                for datum in self.evidence
                if datum.source_value_json is None
                or datum.representation_authority is None
            ]
            if missing_typed and not self._allow_legacy_untyped_v2:
                raise ValueError(
                    "VisualSpec 2.0 evidence requires source_value_json and "
                    "representation_authority: " + ", ".join(missing_typed)
                )
            if self._allow_legacy_untyped_v2:
                legacy_exact = all(
                    datum.source_value_json is None
                    and datum.representation_authority is None
                    for datum in self.evidence
                )
                if not legacy_exact:
                    raise ValueError(
                        "legacy untyped VisualSpec compatibility requires every "
                        "evidence item to omit both typed fields"
                    )
        undeclared_roles = {
            datum.role for datum in self.evidence
        } - set(self.semantic_roles)
        if undeclared_roles:
            raise ValueError(
                "evidence roles must be declared in semantic_roles: "
                + ", ".join(sorted(role.value for role in undeclared_roles))
            )
        expected, expected_fallback, _ = select_modality(
            self.scores, self.feature_gate
        )
        if self.selected_modality is not expected:
            raise ValueError("selected_modality does not match scores and feature gates")
        if self.fallback_chain != expected_fallback:
            raise ValueError("fallback_chain does not match selected modality")
        if not self.feature_gate.supports(self.selected_modality):
            raise ValueError("selected modality is not supported by feature gate")
        if self.selected_modality is not Modality.TEXT and not any(
            visual_datum_has_representation_evidence(datum)
            for datum in self.evidence
        ):
            raise ValueError(
                "non-text visual requires non-control source evidence"
            )
        if self.selected_modality is Modality.VIDEO:
            best_supported_static = self.scores.text
            if self.feature_gate.images:
                best_supported_static = max(
                    best_supported_static, self.scores.image
                )
            if self.scores.video < best_supported_static + 15:
                raise ValueError(
                    "video must beat the best supported static medium "
                    "by at least 15 points"
                )
        expected_grammar = grammar_for(
            self.selected_modality,
            self.intents,
            self.feature_gate.rich_messages,
            self.representation_role,
        )
        if self.grammar != expected_grammar:
            raise ValueError(
                "grammar does not match selected modality and primary intent"
            )
        if not normalize_visible_semantic_text(self.selection_reason):
            raise ValueError("selection_reason must not be empty")
        expected_strategy_fallback = strategy_fallback_for(
            self.representation_role,
            self.selected_modality,
            self.feature_gate,
        )
        if self.strategy_fallback_chain != expected_strategy_fallback:
            raise ValueError(
                "strategy_fallback_chain does not match representation and modality"
            )
        if self.schema_version == "1.0":
            if self.selected_modality is Modality.VIDEO:
                raise ValueError(
                    "VisualSpec 1.0 video lacks motion provenance; upgrade to schema 2.0"
                )
            if self.representation_role is not RepresentationRole.EVIDENCE:
                raise ValueError("VisualSpec 1.0 supports only evidence representation")
            if self.narrative_roles:
                raise ValueError("VisualSpec 1.0 does not support narrative_roles")
            if self.model_gate != ModelGate():
                raise ValueError("VisualSpec 1.0 does not support model_gate")
            if self.motion_admission is not None:
                raise ValueError("VisualSpec 1.0 does not support motion_admission")
            return
        if self.selected_modality is Modality.TEXT:
            if self.representation_role is not RepresentationRole.EVIDENCE:
                raise ValueError("text carrier supports only evidence representation")
        elif self.representation_role in (
            RepresentationRole.EDITORIAL,
            RepresentationRole.HYBRID,
        ):
            if not self.narrative_roles:
                raise ValueError(
                    "editorial and hybrid representations require narrative_roles"
                )
            if not self.evidence:
                raise ValueError(
                    "editorial and hybrid representations require source evidence"
                )
            if not self.model_gate.supports_generation(self.selected_modality):
                raise ValueError(
                    "editorial and hybrid representations require planner, "
                    "generator, and vision critic model gates"
                )
        elif self.representation_role is RepresentationRole.DOCUMENTARY:
            if not self.evidence:
                raise ValueError("documentary representation requires source evidence")
            if self.source_media_receipt is None:
                raise ValueError(
                    "documentary representation requires a hash-bound source media receipt"
                )
            if not any(
                datum.value == self.source_media_receipt.source_url
                and evidence_path_is_display_authorized(
                    datum.source_path,
                    datum.representation_authority,
                )
                for datum in self.evidence
            ):
                raise ValueError(
                    "documentary source_media_receipt.source_url must exact-match "
                    "a display-authorized VisualSpec evidence value"
                )
            expected_kind = SourceMediaKind(self.selected_modality.value)
            if self.source_media_receipt.media_kind is not expected_kind:
                raise ValueError(
                    "documentary carrier must exact-match source_media_receipt.media_kind"
                )
        elif self.narrative_roles:
            raise ValueError(
                "evidence representation must not declare narrative_roles"
            )
        if (
            self.representation_role is RepresentationRole.HYBRID
            and self.selected_modality is Modality.VIDEO
        ):
            raise ValueError(
                "generated hybrid-motion is unsupported; use static hybrid image or "
                "deterministic evidence motion"
            )
        if (
            self.representation_role is not RepresentationRole.DOCUMENTARY
            and self.source_media_receipt is not None
        ):
            raise ValueError(
                "source_media_receipt is valid only for documentary representation"
            )
        if self.selected_modality is Modality.VIDEO and self.representation_role in (
            RepresentationRole.EVIDENCE,
            RepresentationRole.EDITORIAL,
        ):
            if self.motion_admission is None:
                raise ValueError(
                    "evidence/editorial video requires a hash-bound motion_admission"
                )
            self.motion_admission.validate_against_evidence(self.evidence)
            if (
                self.representation_role is RepresentationRole.EDITORIAL
                and self.motion_admission.basis
                is not MotionAdmissionBasis.TRUSTED_ART_DIRECTION
            ):
                raise ValueError(
                    "generated editorial video requires trusted-art-direction "
                    "motion admission"
                )
        elif self.motion_admission is not None:
            raise ValueError(
                "motion_admission is valid only for evidence/editorial video"
            )

    def to_dict(self) -> Dict[str, Any]:
        result: Dict[str, Any] = {
            "schema_version": self.schema_version,
            "primary_question": self.primary_question,
            "headline": self.headline,
            "answer": self.answer,
            "semantic_roles": [role.value for role in self.semantic_roles],
            "intents": [intent.value for intent in self.intents],
            "evidence": [datum.to_dict() for datum in self.evidence],
            "scores": self.scores.to_dict(),
            "selected_modality": self.selected_modality.value,
            "delivery_format": self.delivery_format,
            "fallback_chain": [item.value for item in self.fallback_chain],
            "selection_reason": self.selection_reason,
            "grammar": self.grammar,
            "feature_gate": self.feature_gate.to_dict(),
            "warnings": list(self.warnings),
        }
        if self.schema_version == "2.0":
            result.update(
                {
                    "representation_role": self.representation_role.value,
                    "narrative_roles": [role.value for role in self.narrative_roles],
                    "model_gate": self.model_gate.to_dict(),
                    "strategy_fallback_chain": list(self.strategy_fallback_chain),
                }
            )
            # Keep non-documentary VisualSpec 2.0 canonical bytes stable.  A
            # documentary receipt is meaningful evidence; a synthetic null is
            # not, and must not invalidate an unrelated pre-provider receipt.
            if self.source_media_receipt is not None:
                result["source_media_receipt"] = self.source_media_receipt.to_dict()
            if self.motion_admission is not None:
                result["motion_admission"] = self.motion_admission.to_dict()
        return result

    @classmethod
    def from_dict(
        cls,
        raw: Mapping[str, Any],
        *,
        allow_legacy_untyped_v2: bool = False,
    ) -> "VisualSpec":
        if not isinstance(raw, Mapping):
            raise TypeError("VisualSpec must be an object")
        common_fields = {
            "schema_version",
            "primary_question",
            "headline",
            "answer",
            "semantic_roles",
            "intents",
            "evidence",
            "scores",
            "selected_modality",
            "delivery_format",
            "fallback_chain",
            "selection_reason",
            "grammar",
            "feature_gate",
            "warnings",
        }
        representation_fields = {
            "representation_role",
            "narrative_roles",
            "model_gate",
            "source_media_receipt",
            "motion_admission",
            "strategy_fallback_chain",
        }
        unknown_fields = set(raw) - common_fields - representation_fields
        if unknown_fields:
            raise ValueError(
                "VisualSpec contains unsupported top-level fields: "
                + ", ".join(sorted(str(value) for value in unknown_fields))
            )
        schema_version = str(raw.get("schema_version", "1.0"))
        if schema_version not in ("1.0", "2.0"):
            raise ValueError("unsupported VisualSpec schema_version")
        gate = FeatureGate.from_dict(raw.get("feature_gate"))
        if schema_version == "1.0" and any(
            key in raw
            for key in (
                "representation_role",
                "narrative_roles",
                "model_gate",
                "source_media_receipt",
                "motion_admission",
                "strategy_fallback_chain",
            )
        ):
            raise ValueError("VisualSpec 1.0 must not contain 2.0 representation fields")
        representation_role = (
            RepresentationRole(str(raw.get("representation_role", "evidence")))
            if schema_version == "2.0"
            else RepresentationRole.EVIDENCE
        )
        narrative_roles = (
            tuple(
                NarrativeRole(str(value))
                for value in raw.get("narrative_roles", ())
            )
            if schema_version == "2.0"
            else ()
        )
        model_gate = (
            ModelGate.from_dict(raw.get("model_gate"))
            if schema_version == "2.0"
            else ModelGate()
        )
        source_media_raw = raw.get("source_media_receipt")
        source_media_receipt = (
            SourceMediaReceipt.from_dict(source_media_raw)
            if schema_version == "2.0" and source_media_raw is not None
            else None
        )
        motion_admission_raw = raw.get("motion_admission")
        motion_admission = (
            MotionAdmission.from_dict(motion_admission_raw)
            if schema_version == "2.0" and motion_admission_raw is not None
            else None
        )
        scores = ModalityScores.from_dict(raw["scores"])
        selected = Modality(str(raw["selected_modality"]))
        fallback_raw = raw.get("fallback_chain")
        if fallback_raw is None:
            _, fallback, _ = select_modality(scores, gate)
        else:
            fallback = tuple(Modality(str(value)) for value in fallback_raw)
        strategy_fallback_raw = raw.get("strategy_fallback_chain")
        if strategy_fallback_raw is not None and (
            isinstance(strategy_fallback_raw, str)
            or not isinstance(strategy_fallback_raw, (list, tuple))
        ):
            raise TypeError("strategy_fallback_chain must be an array of strings")
        if strategy_fallback_raw is not None and not all(
            isinstance(value, str) and value.strip()
            for value in strategy_fallback_raw
        ):
            raise ValueError(
                "strategy_fallback_chain entries must be non-empty strings"
            )
        strategy_fallback = (
            tuple(str(value) for value in strategy_fallback_raw)
            if strategy_fallback_raw is not None
            else strategy_fallback_for(representation_role, selected, gate)
        )
        evidence_raw = raw.get("evidence", ())
        if isinstance(evidence_raw, (str, bytes)) or not isinstance(
            evidence_raw, (list, tuple)
        ):
            raise TypeError("VisualSpec evidence must be an array")
        evidence_items = []
        for value in evidence_raw:
            if not isinstance(value, Mapping):
                raise TypeError("VisualSpec evidence entries must be objects")
            migrated = dict(value)
            if schema_version == "1.0" and "source_path" in migrated:
                try:
                    migrated["source_path"] = canonicalize_legacy_jsonpath(
                        str(migrated["source_path"])
                    )
                except ValueError as exc:
                    raise ValueError(
                        "VisualSpec 1.0 source_path cannot be migrated: %s"
                        % migrated["source_path"]
                    ) from exc
            evidence_items.append(VisualDatum.from_dict(migrated))
        legacy_untyped_v2 = (
            allow_legacy_untyped_v2
            and schema_version == "2.0"
            and bool(evidence_items)
            and all(
                datum.source_value_json is None
                and datum.representation_authority is None
                for datum in evidence_items
            )
        )
        result = cls(
            schema_version=schema_version,
            primary_question=str(raw["primary_question"]),
            headline=str(raw["headline"]),
            answer=str(raw.get("answer", "")),
            semantic_roles=tuple(
                SemanticRole(str(value)) for value in raw["semantic_roles"]
            ),
            intents=tuple(VisualIntent(str(value)) for value in raw["intents"]),
            evidence=tuple(evidence_items),
            scores=scores,
            selected_modality=selected,
            fallback_chain=fallback,
            selection_reason=str(raw.get("selection_reason", "")),
            grammar=str(raw["grammar"]),
            feature_gate=gate,
            representation_role=representation_role,
            narrative_roles=narrative_roles,
            model_gate=model_gate,
            source_media_receipt=source_media_receipt,
            motion_admission=motion_admission,
            strategy_fallback_chain=strategy_fallback,
            warnings=tuple(str(value) for value in raw.get("warnings", ())),
            _allow_legacy_untyped_v2=legacy_untyped_v2,
        )
        if (
            "delivery_format" in raw
            and raw["delivery_format"] != result.delivery_format
        ):
            raise ValueError(
                "delivery_format does not match selected modality and feature gates"
            )
        return result


def make_visual_spec(
    *,
    primary_question: str,
    headline: str,
    answer: str,
    semantic_roles: Sequence[SemanticRole],
    intents: Sequence[VisualIntent],
    evidence: Sequence[VisualDatum],
    scores: ModalityScores,
    feature_gate: Optional[FeatureGate] = None,
    representation_role: RepresentationRole = RepresentationRole.EVIDENCE,
    narrative_roles: Sequence[NarrativeRole] = (),
    model_gate: Optional[ModelGate] = None,
    source_media_receipt: Optional[SourceMediaReceipt] = None,
    motion_admission: Optional[MotionAdmission] = None,
    warnings: Sequence[str] = (),
) -> VisualSpec:
    """Construct a VisualSpec without allowing inconsistent decision fields."""

    gate = feature_gate or FeatureGate()
    unique_roles = _unique(semantic_roles)
    unique_intents = _unique(intents)
    unique_narrative_roles = _unique(narrative_roles)
    selected, fallback, reason = select_modality(scores, gate)
    grammar = grammar_for(
        selected,
        unique_intents,
        gate.rich_messages,
        representation_role,
    )
    models = model_gate or ModelGate()
    normalized_warnings = list(warnings)
    if not gate.rich_messages:
        normalized_warnings.append(
            "Rich Messages unavailable; use escaped Telegram HTML fallback."
        )
    if not gate.images:
        normalized_warnings.append("Image delivery unavailable.")
    if not gate.videos:
        normalized_warnings.append("Video delivery unavailable.")
    motion_source_json = {
        state.source_path: state.source_value_json
        for state in motion_admission.states
    } if motion_admission is not None else {}
    typed_evidence = []
    for datum in evidence:
        if not isinstance(datum, VisualDatum):
            raise TypeError("evidence entries must be VisualDatum values")
        if (
            datum.source_value_json is not None
            and datum.representation_authority is not None
        ):
            typed_evidence.append(datum)
            continue
        authority = datum.representation_authority
        if authority is None:
            authority = (
                EvidenceAuthority.SOURCE
                if evidence_path_is_display_authorized(
                    datum.source_path,
                    EvidenceAuthority.SOURCE,
                )
                else EvidenceAuthority.AUDIT_ONLY
            )
        typed_evidence.append(
            VisualDatum(
                label=datum.label,
                value=datum.value,
                role=datum.role,
                source_path=datum.source_path,
                unit=datum.unit,
                source_value_json=(
                    datum.source_value_json
                    if datum.source_value_json is not None
                    else motion_source_json[datum.source_path]
                    if datum.source_path in motion_source_json
                    else canonical_source_json(datum.value)
                ),
                representation_authority=authority,
            )
        )
    return VisualSpec(
        primary_question=primary_question,
        headline=headline,
        answer=answer,
        semantic_roles=unique_roles,
        intents=unique_intents,
        evidence=tuple(typed_evidence),
        scores=scores,
        selected_modality=selected,
        fallback_chain=fallback,
        selection_reason=reason,
        grammar=grammar,
        feature_gate=gate,
        representation_role=representation_role,
        narrative_roles=unique_narrative_roles,
        model_gate=models,
        source_media_receipt=source_media_receipt,
        motion_admission=motion_admission,
        strategy_fallback_chain=strategy_fallback_for(
            representation_role, selected, gate
        ),
        warnings=_unique(normalized_warnings),
    )
