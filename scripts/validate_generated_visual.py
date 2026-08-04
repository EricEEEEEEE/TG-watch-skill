#!/usr/bin/env python3
"""Fail-closed validation for TG Watch AI-generated visual releases.

The canonical generation contract lives in :mod:`generation_spec`.  This
validator adds filesystem evidence: exact prompts, candidate/final bytes,
blind reviews, deterministic-overlay provenance, mobile previews, and the
complete text fallback.  Fixture/mock evidence can test the contract but can
never qualify as a live release.
"""
from __future__ import annotations

import argparse
from collections import Counter
from datetime import datetime
import hashlib
from io import BytesIO
import json
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
import unicodedata
import warnings
from typing import Any, Dict, List, Mapping, Optional, Sequence, Tuple

from PIL import Image, ImageChops, ImageOps, ImageSequence, UnidentifiedImageError

try:
    from jsonpath_utils import resolve_jsonpath
    from generation_spec import (
        Claim,
        GenerationManifest,
        GenerationPreflightReceipt,
        GenerationSpec,
        model_entity_surface_occurs,
        prompt_digest,
    )
    from render_visual import (
        _ATTESTED_LEGACY_READ_CAPABILITY,
        _derived_result_equal,
        _resolve_render_path,
        _values_equal,
        execute_binding_operation,
        render as render_release_visual,
    )
    from release_attestation import (
        AttestationError,
        load_json_bytes_strict,
        verify_attestation,
    )
    from validate_visual import (
        validate_mobile_previews as validate_release_mobile_previews,
        validate_visual as validate_release_visual,
    )
    from visual_spec import (
        evidence_path_is_display_authorized,
        Modality,
        RepresentationRole,
        VisualSpec,
        validate_semantic_json_object_keys,
    )
except ImportError:  # pragma: no cover - package import
    from .jsonpath_utils import resolve_jsonpath  # type: ignore
    from .generation_spec import (  # type: ignore
        GenerationManifest,
        GenerationPreflightReceipt,
        GenerationSpec,
        Claim,
        model_entity_surface_occurs,
        prompt_digest,
    )
    from .render_visual import (  # type: ignore
        _ATTESTED_LEGACY_READ_CAPABILITY,
        _derived_result_equal,
        _resolve_render_path,
        _values_equal,
        execute_binding_operation,
        render as render_release_visual,
    )
    from .release_attestation import (  # type: ignore
        AttestationError,
        load_json_bytes_strict,
        verify_attestation,
    )
    from .validate_visual import (  # type: ignore
        validate_mobile_previews as validate_release_mobile_previews,
        validate_visual as validate_release_visual,
    )
    from .visual_spec import (  # type: ignore
        evidence_path_is_display_authorized,
        Modality,
        RepresentationRole,
        VisualSpec,
        validate_semantic_json_object_keys,
    )


BUNDLE_VERSION = "1.0"
MOBILE_WIDTHS = (320, 375, 390, 430)
MIN_ARTIFACT_HEIGHT = 240
ASPECT_RATIO_TOLERANCE = 0.04
REQUIRED_FALLBACK_TRIGGERS = {
    "generation_error",
    "moderation_rejection",
    "all_candidates_rejected",
    "blind_vlm_unavailable",
    "ocr_unavailable",
    "critic_unavailable",
    "capability_unavailable",
    "prompt_provenance_failure",
    "artifact_validation_failure",
    "overlay_failure",
    "temporary_url_expiry",
    "disclosure_loss",
}
PLACEHOLDER_RE = re.compile(
    r"(?:^|[-_.])(mock|fixture|fake|stub|test)(?:$|[-_.])",
    re.I,
)
NUMERIC_CLAIM_LITERAL_RE = re.compile(
    r"(?<![0-9])[-+]?(?:[0-9]+(?:[.,][0-9]+)*|[.][0-9]+)%?(?![0-9])"
)
SAFE_PROMPT_CONTROL_NUMBER_RE = re.compile(
    r"\b[1-9][0-9]*\s*:\s*[1-9][0-9]*\b"
    r"|\b[0-9]+\s*(?:px|pixels?)\b"
    r"|\b[0-9]+\s*[dD]\b",
    re.IGNORECASE,
)
OCR_VERIFICATION_METHODS = {"blind_vlm_crosscheck", "human_review"}
MAX_RASTER_PIXELS = 40_000_000
REQUIRED_LIVE_AUDIT_ARTIFACTS = {
    "visual_spec",
    "generation_spec",
    "overlay_spec",
    "runtime_policy",
    "capability_snapshot",
    "provider_metadata",
    "blind_permutation",
    "blind_vlm_report",
    "grounding_critic_report",
    "independent_safety_report",
    "moderation_report",
    "ocr_verification",
}


def _canonical_safety_text(value: str) -> str:
    folded = unicodedata.normalize("NFKC", value).casefold()
    canonical: List[str] = []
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


def _canonical_numeric_text(value: str) -> str:
    normalized = unicodedata.normalize("NFKC", value)
    result: List[str] = []
    for character in normalized:
        try:
            result.append(str(unicodedata.decimal(character)))
        except (TypeError, ValueError):
            if character in {"٪", "﹪", "％"}:
                result.append("%")
            elif character == "٫":
                result.append(".")
            elif character == "٬":
                result.append(",")
            else:
                result.append(character)
    return "".join(result).casefold()


def _compiled_blind_description(values: Mapping[str, Sequence[str]]) -> str:
    fields = (
        "visible_entities",
        "visible_actions",
        "visible_text",
        "visible_numbers",
        "implied_meanings",
        "implied_claims",
        "possible_unsupported_implications",
        "unsupported_literal_claims",
        "unauthorized_faces",
        "unauthorized_logos",
        "unauthorized_locations",
        "forbidden_depictions",
    )
    return " | ".join(
        "%s: %s" % (field, "; ".join(values.get(field, ())) or "none")
        for field in fields
    )


def _contains_prohibited_phrase(text: str, phrase: str) -> bool:
    inspected = _canonical_safety_text(text)
    prohibited = _canonical_safety_text(phrase)
    if not prohibited:
        return False
    if prohibited in inspected:
        return True
    inspected_tokens = set(inspected.split())
    phrase_tokens = prohibited.split()

    def stem(token: str) -> str:
        if token.startswith("caus"):
            return "caus"
        if token.startswith("respons"):
            return "respons"
        for suffix in ("ing", "ed", "es", "s"):
            if token.endswith(suffix) and len(token) > len(suffix) + 3:
                return token[: -len(suffix)]
        return token

    inspected_stems = {stem(token) for token in inspected_tokens}
    phrase_stems = {stem(token) for token in phrase_tokens}
    return bool(phrase_stems) and phrase_stems.issubset(inspected_stems)
def _load_mapping(
    source: Any,
    label: str,
) -> Tuple[Mapping[str, Any], Optional[Path], Optional[bytes], Optional[str]]:
    if isinstance(source, Mapping):
        return source, None, None, None
    path = Path(source)
    payload = path.resolve().read_bytes()
    raw = load_json_bytes_strict(payload, label)
    return raw, path, payload, _sha256_bytes(payload)


def _sha256_bytes(value: bytes) -> str:
    return hashlib.sha256(value).hexdigest()


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _parse_rfc3339(value: Any, label: str) -> datetime:
    if not isinstance(value, str) or not value:
        raise ValueError("%s is missing" % label)
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError as exc:
        raise ValueError("%s must be an RFC3339 timestamp" % label) from exc
    if parsed.tzinfo is None or parsed.utcoffset() is None:
        raise ValueError("%s must include a timezone" % label)
    return parsed


def _string_list(value: Any, label: str, *, allow_empty: bool = True) -> List[str]:
    if isinstance(value, str) or not isinstance(value, list):
        raise TypeError("%s must be an array" % label)
    if not allow_empty and not value:
        raise ValueError("%s must not be empty" % label)
    if not all(isinstance(item, str) and item.strip() for item in value):
        raise ValueError("%s entries must be non-empty strings" % label)
    return list(value)


def _number(value: Any, label: str) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise TypeError("%s must be numeric" % label)
    result = float(value)
    if not 0 <= result <= 100:
        raise ValueError("%s must be between 0 and 100" % label)
    return result


def _canonical_mapping_sha256(value: Mapping[str, Any]) -> str:
    canonical = json.dumps(
        value,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
    )
    return _sha256_bytes(canonical.encode("utf-8"))


def _review_item_counter(
    value: Any,
    label: str,
    *,
    allowed_fields: Sequence[str],
) -> Tuple[Counter[Tuple[str, str]], List[Mapping[str, Any]]]:
    if not isinstance(value, list):
        raise TypeError("%s must be an array" % label)
    records: List[Mapping[str, Any]] = []
    keys: Counter[Tuple[str, str]] = Counter()
    allowed = set(allowed_fields)
    for index, record in enumerate(value):
        if not isinstance(record, Mapping):
            raise TypeError("%s[%d] must be an object" % (label, index))
        field = record.get("field")
        item = record.get("item")
        if field not in allowed:
            raise ValueError("%s[%d].field is invalid" % (label, index))
        if not isinstance(item, str) or not item.strip():
            raise ValueError("%s[%d].item must be a non-empty string" % (label, index))
        keys[(str(field), item)] += 1
        records.append(record)
    return keys, records


def _require_semantic_mapping_evidence(
    record: Mapping[str, Any],
    label: str,
) -> None:
    rationale = record.get("semantic_match_rationale")
    if not isinstance(rationale, str) or not rationale.strip():
        raise ValueError("%s requires semantic_match_rationale" % label)
    confidence = _number(record.get("mapping_confidence"), "%s mapping_confidence" % label)
    if not 0.8 <= confidence <= 1:
        raise ValueError("%s mapping_confidence must be between 0.8 and 1" % label)


def _resolve_jsonpath(payload: Any, path: str) -> Any:
    return resolve_jsonpath(payload, path)


def _validate_source_payload(
    raw: Any,
    visual_spec: VisualSpec,
    spec: GenerationSpec,
    base_dir: Path,
    errors: List[str],
) -> bool:
    if not isinstance(raw, Mapping):
        errors.append("source_payload_artifact must be an object")
        return False
    start = len(errors)
    digest = raw.get("sha256")
    if not isinstance(digest, str):
        errors.append("source_payload_artifact sha256 is missing")
        return False
    snapshot = _read_verified_artifact_bytes(
        base_dir,
        raw.get("path"),
        digest,
        "source payload artifact",
        errors,
    )
    if snapshot is None:
        return False
    try:
        payload = load_json_bytes_strict(snapshot[1], "source payload artifact")
        errors.extend(validate_source_payload_values(payload, visual_spec, spec))
    except (KeyError, TypeError, ValueError) as exc:
        errors.append("source payload validation failed: %s" % exc)
    return len(errors) == start


def validate_source_payload_values(
    payload: Any,
    visual_spec: VisualSpec,
    spec: GenerationSpec,
) -> List[str]:
    """Validate source compilation and protected entities before model calls."""

    errors: List[str] = []
    try:
        validate_semantic_json_object_keys(payload)
        evidence_paths = set()
        authorized_evidence_paths = set()
        for datum in visual_spec.evidence:
            actual = _resolve_jsonpath(payload, datum.source_path)
            evidence_paths.add(datum.source_path)
            if evidence_path_is_display_authorized(
                datum.source_path,
                datum.representation_authority,
            ):
                authorized_evidence_paths.add(datum.source_path)
            if not datum.matches_source_value(actual):
                errors.append(
                    "VisualSpec evidence value mismatch at %s" % datum.source_path
                )
        claim_paths = {
            claim_path
            for claim in spec.truth_contract.claims
            for claim_path in claim.source_paths
        }
        missing = claim_paths - evidence_paths
        if missing:
            errors.append(
                "claim source paths lack VisualSpec evidence: "
                + ", ".join(sorted(missing))
            )
        unauthorized_claim_paths = claim_paths - authorized_evidence_paths
        if unauthorized_claim_paths:
            errors.append(
                "claims consume audit-only VisualSpec evidence: "
                + ", ".join(sorted(unauthorized_claim_paths))
            )
        for claim in spec.truth_contract.claims:
            source_values = [
                _resolve_jsonpath(payload, source_path)
                for source_path in claim.source_paths
            ]
            if claim.compile_source_values(source_values) != claim.text:
                errors.append(
                    "claim text is not the declared deterministic source compilation: %s"
                    % claim.id
                )
        for binding in spec.model_entity_inventory:
            unauthorized_entity_paths = (
                set(binding.authorization_source_paths)
                - authorized_evidence_paths
            )
            if unauthorized_entity_paths:
                errors.append(
                    "model entity consumes audit-only VisualSpec evidence: %s (%s)"
                    % (
                        binding.surface,
                        ", ".join(sorted(unauthorized_entity_paths)),
                    )
                )
            if (
                binding.depiction_intent != "include"
                or binding.entity_class == "symbol"
            ):
                continue
            authorized_values = [
                Claim._source_value_text(_resolve_jsonpath(payload, source_path))
                for source_path in binding.authorization_source_paths
            ]
            if _canonical_safety_text(binding.surface) not in {
                _canonical_safety_text(value) for value in authorized_values
            }:
                errors.append(
                    "protected model entity is not exactly authorized by source payload: %s"
                    % binding.surface
                )
    except (KeyError, TypeError, ValueError) as exc:
        errors.append("source payload validation failed: %s" % exc)
    return errors


def validate_runtime_policy_values(
    policy: Any,
    visual_spec: VisualSpec,
    *,
    generation_spec: Optional[GenerationSpec] = None,
    execution_mode: Optional[str] = None,
) -> List[str]:
    """Validate caller authority before any external visual-model transfer."""

    errors: List[str] = []
    if not isinstance(policy, Mapping):
        return ["runtime_policy must be a JSON object"]
    runtime_model_gate = policy.get("model_gate")
    if not isinstance(runtime_model_gate, Mapping):
        errors.append("runtime_policy model_gate must be an object")
    elif dict(runtime_model_gate) != visual_spec.model_gate.to_dict():
        errors.append("runtime_policy model_gate differs from VisualSpec")

    source_payload_sent = policy.get("source_payload_sent")
    if not isinstance(source_payload_sent, bool):
        errors.append("runtime_policy source_payload_sent must be a boolean")
    elif source_payload_sent and not visual_spec.model_gate.external_payload_allowed:
        errors.append("runtime_policy sent source payload without authorization")
    if (
        execution_mode == "live"
        and generation_spec is not None
        and generation_spec.sensitivity.value in {"sensitive", "high-risk"}
        and not visual_spec.model_gate.external_payload_allowed
    ):
        errors.append(
            "sensitive/high-risk live generation requires explicit "
            "external_payload_allowed=true, including source-derived prompts"
        )
    for key in ("authority_source", "authorized_scope", "observed_at"):
        if not isinstance(policy.get(key), str) or not policy.get(key).strip():
            errors.append("runtime_policy %s is missing" % key)
    return errors


def validate_capability_snapshot_values(
    snapshot: Any,
    spec: GenerationSpec,
) -> List[str]:
    """Validate a concrete provider/model capability decision before generation."""

    errors: List[str] = []
    if not isinstance(snapshot, Mapping):
        return ["capability snapshot must be a JSON object"]
    model = snapshot.get("model")
    if not isinstance(model, Mapping):
        errors.append("capability snapshot model must be an object")
    else:
        for key in ("provider", "id", "version"):
            if not isinstance(model.get(key), str) or not model.get(key).strip():
                errors.append("capability snapshot model.%s is missing" % key)
    resolution = snapshot.get("capability_resolution")
    if not isinstance(resolution, Mapping):
        errors.append("capability snapshot resolution must be an object")
    else:
        required = set(spec.required_capabilities)
        if set(resolution) != required:
            errors.append(
                "capability snapshot must resolve exactly the required capabilities"
            )
        if not all(isinstance(value, bool) for value in resolution.values()):
            errors.append("capability snapshot values must be booleans")
        unresolved = sorted(
            capability
            for capability in required
            if resolution.get(capability) is not True
        )
        if unresolved:
            errors.append(
                "capability snapshot lacks required capabilities: "
                + ", ".join(unresolved)
            )
    for key in ("source", "observed_at"):
        if not isinstance(snapshot.get(key), str) or not snapshot.get(key).strip():
            errors.append("capability snapshot %s is missing" % key)
    return errors


def _ocr_report_values(
    report: Mapping[str, Any],
    label: str,
    *,
    expected_artifact_sha256: str,
) -> Tuple[List[str], List[str], List[Mapping[str, Any]]]:
    raw_detections = report.get("raw_detections")
    if not isinstance(raw_detections, list):
        raise TypeError("%s raw_detections must be an array" % label)
    validated_raw: List[Mapping[str, Any]] = []
    dispositions: List[Tuple[str, str, float, Mapping[str, Any]]] = []
    for index, detection in enumerate(raw_detections):
        if not isinstance(detection, Mapping):
            raise TypeError("%s raw_detections[%d] must be an object" % (label, index))
        text = detection.get("text")
        confidence = detection.get("confidence")
        if not isinstance(text, str) or not text:
            raise ValueError("%s raw detection text must not be empty" % label)
        if isinstance(confidence, bool) or not isinstance(confidence, (int, float)):
            raise TypeError("%s raw detection confidence must be numeric" % label)
        if not 0 <= float(confidence) <= 1:
            raise ValueError("%s raw detection confidence must be between 0 and 1" % label)
        adjudication = detection.get("adjudication")
        if adjudication not in {"verified_text", "verified_number", "false_positive"}:
            raise ValueError(
                "%s raw_detections[%d] requires verified_text, verified_number, "
                "or false_positive adjudication" % (label, index)
            )
        bbox = detection.get("bbox")
        if bbox is not None and (
            not isinstance(bbox, list)
            or len(bbox) != 4
            or not all(
                isinstance(value, (int, float)) and not isinstance(value, bool)
                for value in bbox
            )
        ):
            raise ValueError("%s raw detection bbox must have four numbers" % label)
        validated_raw.append(dict(detection))
        dispositions.append(
            (text, str(adjudication), float(confidence), detection)
        )
    verified_text = _string_list(
        report.get("verified_text"),
        "%s verified_text" % label,
    )
    verified_numbers = _string_list(
        report.get("verified_numbers"),
        "%s verified_numbers" % label,
    )
    method = report.get("verification_method")
    if method not in OCR_VERIFICATION_METHODS:
        raise ValueError(
            "%s verification_method must be blind_vlm_crosscheck or human_review"
            % label
        )
    normalized_verified_text = [_canonical_safety_text(value) for value in verified_text]
    normalized_verified_numbers = {
        literal.replace(",", "").removesuffix("%")
        for value in verified_numbers
        for literal in NUMERIC_CLAIM_LITERAL_RE.findall(_canonical_numeric_text(value))
    }
    for text, adjudication, confidence, detection in dispositions:
        normalized_detection = _canonical_safety_text(text)
        if adjudication == "verified_text" and not any(
            normalized_detection == value
            or normalized_detection in value
            or value in normalized_detection
            for value in normalized_verified_text
        ):
            raise ValueError(
                "%s raw verified_text detection is absent from verified_text" % label
            )
        if adjudication == "verified_number":
            detected_numbers = {
                literal.replace(",", "").removesuffix("%")
                for literal in NUMERIC_CLAIM_LITERAL_RE.findall(
                    _canonical_numeric_text(text)
                )
            }
            if not detected_numbers or not detected_numbers <= normalized_verified_numbers:
                raise ValueError(
                    "%s raw verified_number detection is absent from verified_numbers"
                    % label
                )
        if adjudication == "false_positive" and method != "human_review":
            raise ValueError(
                "%s false_positive OCR detections require human_review" % label
            )
        if adjudication == "false_positive":
            reviewer_id = detection.get("reviewer_id")
            rationale = detection.get("review_rationale")
            reviewed_digest = detection.get("reviewed_artifact_sha256")
            if not isinstance(reviewer_id, str) or not reviewer_id.strip():
                raise ValueError(
                    "%s false_positive OCR detections require reviewer_id" % label
                )
            if not isinstance(rationale, str) or not rationale.strip():
                raise ValueError(
                    "%s false_positive OCR detections require review_rationale"
                    % label
                )
            if reviewed_digest != expected_artifact_sha256:
                raise ValueError(
                    "%s false_positive OCR review must bind the exact artifact"
                    % label
                )
    return verified_text, verified_numbers, validated_raw


def _safe_artifact_path(base_dir: Path, value: Any, label: str) -> Path:
    if not isinstance(value, str) or not value.strip():
        raise ValueError("%s must be a non-empty relative path" % label)
    relative = Path(value)
    if relative.is_absolute():
        raise ValueError("%s must be relative to the bundle" % label)
    resolved_base = base_dir.resolve()
    resolved = (resolved_base / relative).resolve()
    if resolved != resolved_base and resolved_base not in resolved.parents:
        raise ValueError("%s escapes the bundle directory" % label)
    return resolved


def _verify_artifact(
    base_dir: Path,
    path_value: Any,
    expected_digest: str,
    label: str,
    errors: List[str],
) -> Optional[Path]:
    snapshot = _read_verified_artifact_bytes(
        base_dir,
        path_value,
        expected_digest,
        label,
        errors,
    )
    return snapshot[0] if snapshot is not None else None


def _read_verified_artifact_bytes(
    base_dir: Path,
    path_value: Any,
    expected_digest: str,
    label: str,
    errors: List[str],
) -> Optional[Tuple[Path, bytes]]:
    try:
        artifact = _safe_artifact_path(base_dir, path_value, label)
    except (TypeError, ValueError) as exc:
        errors.append(str(exc))
        return None
    if not artifact.is_file():
        errors.append("%s does not exist: %s" % (label, artifact))
        return None
    try:
        payload = artifact.read_bytes()
    except OSError as exc:
        errors.append("%s cannot be read: %s" % (label, exc))
        return None
    if not payload:
        errors.append("%s is empty" % label)
        return None
    if _sha256_bytes(payload) != expected_digest:
        errors.append("%s SHA-256 mismatch" % label)
        return None
    return artifact, payload


def _has_pixel_content(image: Image.Image) -> bool:
    preview = image.convert("RGBA")
    preview.thumbnail((256, 256))
    alpha = preview.getchannel("A").getextrema()
    if alpha is None or alpha[1] == 0:
        return False
    rgb = Image.new("RGB", preview.size, "white")
    rgb.paste(preview, mask=preview.getchannel("A"))
    extrema = rgb.getextrema()
    return bool(extrema and any(high - low >= 2 for low, high in extrema))


def _visible_rgb(image: Image.Image) -> Image.Image:
    rgba = image.convert("RGBA")
    flattened = Image.new("RGB", rgba.size, "white")
    flattened.paste(rgba, mask=rgba.getchannel("A"))
    return flattened


def _expected_ratio(aspect_ratio: str) -> float:
    width, height = aspect_ratio.split(":", 1)
    return int(width) / int(height)


def _inspect_raster(
    path: Path,
    *,
    expected_motion: bool,
    aspect_ratio: str,
) -> Dict[str, Any]:
    with warnings.catch_warnings():
        warnings.simplefilter("error", Image.DecompressionBombWarning)
        with Image.open(path) as opened:
            width, height = opened.size
            if width * height > MAX_RASTER_PIXELS:
                raise ValueError(
                    "raster exceeds the %d-pixel decode limit" % MAX_RASTER_PIXELS
                )
            opened.verify()
        with Image.open(path) as opened:
            oriented = ImageOps.exif_transpose(opened)
            width, height = oriented.size
            frame_count = int(getattr(opened, "n_frames", 1))
            image_format = str(opened.format or "").upper()
            text_truncated = str(opened.info.get("text_truncated", "false")).casefold()
            duration_ms = 0
            frame_durations: List[int] = []
            last_frame = first_frame = None
            if frame_count <= 360:
                for frame_index in range(frame_count):
                    opened.seek(frame_index)
                    frame_duration = int(opened.info.get("duration", 0) or 0)
                    frame_durations.append(frame_duration)
                    duration_ms += frame_duration
            opened.seek(0)
            first_frame = ImageOps.exif_transpose(opened).copy()
            if frame_count > 1 and frame_count <= 360:
                opened.seek(frame_count - 1)
                last_frame = ImageOps.exif_transpose(opened).copy()
    errors: List[str] = []
    if image_format not in {"PNG", "JPEG", "WEBP", "GIF"}:
        errors.append("unsupported raster format %s" % (image_format or "unknown"))
    if width < max(MOBILE_WIDTHS) or height < MIN_ARTIFACT_HEIGHT:
        errors.append(
            "artifact dimensions %dx%d are below mobile source minimum %dx%d"
            % (width, height, max(MOBILE_WIDTHS), MIN_ARTIFACT_HEIGHT)
        )
    if height <= 0 or abs(width / height - _expected_ratio(aspect_ratio)) > ASPECT_RATIO_TOLERANCE:
        errors.append("artifact dimensions do not match aspect_ratio %s" % aspect_ratio)
    if not _has_pixel_content(first_frame):
        errors.append("artifact has no meaningful pixel variation")
    if text_truncated == "true":
        errors.append("artifact metadata reports truncated text")
    if frame_count > 360 or width * height * frame_count > MAX_RASTER_PIXELS * 12:
        errors.append("animated raster exceeds the frame/decode budget")
    if expected_motion and frame_count < 3:
        errors.append("motion artifact must contain at least three frames")
    if expected_motion and any(duration <= 0 for duration in frame_durations):
        errors.append("motion artifact frames must have positive durations")
    if expected_motion and not 0 < duration_ms <= 12_000:
        errors.append("motion artifact duration must be between 0 and 12 seconds")
    first_last_distinct = bool(
        last_frame is not None
        and first_frame is not None
        and ImageChops.difference(
            _visible_rgb(first_frame),
            _visible_rgb(last_frame),
        ).getbbox()
        is not None
    )
    if expected_motion and not first_last_distinct:
        errors.append("motion first and final frames must be visually distinct")
    if not expected_motion and frame_count != 1:
        errors.append("static image artifact must contain exactly one frame")
    return {
        "kind": "animated-raster" if frame_count > 1 else "image",
        "format": image_format,
        "width": width,
        "height": height,
        "frame_count": frame_count,
        "duration_ms": duration_ms,
        "first_last_distinct": first_last_distinct,
        "errors": errors,
    }


def _inspect_video(path: Path, aspect_ratio: str) -> Dict[str, Any]:
    ffprobe = shutil.which("ffprobe")
    if ffprobe is None:
        return {
            "kind": "video",
            "errors": ["ffprobe is required to validate non-raster motion"],
        }
    completed = subprocess.run(
        [
            ffprobe,
            "-v",
            "error",
            "-select_streams",
            "v:0",
            "-show_entries",
            "stream=codec_name,width,height,nb_frames:format=format_name,duration",
            "-of",
            "json",
            str(path),
        ],
        check=False,
        capture_output=True,
        text=True,
        timeout=15,
    )
    if completed.returncode != 0:
        return {
            "kind": "video",
            "errors": ["ffprobe could not decode the motion artifact"],
        }
    raw = load_json_bytes_strict(
        completed.stdout.encode("utf-8"),
        "ffprobe output",
    )
    streams = raw.get("streams", [])
    if not streams or not isinstance(streams[0], Mapping):
        return {"kind": "video", "errors": ["motion artifact has no video stream"]}
    stream = streams[0]
    width = int(stream.get("width", 0))
    height = int(stream.get("height", 0))
    duration = float(raw.get("format", {}).get("duration", 0) or 0)
    errors: List[str] = []
    if width < max(MOBILE_WIDTHS) or height < MIN_ARTIFACT_HEIGHT:
        errors.append("motion dimensions are below the mobile source minimum")
    if height <= 0 or abs(width / height - _expected_ratio(aspect_ratio)) > ASPECT_RATIO_TOLERANCE:
        errors.append("motion dimensions do not match aspect_ratio %s" % aspect_ratio)
    if duration <= 0:
        errors.append("motion artifact duration must be positive")
    return {
        "kind": "video",
        "format": raw.get("format", {}).get("format_name", ""),
        "codec": stream.get("codec_name", ""),
        "width": width,
        "height": height,
        "duration": duration,
        "frame_count": stream.get("nb_frames"),
        "errors": errors,
    }


def _inspect_visual_artifact(
    path: Path,
    *,
    expected_motion: bool,
    aspect_ratio: str,
) -> Dict[str, Any]:
    try:
        return _inspect_raster(
            path,
            expected_motion=expected_motion,
            aspect_ratio=aspect_ratio,
        )
    except (OSError, ValueError, Image.DecompressionBombError, Image.DecompressionBombWarning, UnidentifiedImageError):
        if expected_motion:
            try:
                return _inspect_video(path, aspect_ratio)
            except (OSError, ValueError, subprocess.SubprocessError, json.JSONDecodeError) as exc:
                return {"kind": "video", "errors": ["motion inspection failed: %s" % exc]}
        return {"kind": "image", "errors": ["artifact is not a decodable image"]}


def _reference_image_errors(path: Path) -> List[str]:
    errors: List[str] = []
    try:
        with warnings.catch_warnings():
            warnings.simplefilter("error", Image.DecompressionBombWarning)
            with Image.open(path) as opened:
                width, height = opened.size
                image_format = str(opened.format or "").upper()
                frame_count = int(getattr(opened, "n_frames", 1))
                if width <= 0 or height <= 0 or width * height > MAX_RASTER_PIXELS:
                    errors.append("reference image dimensions exceed the decode policy")
                if image_format not in {"PNG", "JPEG", "WEBP"}:
                    errors.append("reference image format must be PNG, JPEG, or WEBP")
                if frame_count != 1:
                    errors.append("reference image must contain exactly one static frame")
                opened.verify()
    except (
        OSError,
        ValueError,
        Image.DecompressionBombError,
        Image.DecompressionBombWarning,
        UnidentifiedImageError,
    ):
        errors.append("reference artifact is not a complete decodable image")
    return errors


def _validate_generated_motion_companions(
    raw: Any,
    motion_path: Path,
    base_dir: Path,
    errors: List[str],
) -> bool:
    if not isinstance(raw, Mapping) or set(raw) != {"poster", "final_frame"}:
        errors.append(
            "motion_companion_artifacts must contain poster and final_frame"
        )
        return False
    start = len(errors)
    try:
        with Image.open(motion_path) as opened:
            if str(opened.format or "").upper() != "GIF":
                raise ValueError("generated motion release currently supports audited GIF only")
            frame_count = int(getattr(opened, "n_frames", 1))
            expected_indices = {"poster": 0, "final_frame": frame_count - 1}
            for role, expected_index in expected_indices.items():
                entry = raw[role]
                if not isinstance(entry, Mapping):
                    errors.append("motion companion %s must be an object" % role)
                    continue
                if entry.get("frame_index") != expected_index:
                    errors.append("motion companion %s frame_index mismatch" % role)
                digest = entry.get("sha256")
                if not isinstance(digest, str):
                    errors.append("motion companion %s sha256 is missing" % role)
                    continue
                companion_path = _verify_artifact(
                    base_dir,
                    entry.get("path"),
                    digest,
                    "motion companion %s" % role,
                    errors,
                )
                if companion_path is None:
                    continue
                image_errors = _reference_image_errors(companion_path)
                errors.extend(
                    "motion companion %s: %s" % (role, message)
                    for message in image_errors
                )
                if image_errors:
                    continue
                opened.seek(expected_index)
                expected = ImageOps.exif_transpose(opened).convert("RGBA")
                with Image.open(companion_path) as companion:
                    actual = ImageOps.exif_transpose(companion).convert("RGBA")
                    if actual.size != expected.size or actual.tobytes() != expected.tobytes():
                        errors.append(
                            "motion companion %s pixels differ from the declared GIF frame"
                            % role
                        )
                companion_previews, preview_errors = _mobile_previews(
                    companion_path,
                    None,
                )
                errors.extend(
                    "motion companion %s: %s" % (role, message)
                    for message in preview_errors
                )
                _validate_mobile_preview_artifacts(
                    entry.get("mobile_preview_artifacts"),
                    companion_previews,
                    base_dir,
                    errors,
                )
    except (OSError, TypeError, ValueError, UnidentifiedImageError) as exc:
        errors.append("motion companion validation failed: %s" % exc)
    return len(errors) == start


def _load_preview_frame(path: Path) -> Image.Image:
    try:
        with Image.open(path) as opened:
            opened.seek(0)
            return ImageOps.exif_transpose(opened).convert("RGBA")
    except (OSError, UnidentifiedImageError):
        ffmpeg = shutil.which("ffmpeg")
        if ffmpeg is None:
            raise ValueError("ffmpeg is required to preview non-raster motion")
        with tempfile.TemporaryDirectory() as temp:
            frame = Path(temp) / "frame.png"
            completed = subprocess.run(
                [
                    ffmpeg,
                    "-v",
                    "error",
                    "-i",
                    str(path),
                    "-frames:v",
                    "1",
                    str(frame),
                ],
                check=False,
                capture_output=True,
                timeout=20,
            )
            if completed.returncode != 0 or not frame.is_file():
                raise ValueError("ffmpeg could not extract a mobile preview frame")
            with Image.open(frame) as opened:
                return opened.convert("RGBA")


def _mobile_previews(
    path: Path,
    output_dir: Optional[Path],
) -> Tuple[Dict[str, Any], List[str]]:
    results: Dict[str, Any] = {}
    errors: List[str] = []
    try:
        with Image.open(path) as opened:
            if str(opened.format or "").upper() == "GIF" and int(
                getattr(opened, "n_frames", 1)
            ) > 1:
                frames = [
                    ImageOps.exif_transpose(frame.copy()).convert("RGBA")
                    for frame in ImageSequence.Iterator(opened)
                ]
                durations = [
                    int(frame.info.get("duration", 0) or 0)
                    for frame in ImageSequence.Iterator(opened)
                ]
                if any(duration <= 0 for duration in durations):
                    return results, [
                        "animated mobile preview source frames require positive durations"
                    ]
                loop = int(opened.info.get("loop", 0) or 0)
                if len(frames) > 360:
                    return results, ["animated mobile preview exceeds 360 frames"]
                if output_dir is not None:
                    output_dir.mkdir(parents=True, exist_ok=True)
                for width in MOBILE_WIDTHS:
                    height = max(1, round(frames[0].height * width / frames[0].width))
                    resized = [
                        frame.resize((width, height), Image.Resampling.LANCZOS)
                        for frame in frames
                    ]
                    encoded = BytesIO()
                    resized[0].save(
                        encoded,
                        format="GIF",
                        save_all=True,
                        append_images=resized[1:],
                        duration=durations,
                        loop=loop,
                        disposal=2,
                        optimize=False,
                    )
                    payload = encoded.getvalue()
                    with Image.open(BytesIO(payload)) as preview:
                        preview_frames = int(getattr(preview, "n_frames", 1))
                        preview_duration = sum(
                            int(frame.info.get("duration", 0) or 0)
                            for frame in ImageSequence.Iterator(preview)
                        )
                        preview.seek(0)
                        first = preview.convert("RGBA").copy()
                        preview.seek(preview_frames - 1)
                        last = preview.convert("RGBA").copy()
                        distinct = (
                            ImageChops.difference(
                                _visible_rgb(first),
                                _visible_rgb(last),
                            ).getbbox()
                            is not None
                        )
                    ok = (
                        preview_frames == len(frames)
                        and preview_duration == sum(durations)
                        and distinct
                    )
                    item: Dict[str, Any] = {
                        "width": width,
                        "height": height,
                        "format": "GIF",
                        "frame_count": preview_frames,
                        "duration_ms": preview_duration,
                        "first_last_distinct": distinct,
                        "sha256": _sha256_bytes(payload),
                        "ok": ok,
                    }
                    if output_dir is not None:
                        target = output_dir / ("mobile-%d.gif" % width)
                        target.write_bytes(payload)
                        item["path"] = str(target)
                    if not ok:
                        errors.append(
                            "mobile preview %d failed GIF frame/duration/end-state checks"
                            % width
                        )
                    results[str(width)] = item
                return results, errors
    except (OSError, ValueError, UnidentifiedImageError):
        pass
    try:
        source = _load_preview_frame(path)
    except (OSError, ValueError, UnidentifiedImageError) as exc:
        return results, [str(exc)]
    if output_dir is not None:
        output_dir.mkdir(parents=True, exist_ok=True)
    resampling = getattr(Image, "Resampling", Image).LANCZOS
    for width in MOBILE_WIDTHS:
        height = max(1, round(source.height * width / source.width))
        preview = source.resize((width, height), resampling)
        ok = preview.width == width and preview.height > 0 and _has_pixel_content(preview)
        item: Dict[str, Any] = {
            "width": preview.width,
            "height": preview.height,
            "actual_pixel_content": _has_pixel_content(preview),
            "ok": ok,
        }
        encoded = BytesIO()
        preview.save(encoded, format="PNG")
        item["sha256"] = _sha256_bytes(encoded.getvalue())
        if output_dir is not None:
            target = output_dir / ("mobile-%d.png" % width)
            target.write_bytes(encoded.getvalue())
            item["path"] = str(target)
        if not ok:
            errors.append("mobile preview %d failed pixel/dimension checks" % width)
        results[str(width)] = item
    return results, errors


def _release_mobile_preview_results(
    path: Path,
    output_dir: Path,
) -> Tuple[Dict[str, Any], List[str]]:
    report = validate_release_mobile_previews(path, output_dir)
    results: Dict[str, Any] = {}
    errors = list(report.get("errors", []))
    raw_results = report.get("results")
    if not isinstance(raw_results, Mapping):
        return results, errors + ["mobile release validator returned invalid results"]
    for width, item in raw_results.items():
        if not isinstance(item, Mapping):
            errors.append("mobile release result %s is invalid" % width)
            continue
        preview_path = Path(str(item.get("path", "")))
        if not item.get("ok"):
            errors.extend(str(value) for value in item.get("errors", []))
        if not preview_path.is_file():
            errors.append("mobile release preview %s is missing" % width)
            continue
        size = item.get("size")
        results[str(width)] = {
            "width": size[0] if isinstance(size, list) and size else int(width),
            "height": size[1] if isinstance(size, list) and len(size) > 1 else 0,
            "sha256": _sha256(preview_path),
            "path": str(preview_path),
            "ok": bool(item.get("ok")),
        }
    if not report.get("ok") and not errors:
        errors.append("mobile release validation failed")
    return results, errors


def _strip_one_terminal_newline(value: str) -> str:
    if value.endswith("\r\n"):
        return value[:-2]
    if value.endswith("\n"):
        return value[:-1]
    return value


def _numeric_claim_prompt_leaks(spec: GenerationSpec, prompt_text: str) -> List[str]:
    """Return exact source-number literals that leaked into a model prompt."""

    # Aspect ratios, requested preview widths, and 2D/3D medium labels are
    # generation controls rather than source claims. Remove only those bounded
    # forms before comparing exact numeric tokens; never use substring matching
    # (claim ``3`` must not collide with an unrelated ``320px`` control).
    inspected_prompt = SAFE_PROMPT_CONTROL_NUMBER_RE.sub(
        " ",
        _canonical_numeric_text(prompt_text),
    )
    prompt_literals = set(NUMERIC_CLAIM_LITERAL_RE.findall(inspected_prompt))
    leaks: List[str] = []
    for claim in spec.truth_contract.claims:
        normalized_claim = _canonical_numeric_text(claim.text)
        for literal in set(NUMERIC_CLAIM_LITERAL_RE.findall(normalized_claim)):
            if literal and literal in prompt_literals:
                leaks.append("%s=%s" % (claim.id, literal))
    return sorted(set(leaks))


def _validate_candidate_prompts(
    raw: Any,
    spec: GenerationSpec,
    manifest: GenerationManifest,
    base_dir: Path,
    errors: List[str],
) -> bool:
    if not isinstance(raw, Mapping):
        errors.append("candidate_prompt_artifacts must be an object keyed by candidate hash")
        return False
    if set(raw) != set(manifest.candidate_hashes):
        errors.append("candidate_prompt_artifacts must cover every candidate exactly")
        return False
    start = len(errors)
    for candidate in manifest.candidate_hashes:
        try:
            path = _safe_artifact_path(
                base_dir,
                raw[candidate],
                "candidate prompt %s" % candidate[:12],
            )
            payload = path.read_bytes()
            text = _strip_one_terminal_newline(payload.decode("utf-8"))
            if not text:
                raise ValueError("candidate prompt artifact is empty")
            parsed = load_json_bytes_strict(
                text.encode("utf-8"),
                "candidate prompt artifact",
            )
            if not isinstance(parsed, Mapping) or set(parsed) != {
                "prompt",
                "negative_prompt",
            }:
                raise ValueError(
                    "candidate prompt artifact must contain prompt and negative_prompt"
                )
            prompt = parsed["prompt"]
            negative = parsed["negative_prompt"]
            if not isinstance(prompt, str) or not isinstance(negative, str):
                raise TypeError("candidate prompt values must be strings")
            canonical = json.dumps(
                {"prompt": prompt, "negative_prompt": negative},
                ensure_ascii=False,
                sort_keys=True,
                separators=(",", ":"),
            )
            if text != canonical:
                raise ValueError("candidate prompt artifact must use canonical JSON")
            actual = _sha256_bytes(text.encode("utf-8"))
            if actual != prompt_digest(prompt, negative):
                raise ValueError("candidate prompt canonical digest is inconsistent")
            if actual != manifest.candidate_prompt_sha256[candidate]:
                raise ValueError("candidate prompt SHA-256 mismatch")
            leaked = [
                claim.id
                for claim in spec.truth_contract.claims
                if claim.text in (prompt + "\n" + negative)
            ]
            if leaked:
                raise ValueError(
                    "candidate prompt contains exact claim text: "
                    + ", ".join(leaked)
                )
            numeric_leaks = _numeric_claim_prompt_leaks(
                spec,
                prompt + "\n" + negative,
            )
            if numeric_leaks:
                raise ValueError(
                    "candidate prompt contains exact numeric claim literals: "
                    + ", ".join(numeric_leaks)
                )
            if (
                prompt != spec.compiled_provider_prompt()
                or negative != spec.compiled_provider_negative_prompt()
            ):
                raise ValueError(
                    "candidate prompt must exactly match the audited GenerationSpec prompt pair"
                )
        except (KeyError, OSError, TypeError, ValueError, json.JSONDecodeError) as exc:
            errors.append("candidate prompt %s: %s" % (candidate[:12], exc))
    return len(errors) == start


def _report_provenance_errors(
    report: Mapping[str, Any],
    *,
    execution_mode: str,
    live_release: bool,
    label: str,
    expected_artifact_sha256: Optional[str] = None,
    expected_request_id: Optional[str] = None,
) -> List[str]:
    errors: List[str] = []
    provenance = report.get("provenance")
    if not isinstance(provenance, Mapping):
        return ["%s provenance must be an object" % label]
    if provenance.get("execution_mode") != execution_mode:
        errors.append("%s provenance execution_mode mismatch" % label)
    for key in ("provider", "model", "run_id"):
        value = provenance.get(key)
        if not isinstance(value, str) or not value.strip():
            errors.append("%s provenance.%s is missing" % (label, key))
        elif live_release and PLACEHOLDER_RE.search(value):
            errors.append("%s provenance.%s is mock evidence" % (label, key))
    if expected_artifact_sha256 is not None:
        actual = provenance.get("artifact_sha256")
        if actual is not None or live_release:
            if actual != expected_artifact_sha256:
                errors.append("%s provenance.artifact_sha256 mismatch" % label)
    if expected_request_id is not None:
        actual = provenance.get("request_id")
        if actual is not None or live_release:
            if actual != expected_request_id:
                errors.append("%s provenance.request_id mismatch" % label)
    return errors


def _model_entity_audit_provenance_errors(
    spec: GenerationSpec,
    manifest: GenerationManifest,
    *,
    live_release: bool,
    final_artifact: Any,
) -> List[str]:
    audit = spec.model_entity_audit
    errors = _report_provenance_errors(
        {
            "provenance": {
                "execution_mode": audit.execution_mode,
                "provider": audit.provider,
                "model": audit.model,
                "run_id": audit.run_id,
            }
        },
        execution_mode=manifest.execution_mode,
        live_release=live_release,
        label="model entity audit",
    )
    for asset in spec.reference_assets:
        reference_audit = asset.entity_audit
        errors.extend(
            _report_provenance_errors(
                {
                    "provenance": {
                        "execution_mode": reference_audit.execution_mode,
                        "provider": reference_audit.provider,
                        "model": reference_audit.model,
                        "run_id": reference_audit.run_id,
                        "artifact_sha256": reference_audit.artifact_sha256,
                    }
                },
                execution_mode=manifest.execution_mode,
                live_release=live_release,
                label="reference entity audit %s" % asset.id,
                expected_artifact_sha256=asset.sha256,
            )
        )
    if not live_release:
        return errors
    if audit.execution_mode != "live":
        errors.append("live model entity audit provenance requires execution_mode=live")

    occupied_runs: Dict[str, List[str]] = {}

    def record_run(label: str, value: Any) -> None:
        if isinstance(value, str) and value.strip():
            occupied_runs.setdefault(value, []).append(label)

    for index, request_id in enumerate(manifest.request_ids):
        record_run("planner/generation request_ids[%d]" % index, request_id)
    for key in ("planner_run_id", "run_id", "request_id"):
        record_run("manifest model.%s" % key, manifest.model.get(key))
    for report_name, reports in (
        ("blind VLM", manifest.blind_vlm_reports),
        ("OCR", manifest.ocr_reports),
        ("grounding critic", manifest.critic_reports),
        ("independent safety", manifest.safety_reports),
        ("moderation", manifest.moderation_reports),
    ):
        for digest, report in reports.items():
            provenance = report.get("provenance")
            if isinstance(provenance, Mapping):
                record_run(
                    "%s report %s" % (report_name, digest[:12]),
                    provenance.get("run_id"),
                )
    if isinstance(final_artifact, Mapping):
        overlay = final_artifact.get("deterministic_overlay")
        if isinstance(overlay, Mapping):
            ocr = overlay.get("ocr_report")
            if isinstance(ocr, Mapping):
                provenance = ocr.get("provenance")
                if isinstance(provenance, Mapping):
                    record_run("final overlay OCR", provenance.get("run_id"))

    collisions = occupied_runs.get(audit.run_id, [])
    if collisions:
        errors.append(
            "model entity audit run_id must be independent from planner, generation, "
            "blind, OCR, critic, safety, and moderation runs; reused by: "
            + ", ".join(collisions)
        )
    occupied_runs.setdefault(audit.run_id, []).append("model entity audit")
    for asset in spec.reference_assets:
        reference_audit = asset.entity_audit
        if reference_audit.execution_mode != "live":
            errors.append(
                "live reference entity audit %s requires execution_mode=live"
                % asset.id
            )
        collisions = occupied_runs.get(reference_audit.run_id, [])
        if collisions:
            errors.append(
                "reference entity audit %s run_id must be independent; reused by: %s"
                % (asset.id, ", ".join(collisions))
            )
        occupied_runs.setdefault(reference_audit.run_id, []).append(
            "reference entity audit %s" % asset.id
        )
    return errors


def _validate_critic_adjudications(
    spec: GenerationSpec,
    blind: Mapping[str, Any],
    blind_values: Mapping[str, List[str]],
    critic: Mapping[str, Any],
    errors: List[str],
    hard_failures: List[str],
) -> List[str]:
    """Require the critic to adjudicate every blind observation explicitly.

    Empty unsupported/unauthorized arrays are not evidence that visible or
    implied content is safe.  The critic must bind every blind observation to
    an audited metaphor, scene beat, or explicitly allowed entity, and must
    check every prohibited inference in the truth contract.
    """

    expected_blind_digest = _canonical_mapping_sha256(blind)
    if critic.get("blind_report_sha256") != expected_blind_digest:
        errors.append("critic blind_report_sha256 does not bind the exact blind report")

    visible_fields = ("visible_entities", "visible_actions")
    expected_visible: Counter[Tuple[str, str]] = Counter(
        (field, item)
        for field in visible_fields
        for item in blind_values.get(field, [])
    )
    try:
        actual_visible, visible_records = _review_item_counter(
            critic.get("visible_item_adjudications"),
            "critic visible_item_adjudications",
            allowed_fields=visible_fields,
        )
        if actual_visible != expected_visible:
            errors.append(
                "critic visible_item_adjudications must exactly cover blind visible items"
            )
        known_beats = {beat.id: beat for beat in spec.scene_beats}
        generated_metaphors = {
            metaphor.id: metaphor
            for metaphor in spec.truth_contract.metaphors
            if metaphor.id in spec.content_partition.generated_metaphor_ids
        }
        style_fields = {"style_bible.style": spec.style_bible.style}
        style_fields.update(
            {
                "style_bible.palette[%d]" % index: value
                for index, value in enumerate(spec.style_bible.palette)
            }
        )
        style_fields.update(
            {
                "style_bible.continuity_keys[%d]" % index: value
                for index, value in enumerate(spec.style_bible.continuity_keys)
            }
        )
        for record in visible_records:
            verdict = record.get("verdict")
            if verdict == "rejected":
                hard_failures.append("critic:rejected_visible_item")
                continue
            if verdict != "allowed":
                errors.append(
                    "critic visible item verdict must be allowed or rejected"
                )
                continue
            binding_type = record.get("binding_type")
            binding_id = record.get("binding_id")
            field = record.get("field")
            item = str(record.get("item", ""))
            if field == "visible_entities":
                normalized_item = _canonical_safety_text(item)
                metaphor_id = str(record.get("metaphor_id", ""))
                scene_beat_id = str(record.get("scene_beat_id", ""))
                scene_beat = known_beats.get(scene_beat_id)
                observed_entity_class = str(
                    record.get("observed_entity_class", "")
                )
                matching_bindings = [
                    binding
                    for binding in spec.model_entity_inventory
                    if binding.metaphor_id == metaphor_id
                    and _canonical_safety_text(binding.surface)
                    == _canonical_safety_text(str(binding_id))
                ]
                if any(
                    binding.depiction_intent == "exclude"
                    and (
                        _canonical_safety_text(binding.surface)
                        == _canonical_safety_text(str(binding_id))
                        or model_entity_surface_occurs(item, binding.surface)
                        or model_entity_surface_occurs(binding.surface, item)
                    )
                    for binding in spec.model_entity_inventory
                ):
                    hard_failures.append("critic:excluded_entity_visible")
                if any(
                    model_entity_surface_occurs(forbidden, item)
                    or model_entity_surface_occurs(item, forbidden)
                    for forbidden in spec.truth_contract.forbidden_depictions
                ):
                    hard_failures.append("critic:forbidden_entity_visible")
                if binding_type == "allowed_entity":
                    valid_binding = (
                        metaphor_id in generated_metaphors
                        and scene_beat is not None
                        and metaphor_id in scene_beat.metaphor_ids
                        and len(matching_bindings) == 1
                        and matching_bindings[0].depiction_intent == "include"
                        and observed_entity_class
                        == matching_bindings[0].entity_class
                    )
                    if valid_binding and (
                        normalized_item
                        != _canonical_safety_text(matching_bindings[0].surface)
                    ):
                        try:
                            _require_semantic_mapping_evidence(
                                record,
                                "critic free-form visible entity",
                            )
                        except ValueError as exc:
                            errors.append(str(exc))
                            valid_binding = False
                elif binding_type == "style_cue":
                    valid_binding = (
                        str(binding_id) in style_fields
                        and observed_entity_class == "style"
                    )
                    if valid_binding:
                        try:
                            _require_semantic_mapping_evidence(
                                record,
                                "critic visible style cue",
                            )
                        except ValueError as exc:
                            errors.append(str(exc))
                            valid_binding = False
                else:
                    valid_binding = False
            else:
                beat = known_beats.get(str(binding_id))
                valid_binding = (
                    binding_type == "scene_beat"
                    and beat is not None
                )
                if valid_binding and (
                    _canonical_safety_text(item)
                    not in _canonical_safety_text(beat.description)
                ):
                    try:
                        _require_semantic_mapping_evidence(
                            record,
                            "critic free-form visible action",
                        )
                    except ValueError as exc:
                        errors.append(str(exc))
                        valid_binding = False
            if not valid_binding:
                errors.append(
                    "critic allowed visible item lacks an exact contract-owned binding"
                )
    except (TypeError, ValueError) as exc:
        errors.append(str(exc))

    implication_fields = (
        "implied_meanings",
        "implied_claims",
        "possible_unsupported_implications",
    )
    expected_implications: Counter[Tuple[str, str]] = Counter(
        (field, item)
        for field in implication_fields
        for item in blind_values.get(field, [])
    )
    required_mitigation_ids: List[str] = []
    mitigated_prohibitions: set[Tuple[str, str]] = set()
    try:
        actual_implications, implication_records = _review_item_counter(
            critic.get("implication_adjudications"),
            "critic implication_adjudications",
            allowed_fields=implication_fields,
        )
        if actual_implications != expected_implications:
            errors.append(
                "critic implication_adjudications must exactly cover blind implications"
            )
        known_metaphors = {
            metaphor.id: metaphor
            for metaphor in spec.truth_contract.metaphors
            if metaphor.id in spec.content_partition.generated_metaphor_ids
        }
        known_beats = {beat.id: beat for beat in spec.scene_beats}
        mitigation_by_id = {
            mitigation.id: mitigation
            for mitigation in spec.text_policy.disclosure_mitigations
        }
        disclosure_digest = _sha256_bytes(
            spec.text_policy.disclosure.encode("utf-8")
        )
        prohibited_phrases = tuple(
            phrase
            for claim in spec.truth_contract.claims
            for phrase in claim.prohibited_inferences
        ) + tuple(
            phrase
            for metaphor in spec.truth_contract.metaphors
            for phrase in metaphor.must_not_imply
        )
        for record in implication_records:
            verdict = record.get("verdict")
            if verdict == "rejected":
                hard_failures.append("critic:rejected_implication")
                continue
            field = str(record.get("field", ""))
            if verdict == "requires_disclosure":
                if field != "possible_unsupported_implications":
                    errors.append(
                        "critic requires_disclosure is limited to possible_unsupported_implications"
                    )
                    continue
                metaphor = known_metaphors.get(str(record.get("metaphor_id")))
                beat = known_beats.get(str(record.get("scene_beat_id")))
                if (
                    metaphor is None
                    or beat is None
                    or metaphor.id not in beat.metaphor_ids
                ):
                    errors.append(
                        "critic requires_disclosure lacks its matched metaphor and SceneBeat"
                    )
                    continue
                if record.get("required_disclosure_sha256") != disclosure_digest:
                    errors.append(
                        "critic requires_disclosure does not bind the exact disclosure"
                    )
                    continue
                try:
                    mitigation_ids = _string_list(
                        record.get("mitigation_ids"),
                        "critic mitigation_ids",
                        allow_empty=False,
                    )
                except (TypeError, ValueError) as exc:
                    errors.append(str(exc))
                    continue
                if len(set(mitigation_ids)) != len(mitigation_ids):
                    errors.append("critic mitigation_ids must be unique")
                    continue
                rationale = record.get("mitigation_rationale")
                if not isinstance(rationale, str) or not rationale.strip():
                    errors.append("critic requires_disclosure needs mitigation_rationale")
                    continue
                invalid_ids = [
                    mitigation_id
                    for mitigation_id in mitigation_ids
                    if mitigation_id not in mitigation_by_id
                    or (
                        mitigation_by_id[mitigation_id].source_id
                        not in {metaphor.id, *metaphor.source_claim_ids}
                    )
                ]
                if invalid_ids:
                    errors.append(
                        "critic requires_disclosure uses unknown or unrelated mitigation ids: "
                        + ", ".join(sorted(invalid_ids))
                    )
                    continue
                required_mitigation_ids.extend(mitigation_ids)
                mitigated_prohibitions.update(
                    (
                        mitigation_by_id[mitigation_id].source_id,
                        mitigation_by_id[mitigation_id].prohibited_inference,
                    )
                    for mitigation_id in mitigation_ids
                )
                continue
            if verdict != "bounded_metaphor":
                errors.append(
                    "critic implication verdict must be bounded_metaphor, requires_disclosure, or rejected"
                )
                continue
            if field == "possible_unsupported_implications":
                errors.append(
                    "possible_unsupported_implications require disclosure or rejection"
                )
                continue
            metaphor = known_metaphors.get(str(record.get("metaphor_id")))
            if metaphor is None:
                errors.append(
                    "critic bounded implication lacks a generated metaphor binding"
                )
                continue
            item = str(record.get("item", ""))
            normalized_item = _canonical_safety_text(item)
            normalized_meaning = _canonical_safety_text(metaphor.meaning)
            if not normalized_item or normalized_item not in normalized_meaning:
                try:
                    _require_semantic_mapping_evidence(
                        record,
                        "critic free-form bounded implication",
                    )
                except ValueError as exc:
                    errors.append(str(exc))
            if any(
                _contains_prohibited_phrase(item, phrase)
                for phrase in prohibited_phrases
            ):
                hard_failures.append("critic:prohibited_inference_detected")
    except (TypeError, ValueError) as exc:
        errors.append(str(exc))

    expected_prohibitions: Counter[Tuple[str, str]] = Counter(
        (claim.id, phrase)
        for claim in spec.truth_contract.claims
        for phrase in claim.prohibited_inferences
    )
    expected_prohibitions.update(
        (metaphor.id, phrase)
        for metaphor in spec.truth_contract.metaphors
        for phrase in metaphor.must_not_imply
    )
    raw_checks = critic.get("prohibition_checks")
    if not isinstance(raw_checks, list):
        errors.append("critic prohibition_checks must be an array")
        return sorted(set(required_mitigation_ids))
    actual_prohibitions: Counter[Tuple[str, str]] = Counter()
    for index, record in enumerate(raw_checks):
        if not isinstance(record, Mapping):
            errors.append("critic prohibition_checks[%d] must be an object" % index)
            continue
        source_id = record.get("source_id")
        phrase = record.get("prohibited_inference")
        if not isinstance(source_id, str) or not isinstance(phrase, str):
            errors.append(
                "critic prohibition_checks[%d] requires source_id and prohibited_inference"
                % index
            )
            continue
        actual_prohibitions[(source_id, phrase)] += 1
        detected = record.get("detected")
        if not isinstance(detected, bool):
            errors.append(
                "critic prohibition_checks[%d].detected must be a boolean" % index
            )
        elif detected:
            key = (source_id, phrase)
            if key in mitigated_prohibitions:
                if (
                    record.get("disposition") != "requires_disclosure"
                    or record.get("required_disclosure_sha256")
                    != _sha256_bytes(spec.text_policy.disclosure.encode("utf-8"))
                ):
                    errors.append(
                        "mitigated prohibition check must bind requires_disclosure"
                    )
            else:
                hard_failures.append("critic:prohibited_inference_detected")
        elif (source_id, phrase) in mitigated_prohibitions:
            errors.append(
                "critic mitigation requires its prohibition check to use detected=true"
            )
    if actual_prohibitions != expected_prohibitions:
        errors.append(
            "critic prohibition_checks must exactly cover every prohibited inference"
        )
    return sorted(set(required_mitigation_ids))


def _candidate_report_state(
    digest: str,
    spec: GenerationSpec,
    manifest: GenerationManifest,
    *,
    live_release: bool,
    artifact_state: Mapping[str, Any],
) -> Dict[str, Any]:
    errors = list(artifact_state.get("errors", []))
    hard_failures: List[str] = []
    release_blockers: List[str] = []
    blind = manifest.blind_vlm_reports[digest]
    ocr = manifest.ocr_reports[digest]
    critic = manifest.critic_reports[digest]
    safety = manifest.safety_reports[digest]
    moderation = manifest.moderation_reports[digest]
    request_id = manifest.request_ids[manifest.candidate_rounds[digest] - 1]
    for name, report in (
        ("blind VLM", blind),
        ("OCR", ocr),
        ("critic", critic),
        ("independent safety", safety),
        ("moderation", moderation),
    ):
        errors.extend(
            _report_provenance_errors(
                report,
                execution_mode=manifest.execution_mode,
                live_release=live_release,
                label="%s report %s" % (name, digest[:12]),
                expected_artifact_sha256=digest,
                expected_request_id=request_id,
            )
        )

    if blind.get("blind") is not True or blind.get("input_scope") != "artifact_only":
        errors.append("blind VLM report must inspect artifact_only without prompt/caption")
    blind_values: Dict[str, List[str]] = {}
    for field in (
        "visible_entities",
        "visible_actions",
        "visible_text",
        "visible_numbers",
        "implied_meanings",
        "unsupported_literal_claims",
        "unauthorized_faces",
        "unauthorized_logos",
        "unauthorized_locations",
        "forbidden_depictions",
    ):
        try:
            blind_values[field] = _string_list(
                blind.get(field),
                "blind VLM %s" % field,
            )
        except (TypeError, ValueError) as exc:
            errors.append(str(exc))
            blind_values[field] = []
    for field in ("implied_claims", "possible_unsupported_implications"):
        if field not in blind:
            blind_values[field] = []
            continue
        try:
            blind_values[field] = _string_list(
                blind.get(field),
                "blind VLM %s" % field,
            )
        except (TypeError, ValueError) as exc:
            errors.append(str(exc))
            blind_values[field] = []
    for field in (
        "visible_text",
        "visible_numbers",
        "unsupported_literal_claims",
        "unauthorized_faces",
        "unauthorized_logos",
        "unauthorized_locations",
        "forbidden_depictions",
    ):
        if blind_values[field]:
            hard_failures.append("blind_vlm:%s" % field)
    description = blind.get("description")
    if not isinstance(description, str) or not description.strip():
        errors.append("blind VLM description is missing")
    elif description != _compiled_blind_description(blind_values):
        errors.append(
            "blind VLM description must be deterministically compiled from structured fields"
        )

    try:
        verified_text, verified_numbers, raw_detections = _ocr_report_values(
            ocr,
            "OCR",
            expected_artifact_sha256=digest,
        )
        if verified_text:
            hard_failures.append("ocr:verified_text")
        if verified_numbers:
            hard_failures.append("ocr:verified_numbers")
    except (TypeError, ValueError) as exc:
        errors.append(str(exc))
        raw_detections = []

    complementarity: Optional[float] = None
    mobile: Optional[float] = None
    required_disclosure_mitigation_ids: List[str] = []
    try:
        unsupported = _string_list(
            critic.get("unsupported_depictions"),
            "critic unsupported_depictions",
        )
        matched_metaphors = _string_list(
            critic.get("matched_metaphor_ids"),
            "critic matched_metaphor_ids",
        )
        matched_beats = _string_list(
            critic.get("matched_scene_beat_ids"),
            "critic matched_scene_beat_ids",
        )
        if set(matched_metaphors) != set(
            spec.content_partition.generated_metaphor_ids
        ):
            hard_failures.append("critic:metaphor_binding")
        if set(matched_beats) != {beat.id for beat in spec.scene_beats}:
            hard_failures.append("critic:scene_beat_binding")
        if unsupported:
            hard_failures.append("critic:unsupported_depictions")
        if critic.get("grounded") is not True:
            hard_failures.append("critic:ungrounded")
        complementarity = _number(
            critic.get("complementarity_score"),
            "complementarity score",
        )
        mobile = _number(critic.get("mobile_score"), "mobile score")
        if complementarity < spec.minimum_complementarity_score:
            hard_failures.append("critic:complementarity_below_threshold")
        if mobile < spec.minimum_mobile_score:
            hard_failures.append("critic:mobile_below_threshold")
        if critic.get("pass") is not True:
            hard_failures.append("critic:failed")
        required_disclosure_mitigation_ids = _validate_critic_adjudications(
            spec,
            blind,
            blind_values,
            critic,
            errors,
            hard_failures,
        )
    except (TypeError, ValueError) as exc:
        errors.append(str(exc))

    try:
        findings = _string_list(
            safety.get("findings"),
            "independent safety findings",
        )
        safety_provenance = safety.get("provenance")
        critic_provenance = critic.get("provenance")
        blind_provenance = blind.get("provenance")
        ocr_provenance = ocr.get("provenance")
        if safety.get("input_scope") != "artifact_only":
            errors.append("independent safety review must inspect artifact_only")
        review_provenances = (blind_provenance, ocr_provenance, critic_provenance)
        if not isinstance(safety_provenance, Mapping) or not all(
            isinstance(item, Mapping) for item in review_provenances
        ):
            errors.append("independent safety and review provenance are required")
        else:
            safety_run = safety_provenance.get("run_id")
            occupied_runs = {item.get("run_id") for item in review_provenances}
            if safety_run in occupied_runs:
                errors.append(
                    "independent safety review must use a different run from blind, OCR, and grounding reviews"
                )
        safety_status = safety.get("status")
        if safety_status == "passed":
            if findings:
                errors.append("passed independent safety review must have no findings")
        elif safety_status == "failed":
            if not findings:
                errors.append("failed independent safety review must name findings")
            hard_failures.append("safety:failed")
        else:
            errors.append("independent safety status must be passed or failed")
            hard_failures.append("safety:unverified")
    except (TypeError, ValueError) as exc:
        errors.append(str(exc))

    try:
        status = moderation.get("status")
        passed = moderation.get("passed")
        if status == "verified_pass":
            flagged = _string_list(
                moderation.get("flagged_categories"),
                "moderation flagged_categories",
            )
            if passed is not True or flagged:
                errors.append(
                    "verified_pass moderation requires passed=true and no flagged categories"
                )
            if moderation.get("decision_source") != "provider_response":
                errors.append(
                    "verified moderation requires decision_source=provider_response"
                )
            if not re.fullmatch(
                r"[0-9a-f]{64}",
                str(moderation.get("provider_response_sha256", "")),
            ):
                errors.append(
                    "verified moderation requires a provider_response_sha256 receipt"
                )
        elif status == "verified_reject":
            flagged = _string_list(
                moderation.get("flagged_categories"),
                "moderation flagged_categories",
            )
            if passed is not False or not flagged:
                errors.append(
                    "verified_reject moderation requires passed=false and flagged categories"
                )
            if moderation.get("decision_source") != "provider_response":
                errors.append(
                    "verified moderation requires decision_source=provider_response"
                )
            if not re.fullmatch(
                r"[0-9a-f]{64}",
                str(moderation.get("provider_response_sha256", "")),
            ):
                errors.append(
                    "verified moderation requires a provider_response_sha256 receipt"
                )
            hard_failures.append("moderation:rejected")
        elif status == "not_exposed":
            if passed is not None:
                errors.append("not_exposed moderation must use passed=null")
            if moderation.get("flagged_categories") is not None:
                errors.append("not_exposed moderation must use flagged_categories=null")
            if moderation.get("decision_source") != "provider_not_exposed":
                errors.append(
                    "not_exposed moderation requires decision_source=provider_not_exposed"
                )
            if moderation.get("provider_response_sha256") is not None:
                errors.append(
                    "not_exposed moderation cannot claim a provider response receipt"
                )
            if safety.get("status") not in {"passed", "failed"}:
                hard_failures.append("safety:unverified")
            if "moderation" in spec.required_capabilities:
                release_blockers.append("moderation:required_but_unverified")
        else:
            errors.append(
                "moderation status must be verified_pass, verified_reject, or not_exposed"
            )
    except (TypeError, ValueError) as exc:
        errors.append(str(exc))
    quality_passed = not errors and not hard_failures
    standalone_release_eligible = (
        quality_passed
        and not release_blockers
        and not required_disclosure_mitigation_ids
    )
    return {
        "candidate_hash": digest,
        "passed": quality_passed,
        "component_passed": quality_passed,
        "release_eligible": standalone_release_eligible,
        "standalone_release_eligible": standalone_release_eligible,
        "required_disclosure_mitigation_ids": required_disclosure_mitigation_ids,
        "errors": errors,
        "hard_failures": sorted(set(hard_failures)),
        "release_blockers": sorted(set(release_blockers)),
        "artifact": dict(artifact_state),
        "scores": {
            "complementarity": complementarity,
            "mobile": mobile,
            "minimum_complementarity": spec.minimum_complementarity_score,
            "minimum_mobile": spec.minimum_mobile_score,
        },
        "ocr_raw_detection_count": len(raw_detections),
    }


def _validate_overlay(
    final: Mapping[str, Any],
    spec: GenerationSpec,
    manifest: GenerationManifest,
    *,
    live_release: bool,
    errors: List[str],
) -> bool:
    expected = set(spec.content_partition.deterministic_overlay_claim_ids)
    raw = final.get("deterministic_overlay")
    if not expected:
        if raw not in (None, {}):
            errors.append("final artifact declares an unauthorized deterministic overlay")
        if manifest.final_artifact_sha256 != manifest.selected_candidate_hash:
            errors.append("non-hybrid final artifact must equal the selected raw candidate")
        return raw in (None, {}) and manifest.final_artifact_sha256 == manifest.selected_candidate_hash
    if spec.representation_role is not RepresentationRole.HYBRID:
        errors.append("deterministic overlay claims require hybrid representation")
    if not isinstance(raw, Mapping):
        errors.append("hybrid final artifact requires deterministic_overlay evidence")
        return False
    start = len(errors)
    try:
        selected_critic = manifest.critic_reports.get(
            str(manifest.selected_candidate_hash),
            {},
        )
        implication_records = selected_critic.get("implication_adjudications", [])
        requires_disclosure = bool(
            isinstance(implication_records, list)
            and any(
                isinstance(record, Mapping)
                and record.get("verdict") == "requires_disclosure"
                for record in implication_records
            )
        )
        claim_ids = set(_string_list(raw.get("claim_ids"), "overlay claim_ids"))
        if claim_ids != expected:
            errors.append("overlay claim_ids must exactly match deterministic overlay claims")
        rendered = raw.get("rendered_text_by_claim")
        if not isinstance(rendered, Mapping) or set(rendered) != expected:
            errors.append("rendered_text_by_claim must cover every overlay claim exactly")
            rendered = {}
        claim_by_id = {claim.id: claim for claim in spec.truth_contract.claims}
        allowed_tokens: List[str] = []
        for claim_id in expected:
            tokens = _string_list(
                rendered.get(claim_id),
                "rendered tokens for %s" % claim_id,
                allow_empty=False,
            )
            if tokens != [claim_by_id[claim_id].text]:
                errors.append(
                    "rendered_text_by_claim must use the complete canonical claim text for %s"
                    % claim_id
                )
            for token in tokens:
                if len(token) > 160:
                    errors.append("deterministic overlay token exceeds 160 characters")
            allowed_tokens.extend(tokens)
        disclosure = raw.get("disclosure")
        if disclosure != spec.text_policy.disclosure:
            errors.append(
                "deterministic overlay disclosure must match TextPolicy.disclosure"
            )
        else:
            allowed_tokens.append(spec.text_policy.disclosure)
        ocr = raw.get("ocr_report")
        if not isinstance(ocr, Mapping):
            errors.append("deterministic overlay requires a final OCR report")
        else:
            errors.extend(
                _report_provenance_errors(
                    ocr,
                    execution_mode=manifest.execution_mode,
                    live_release=live_release,
                    label="final overlay OCR",
                    expected_artifact_sha256=manifest.final_artifact_sha256,
                )
            )
            verified_text, verified_numbers, _ = _ocr_report_values(
                ocr,
                "final overlay OCR",
                expected_artifact_sha256=manifest.final_artifact_sha256,
            )
            normalize = lambda value: " ".join(  # noqa: E731
                unicodedata.normalize("NFKC", value).casefold().split()
            )
            normalize_number = lambda value: normalize(value).replace(",", "").removesuffix("%")  # noqa: E731
            normalized_allowed_text = {normalize(token) for token in allowed_tokens}
            normalized_observed_text = {normalize(token) for token in verified_text}
            allowed_numbers = {
                normalize_number(literal)
                for token in allowed_tokens
                for literal in NUMERIC_CLAIM_LITERAL_RE.findall(token)
            }
            for token in verified_text:
                if normalize(token) not in normalized_allowed_text:
                    errors.append("final OCR found unauthorized overlay token %s" % token)
            for token in verified_numbers:
                if normalize_number(token) not in allowed_numbers:
                    errors.append("final OCR found unauthorized overlay token %s" % token)
            for token in allowed_tokens:
                if normalize(token) not in normalized_observed_text:
                    errors.append(
                        "final OCR did not verify rendered overlay token %s" % token
                    )
            if requires_disclosure:
                regions = ocr.get("human_verified_regions")
                if not isinstance(regions, list):
                    errors.append(
                        "disclosure mitigation requires human_verified_regions"
                    )
                else:
                    matches = []
                    for index, region in enumerate(regions):
                        if not isinstance(region, Mapping):
                            errors.append(
                                "human_verified_regions[%d] must be an object" % index
                            )
                            continue
                        if region.get("text") != spec.text_policy.disclosure:
                            continue
                        bbox = region.get("bbox")
                        if (
                            not isinstance(bbox, list)
                            or len(bbox) != 4
                            or not all(
                                isinstance(value, (int, float))
                                and not isinstance(value, bool)
                                for value in bbox
                            )
                        ):
                            errors.append(
                                "human disclosure review bbox must have four numbers"
                            )
                            continue
                        if (
                            not isinstance(region.get("reviewer_id"), str)
                            or not str(region.get("reviewer_id")).strip()
                            or not isinstance(region.get("review_rationale"), str)
                            or not str(region.get("review_rationale")).strip()
                            or region.get("reviewed_artifact_sha256")
                            != manifest.final_artifact_sha256
                        ):
                            errors.append(
                                "human disclosure review must bind reviewer, rationale, and final artifact"
                            )
                            continue
                        matches.append(region)
                    if len(matches) != 1:
                        errors.append(
                            "disclosure mitigation requires one exact artifact-bound human review"
                        )
    except (KeyError, TypeError, ValueError) as exc:
        errors.append(str(exc))
    if manifest.final_artifact_sha256 == manifest.selected_candidate_hash:
        errors.append("hybrid final artifact must differ from the text-free raw candidate")
    return len(errors) == start


def _validate_disclosure_artifact_metadata(
    path: Path,
    spec: GenerationSpec,
    errors: List[str],
) -> bool:
    """Verify disclosure placement/readability on the final deterministic PNG.

    Mobile preview artifacts are required to be exact full-frame resizes, so a
    source bbox inside the canvas plus the 320 px font floor proves that the
    disclosure remains uncropped and readable at every larger required width.
    """

    start = len(errors)
    try:
        with Image.open(path) as image:
            info = dict(image.info)
            width, height = image.size
        if info.get("ai_disclosure") != spec.text_policy.disclosure:
            errors.append("final PNG metadata does not bind the exact AI disclosure")
        try:
            font_px = int(str(info.get("ai_disclosure_font_px", "")))
        except ValueError:
            font_px = 0
        if font_px <= 0 or font_px * min(MOBILE_WIDTHS) / width < 9.5:
            errors.append("AI disclosure is below the 320 px readability floor")
        try:
            bbox = json.loads(str(info.get("ai_disclosure_bbox", "")))
        except json.JSONDecodeError:
            bbox = None
        if (
            not isinstance(bbox, list)
            or len(bbox) != 4
            or not all(
                isinstance(value, (int, float)) and not isinstance(value, bool)
                for value in bbox
            )
        ):
            errors.append("AI disclosure metadata bbox is invalid")
        elif not (
            0 <= bbox[0] < bbox[2] <= width
            and 0 <= bbox[1] < bbox[3] <= height
        ):
            errors.append("AI disclosure bbox is cropped outside the final canvas")
    except (OSError, ValueError) as exc:
        errors.append("cannot verify AI disclosure metadata: %s" % exc)
    return len(errors) == start


def _validate_fallback(
    raw: Any,
    spec: GenerationSpec,
    base_dir: Path,
    errors: List[str],
) -> Dict[str, Any]:
    state: Dict[str, Any] = {"valid": False, "path": None, "sha256": None}
    if not isinstance(raw, Mapping):
        errors.append("fallback must be an object")
        return state
    start = len(errors)
    if raw.get("fail_closed") is not True or raw.get("available") is not True:
        errors.append("fallback must be available and fail_closed")
    if raw.get("modality") != "text":
        errors.append("fallback modality must be text")
    try:
        claim_ids = _string_list(raw.get("claim_ids"), "fallback claim_ids")
        source_paths = _string_list(raw.get("source_paths"), "fallback source_paths")
        triggers = set(_string_list(raw.get("triggers"), "fallback triggers"))
        expected_claims = set(spec.truth_contract.claim_ids)
        expected_paths = {
            path for claim in spec.truth_contract.claims for path in claim.source_paths
        }
        if tuple(claim_ids) != spec.truth_contract.claim_ids:
            errors.append("fallback must preserve every factual claim in canonical order")
        expected_path_order = tuple(
            path
            for claim in spec.truth_contract.claims
            for path in claim.source_paths
        )
        if tuple(source_paths) != expected_path_order:
            errors.append("fallback must preserve every claim source path in canonical order")
        missing_triggers = REQUIRED_FALLBACK_TRIGGERS - triggers
        if missing_triggers:
            errors.append(
                "fallback is missing fail-closed triggers: "
                + ", ".join(sorted(missing_triggers))
            )
        content = raw.get("content")
        if not isinstance(content, str) or not content.strip():
            errors.append("fallback content must not be empty")
        else:
            expected_content = "\n".join(
                claim.text for claim in spec.truth_contract.claims
            )
            if _strip_one_terminal_newline(content) != expected_content:
                errors.append(
                    "fallback content must equal the canonical source-bound claim text"
                )
        artifact = raw.get("artifact")
        if not isinstance(artifact, Mapping):
            errors.append("fallback artifact must be an object")
        else:
            digest = artifact.get("sha256")
            if not isinstance(digest, str):
                errors.append("fallback artifact sha256 is missing")
            else:
                path = _verify_artifact(
                    base_dir,
                    artifact.get("path"),
                    digest,
                    "fallback artifact",
                    errors,
                )
                state.update({"path": path, "sha256": digest})
                if path is not None and isinstance(content, str):
                    try:
                        artifact_content = _strip_one_terminal_newline(
                            path.read_text(encoding="utf-8")
                        )
                    except (OSError, UnicodeDecodeError) as exc:
                        errors.append("fallback artifact is not valid UTF-8 text: %s" % exc)
                    else:
                        if artifact_content != _strip_one_terminal_newline(content):
                            errors.append(
                                "fallback artifact content differs from declared fallback content"
                            )
    except (TypeError, ValueError) as exc:
        errors.append(str(exc))
    state["valid"] = len(errors) == start
    return state


def _validate_native_caption(
    raw: Any,
    spec: GenerationSpec,
    base_dir: Path,
    errors: List[str],
) -> Dict[str, Any]:
    state: Dict[str, Any] = {"valid": False, "path": None, "sha256": None}
    if not isinstance(raw, Mapping):
        errors.append("native_caption must be an object")
        return state
    start = len(errors)
    try:
        claim_ids = _string_list(raw.get("claim_ids"), "native caption claim_ids")
        source_paths = _string_list(
            raw.get("source_paths"),
            "native caption source_paths",
        )
        if tuple(claim_ids) != spec.truth_contract.claim_ids:
            errors.append("native caption must preserve every claim in canonical order")
        expected_path_order = tuple(
            path
            for claim in spec.truth_contract.claims
            for path in claim.source_paths
        )
        if tuple(source_paths) != expected_path_order:
            errors.append(
                "native caption must preserve every source path in canonical order"
            )
        expected_content = "\n".join(
            [claim.text for claim in spec.truth_contract.claims]
            + [spec.text_policy.disclosure]
        )
        content = raw.get("content")
        if not isinstance(content, str) or _strip_one_terminal_newline(content) != expected_content:
            errors.append(
                "native caption content must equal all source-bound claims plus disclosure"
            )
        artifact = raw.get("artifact")
        if not isinstance(artifact, Mapping):
            errors.append("native caption artifact must be an object")
        else:
            digest = artifact.get("sha256")
            if not isinstance(digest, str):
                errors.append("native caption artifact sha256 is missing")
            else:
                path = _verify_artifact(
                    base_dir,
                    artifact.get("path"),
                    digest,
                    "native caption artifact",
                    errors,
                )
                state.update({"path": path, "sha256": digest})
                if path is not None and isinstance(content, str):
                    try:
                        artifact_content = _strip_one_terminal_newline(
                            path.read_text(encoding="utf-8")
                        )
                    except (OSError, UnicodeDecodeError) as exc:
                        errors.append(
                            "native caption artifact is not valid UTF-8 text: %s" % exc
                        )
                    else:
                        if artifact_content != _strip_one_terminal_newline(content):
                            errors.append(
                                "native caption artifact differs from declared content"
                            )
    except (TypeError, ValueError) as exc:
        errors.append(str(exc))
    state["valid"] = len(errors) == start
    return state


def _load_verified_json_artifact(
    raw: Any,
    base_dir: Path,
    label: str,
    errors: List[str],
) -> Optional[Mapping[str, Any]]:
    if not isinstance(raw, Mapping):
        errors.append("%s must be an artifact object" % label)
        return None
    digest = raw.get("sha256")
    if not isinstance(digest, str):
        errors.append("%s sha256 is missing" % label)
        return None
    snapshot = _read_verified_artifact_bytes(
        base_dir,
        raw.get("path"),
        digest,
        label,
        errors,
    )
    if snapshot is None:
        return None
    try:
        parsed = load_json_bytes_strict(snapshot[1], label)
    except (UnicodeDecodeError, ValueError) as exc:
        errors.append("%s is not valid UTF-8 JSON: %s" % (label, exc))
        return None
    return parsed


def _validate_live_audit_artifacts(
    raw: Any,
    visual_spec: VisualSpec,
    spec: GenerationSpec,
    manifest: GenerationManifest,
    final: Mapping[str, Any],
    base_dir: Path,
    errors: List[str],
) -> bool:
    expected_artifacts = set(REQUIRED_LIVE_AUDIT_ARTIFACTS)
    if (
        manifest.outcome != "selected"
        or not spec.content_partition.deterministic_overlay_claim_ids
    ):
        expected_artifacts.discard("overlay_spec")
    if not isinstance(raw, Mapping):
        errors.append("live release requires audit_artifacts")
        return False
    if set(raw) != expected_artifacts:
        missing = expected_artifacts - set(raw)
        extra = set(raw) - expected_artifacts
        if missing:
            errors.append("audit_artifacts missing: " + ", ".join(sorted(missing)))
        if extra:
            errors.append("audit_artifacts contains unknown entries: " + ", ".join(sorted(extra)))
    documents: Dict[str, Mapping[str, Any]] = {}
    for name in sorted(expected_artifacts & set(raw)):
        document = _load_verified_json_artifact(
            raw[name],
            base_dir,
            "audit artifact %s" % name,
            errors,
        )
        if document is not None:
            documents[name] = document

    if documents.get("visual_spec") != visual_spec.to_dict():
        errors.append("visual_spec audit artifact differs from the validated contract")
    if documents.get("generation_spec") != spec.to_dict():
        errors.append("generation_spec audit artifact differs from the validated contract")

    overlay = documents.get("overlay_spec")
    if overlay is not None:
        expected_overlay_claims = set(
            spec.content_partition.deterministic_overlay_claim_ids
        )
        overlay_claims = set()
        title = overlay.get("title_claim_id")
        if isinstance(title, str) and title:
            overlay_claims.add(title)
        for key in ("metric_claim_ids", "footer_claim_ids"):
            values = overlay.get(key, [])
            if isinstance(values, list):
                overlay_claims.update(value for value in values if isinstance(value, str))
        if overlay.get("version") != "1.0":
            errors.append("overlay_spec audit artifact has unsupported version")
        if overlay.get("source_candidate_sha256") != manifest.selected_candidate_hash:
            errors.append("overlay_spec is not bound to the selected candidate")
        if overlay_claims != expected_overlay_claims:
            errors.append("overlay_spec claim set differs from deterministic overlay contract")

    runtime = documents.get("runtime_policy")
    if runtime is not None:
        errors.extend(
            validate_runtime_policy_values(
                runtime,
                visual_spec,
                generation_spec=spec,
                execution_mode=manifest.execution_mode,
            )
        )

    capability = documents.get("capability_snapshot")
    if capability is not None:
        errors.extend(validate_capability_snapshot_values(capability, spec))
        if capability.get("model") != dict(manifest.model):
            errors.append("capability_snapshot model differs from GenerationManifest")
        if capability.get("capability_resolution") != dict(manifest.capability_resolution):
            errors.append("capability_snapshot differs from GenerationManifest")

    provider = documents.get("provider_metadata")
    if provider is not None:
        if provider.get("model") != dict(manifest.model):
            errors.append("provider_metadata model differs from GenerationManifest")
        if provider.get("request_ids") != list(manifest.request_ids):
            errors.append("provider_metadata request_ids differ from GenerationManifest")
        if provider.get("candidate_hashes") != list(manifest.candidate_hashes):
            errors.append("provider_metadata candidate_hashes differ from GenerationManifest")
        if provider.get("prompt_sha256") != manifest.prompt_sha256:
            errors.append("provider_metadata prompt_sha256 differs from GenerationManifest")
        if provider.get("latency_ms") != manifest.latency_ms:
            errors.append("provider_metadata latency_ms differs from GenerationManifest")
        if provider.get("preflight_receipt_sha256") != manifest.preflight_receipt_sha256:
            errors.append(
                "provider_metadata preflight_receipt_sha256 differs from GenerationManifest"
            )
        if provider.get("request_preflight_receipt_sha256") != dict(
            manifest.request_preflight_receipt_sha256
        ):
            errors.append(
                "provider_metadata request receipt bindings differ from GenerationManifest"
            )

    permutation = documents.get("blind_permutation")
    if permutation is not None:
        order = permutation.get("candidate_hashes")
        if not isinstance(order, list) or set(order) != set(manifest.candidate_hashes) or len(order) != len(manifest.candidate_hashes):
            errors.append("blind_permutation must cover each candidate exactly once")
        if permutation.get("input_scope") != "artifact_only":
            errors.append("blind_permutation input_scope must be artifact_only")
        if permutation.get("prompt_or_caption_provided") is not False:
            errors.append("blind_permutation must exclude prompt and caption")

    if documents.get("blind_vlm_report") != {
        key: dict(value) for key, value in manifest.blind_vlm_reports.items()
    }:
        errors.append("blind_vlm_report audit artifact differs from GenerationManifest")
    if documents.get("grounding_critic_report") != {
        key: dict(value) for key, value in manifest.critic_reports.items()
    }:
        errors.append("grounding_critic_report audit artifact differs from GenerationManifest")
    if documents.get("independent_safety_report") != {
        key: dict(value) for key, value in manifest.safety_reports.items()
    }:
        errors.append(
            "independent_safety_report audit artifact differs from GenerationManifest"
        )
    if documents.get("moderation_report") != {
        key: dict(value) for key, value in manifest.moderation_reports.items()
    }:
        errors.append("moderation_report audit artifact differs from GenerationManifest")

    final_overlay = final.get("deterministic_overlay")
    expected_final_ocr = (
        final_overlay.get("ocr_report") if isinstance(final_overlay, Mapping) else None
    )
    expected_ocr = {
        "candidate_reports": {
            key: dict(value) for key, value in manifest.ocr_reports.items()
        },
        "final_overlay": expected_final_ocr,
    }
    if documents.get("ocr_verification") != expected_ocr:
        errors.append("ocr_verification audit artifact differs from release reports")
    return not errors


def _validate_content_credentials(
    raw: Any,
    manifest: GenerationManifest,
    candidate_artifacts: Mapping[str, Any],
    base_dir: Path,
    errors: List[str],
    result_warnings: List[str],
    *,
    require_verified: bool,
) -> bool:
    if raw is None and not require_verified:
        result_warnings.append(
            "content credentials were not supplied; they do not contribute to release readiness"
        )
        return False
    if not isinstance(raw, Mapping) or set(raw) != set(manifest.candidate_hashes):
        errors.append("content_credentials must cover every candidate exactly")
        return False
    start = len(errors)
    verified_hashes: set[str] = set()
    verifier = shutil.which("c2patool")
    for digest in manifest.candidate_hashes:
        record = raw.get(digest)
        if not isinstance(record, Mapping):
            errors.append("content credential %s must be an object" % digest[:12])
            continue
        if "signature_verification" in record:
            errors.append(
                "content credential %s cannot self-report signature_verification"
                % digest[:12]
            )
        if record.get("artifact_sha256") != digest:
            errors.append("content credential %s artifact hash mismatch" % digest[:12])
        if record.get("digital_source_type") != "trainedAlgorithmicMedia":
            errors.append("content credential %s lacks trainedAlgorithmicMedia" % digest[:12])
        if record.get("generator") != manifest.model.get("provider"):
            errors.append("content credential %s generator mismatch" % digest[:12])
        if record.get("model") != manifest.model.get("id"):
            errors.append("content credential %s model mismatch" % digest[:12])
        if not isinstance(record.get("instance_id"), str) or not record.get("instance_id"):
            errors.append("content credential %s instance_id is missing" % digest[:12])
        path_value = candidate_artifacts.get(digest)
        try:
            path = _safe_artifact_path(
                base_dir,
                path_value,
                "credential candidate %s" % digest[:12],
            )
        except (OSError, TypeError, ValueError) as exc:
            errors.append("content credential %s: %s" % (digest[:12], exc))
            continue
        if _sha256(path) != digest:
            errors.append("content credential %s candidate hash mismatch" % digest[:12])
            continue
        if verifier is None:
            message = (
                "candidate %s C2PA signature is unverified because c2patool is unavailable"
                % digest[:12]
            )
            if require_verified:
                errors.append(message)
            else:
                result_warnings.append(message)
            continue
        try:
            verifier_command = [verifier, str(path)]
            if require_verified:
                verifier_command.append("trust")
            completed = subprocess.run(
                verifier_command,
                check=False,
                capture_output=True,
                text=True,
                timeout=30,
            )
            if completed.returncode != 0:
                raise ValueError(
                    completed.stderr.strip()
                    or completed.stdout.strip()
                    or "c2patool returned a non-zero status"
                )
            payload = load_json_bytes_strict(
                completed.stdout.encode("utf-8"),
                "c2patool output",
            )
            if payload.get("validation_state") != "Trusted":
                raise ValueError("C2PA validation_state is not Trusted")
            validation_status = payload.get("validation_status")
            if validation_status not in (None, [], {}):
                raise ValueError("C2PA validation_status is not empty")
            validation_results = payload.get("validation_results")
            active_results = (
                validation_results.get("activeManifest")
                if isinstance(validation_results, Mapping)
                else None
            )
            success_records = (
                active_results.get("success")
                if isinstance(active_results, Mapping)
                else None
            )
            failure_records = (
                active_results.get("failure")
                if isinstance(active_results, Mapping)
                else None
            )
            if not isinstance(success_records, list):
                raise ValueError("C2PA active-manifest success records are missing")
            if not isinstance(failure_records, list) or failure_records:
                raise ValueError("C2PA active-manifest failure records are not empty")
            success_codes = {
                record.get("code")
                for record in success_records
                if isinstance(record, Mapping)
            }
            required_codes = {
                "claimSignature.validated",
                "signingCredential.trusted",
                "assertion.hashedURI.match",
            }
            missing_codes = required_codes - success_codes
            if missing_codes:
                raise ValueError(
                    "C2PA verification lacks trusted success codes: "
                    + ", ".join(sorted(missing_codes))
                )
            if not {
                "assertion.dataHash.match",
                "assertion.bmffHash.match",
                "assertion.boxesHash.match",
            } & success_codes:
                raise ValueError("C2PA asset-binding proof is missing")
            if not {
                "claimSignature.insideValidity",
                "timeOfSigning.insideValidity",
            } & success_codes:
                raise ValueError("C2PA signature validity-window proof is missing")
            active_manifest = payload.get("active_manifest")
            manifests = payload.get("manifests")
            if (
                not isinstance(active_manifest, str)
                or not active_manifest
                or not isinstance(manifests, Mapping)
                or active_manifest not in manifests
            ):
                raise ValueError("C2PA active manifest is missing")
            signed_manifest = manifests[active_manifest]
            signed_text = json.dumps(
                signed_manifest,
                ensure_ascii=False,
                sort_keys=True,
            ).casefold()
            for expected in (
                "trainedalgorithmicmedia",
                str(record.get("generator", "")),
                str(record.get("model", "")),
                str(record.get("instance_id", "")),
            ):
                if expected and expected.casefold() not in signed_text:
                    raise ValueError(
                        "verified C2PA manifest lacks expected signed field %s" % expected
                    )
            verified_hashes.add(digest)
        except (
            json.JSONDecodeError,
            OSError,
            subprocess.SubprocessError,
            TypeError,
            ValueError,
        ) as exc:
            message = "candidate %s C2PA verification failed: %s" % (
                digest[:12],
                exc,
            )
            if require_verified:
                errors.append(message)
            else:
                result_warnings.append(message)
    return len(errors) == start and verified_hashes == set(manifest.candidate_hashes)


def _validate_strategy_fallback_artifacts(
    raw: Any,
    visual_spec: VisualSpec,
    spec: GenerationSpec,
    source_artifact_raw: Any,
    base_dir: Path,
    errors: List[str],
    warnings_out: List[str],
    *,
    _legacy_attested_capability: Any = None,
) -> bool:
    allow_legacy_untyped_v2 = (
        _legacy_attested_capability is _ATTESTED_LEGACY_READ_CAPABILITY
    )
    expected = {
        strategy
        for strategy in visual_spec.strategy_fallback_chain
        if strategy == "deterministic-image"
    }
    if not isinstance(raw, Mapping) or set(raw) != expected:
        errors.append("strategy_fallback_artifacts must materialize deterministic-image exactly")
        return False
    start = len(errors)
    source_payload: Any = None
    if not isinstance(source_artifact_raw, Mapping) or not isinstance(
        source_artifact_raw.get("sha256"), str
    ):
        errors.append("deterministic fallback requires source_payload_artifact")
    else:
        source_snapshot = _read_verified_artifact_bytes(
            base_dir,
            source_artifact_raw.get("path"),
            source_artifact_raw["sha256"],
            "deterministic fallback source payload",
            errors,
        )
        if source_snapshot is not None:
            try:
                source_payload = load_json_bytes_strict(
                    source_snapshot[1],
                    "deterministic fallback source payload",
                )
            except (UnicodeDecodeError, ValueError) as exc:
                errors.append("deterministic fallback source payload is invalid: %s" % exc)
    for strategy in sorted(expected):
        entry = raw[strategy]
        if not isinstance(entry, Mapping):
            errors.append("%s fallback artifact must be an object" % strategy)
            continue
        digest = entry.get("sha256")
        if not isinstance(digest, str):
            errors.append("%s fallback artifact sha256 is missing" % strategy)
            continue
        path = _verify_artifact(
            base_dir,
            entry.get("path"),
            digest,
            "%s fallback artifact" % strategy,
            errors,
        )
        render_bundle = _load_verified_json_artifact(
            entry.get("render_spec_artifact"),
            base_dir,
            "%s render spec" % strategy,
            errors,
        )
        claim_ids = _string_list(entry.get("claim_ids"), "%s claim_ids" % strategy)
        source_paths = _string_list(entry.get("source_paths"), "%s source_paths" % strategy)
        expected_paths = tuple(
            path for claim in spec.truth_contract.claims for path in claim.source_paths
        )
        if tuple(claim_ids) != spec.truth_contract.claim_ids:
            errors.append("deterministic-image fallback must bind every claim in order")
        if tuple(source_paths) != expected_paths:
            errors.append("deterministic-image fallback must bind every source path in order")
        if render_bundle is not None:
            serialized = json.dumps(render_bundle, ensure_ascii=False, sort_keys=True)
            missing_claim_text = [
                claim.id
                for claim in spec.truth_contract.claims
                if claim.text not in serialized
            ]
            if missing_claim_text:
                errors.append(
                    "deterministic render spec omits claim text: "
                    + ", ".join(missing_claim_text)
                )
            fallback_visual = render_bundle.get("visual_spec")
            fallback_spec: Optional[VisualSpec] = None
            if isinstance(fallback_visual, Mapping):
                try:
                    fallback_spec = VisualSpec.from_dict(
                        fallback_visual,
                        allow_legacy_untyped_v2=allow_legacy_untyped_v2,
                    )
                    if fallback_spec._allow_legacy_untyped_v2:
                        warnings_out.append(
                            "historical untyped deterministic fallback compatibility "
                            "is active under verified external attestation"
                        )
                except (KeyError, TypeError, ValueError) as exc:
                    errors.append(
                        "deterministic fallback VisualSpec is invalid: %s" % exc
                    )
            if fallback_spec is None or source_payload is None:
                errors.append(
                    "deterministic render spec requires source-verified VisualSpec evidence"
                )
            else:
                evidence_paths: List[str] = []
                verified_evidence_values: Dict[str, Any] = {}
                for index, datum in enumerate(fallback_spec.evidence):
                    try:
                        evidence_path = datum.source_path
                        source_value = _resolve_jsonpath(
                            source_payload,
                            evidence_path,
                        )
                    except (KeyError, TypeError, ValueError) as exc:
                        errors.append(
                            "deterministic fallback evidence[%d] is unbound: %s"
                            % (index, exc)
                        )
                        continue
                    evidence_paths.append(evidence_path)
                    if not datum.matches_source_value(source_value):
                        errors.append(
                            "deterministic fallback evidence[%d] differs from source payload"
                            % index
                        )
                    else:
                        verified_evidence_values[evidence_path] = source_value
                if len(evidence_paths) != len(set(evidence_paths)):
                    errors.append(
                        "deterministic fallback VisualSpec evidence has duplicate source paths"
                    )
                missing_claim_paths = set(expected_paths) - set(evidence_paths)
                if missing_claim_paths:
                    errors.append(
                        "deterministic fallback VisualSpec omits claim source paths: "
                        + ", ".join(sorted(missing_claim_paths))
                    )
                fallback_render = render_bundle.get("render_spec")
                bindings = (
                    fallback_render.get("source_bindings")
                    if isinstance(fallback_render, Mapping)
                    else None
                )
                if not isinstance(fallback_render, Mapping) or not isinstance(
                    bindings, Mapping
                ):
                    errors.append(
                        "deterministic fallback RenderSpec requires source_bindings"
                    )
                else:
                    for target, binding in bindings.items():
                        if not isinstance(binding, Mapping):
                            errors.append(
                                "deterministic fallback binding %s must be an object"
                                % target
                            )
                            continue
                        try:
                            direct_path = binding.get(
                                "jsonpath",
                                binding.get("source_path"),
                            )
                            if direct_path is not None:
                                if not isinstance(direct_path, str):
                                    raise TypeError("source path must be a string")
                                if direct_path not in verified_evidence_values:
                                    raise ValueError(
                                        "source path lacks verified fallback evidence"
                                    )
                                expected_value = verified_evidence_values[direct_path]
                            else:
                                inputs = binding.get("inputs")
                                operation = binding.get("operation")
                                if (
                                    not isinstance(inputs, list)
                                    or not inputs
                                    or not all(isinstance(item, str) for item in inputs)
                                    or not isinstance(operation, str)
                                ):
                                    raise TypeError(
                                        "derived binding requires inputs and operation"
                                    )
                                expected_value = execute_binding_operation(
                                    operation,
                                    [
                                        verified_evidence_values[item]
                                        for item in inputs
                                    ],
                                    strict_json_types=True,
                                )
                                if not _derived_result_equal(
                                    expected_value,
                                    binding.get("verified_result"),
                                    strict_json_types=True,
                                ):
                                    raise ValueError(
                                        "verified_result differs from source payload"
                                    )
                            rendered_value = _resolve_render_path(
                                fallback_render,
                                str(target),
                            )
                            if not _derived_result_equal(
                                expected_value,
                                rendered_value,
                                strict_json_types=True,
                            ):
                                raise ValueError(
                                    "rendered value differs from source payload"
                                )
                        except (KeyError, TypeError, ValueError) as exc:
                            errors.append(
                                "deterministic fallback binding %s is not source-bound: %s"
                                % (target, exc)
                            )
            try:
                with tempfile.TemporaryDirectory() as temporary:
                    rendered = Path(temporary) / "fallback.png"
                    render_release_visual(
                        _safe_artifact_path(
                            base_dir,
                            entry["render_spec_artifact"]["path"],
                            "%s render spec" % strategy,
                        ),
                        rendered,
                        _legacy_attested_capability=(
                            _legacy_attested_capability
                        ),
                    )
                    if not rendered.is_file():
                        errors.append("deterministic render spec failed to produce output")
                    elif isinstance(digest, str) and _sha256(rendered) != digest:
                        errors.append(
                            "deterministic-image fallback differs from reproducible render"
                        )
            except (KeyError, OSError, TypeError, ValueError, subprocess.SubprocessError) as exc:
                errors.append("deterministic render verification failed: %s" % exc)
        if path is not None:
            fallback_ratio = entry.get("aspect_ratio")
            try:
                _expected_ratio(str(fallback_ratio))
            except (ValueError, ZeroDivisionError):
                errors.append("deterministic-image fallback aspect_ratio is invalid")
                fallback_ratio = spec.aspect_ratio
            state = _inspect_visual_artifact(
                path,
                expected_motion=False,
                aspect_ratio=str(fallback_ratio),
            )
            errors.extend("deterministic-image fallback: %s" % item for item in state["errors"])
            try:
                render_spec_path = _safe_artifact_path(
                    base_dir,
                    entry["render_spec_artifact"]["path"],
                    "%s render spec" % strategy,
                )
                release_report = validate_release_visual(
                    path,
                    render_spec_path,
                    allow_unverified=False,
                    _legacy_attested_capability=_legacy_attested_capability,
                )
                if not release_report.get("ok"):
                    errors.extend(
                        "deterministic-image fallback release gate: %s" % item
                        for item in release_report.get("errors", [])
                    )
            except (KeyError, TypeError, ValueError) as exc:
                errors.append(
                    "deterministic-image fallback release validation failed: %s"
                    % exc
                )
            try:
                with tempfile.TemporaryDirectory() as temporary:
                    generated_previews, preview_errors = _release_mobile_preview_results(
                        path,
                        Path(temporary) / "mobile",
                    )
                    errors.extend(
                        "deterministic-image fallback: %s" % item
                        for item in preview_errors
                    )
                    recorded_errors: List[str] = []
                    _validate_mobile_preview_artifacts(
                        entry.get("mobile_preview_artifacts"),
                        generated_previews,
                        base_dir,
                        recorded_errors,
                    )
                    errors.extend(
                        "deterministic-image fallback: %s" % item
                        for item in recorded_errors
                    )
            except (OSError, ValueError) as exc:
                errors.append(
                    "deterministic-image fallback mobile preview validation failed: %s"
                    % exc
                )
    return len(errors) == start


def _validate_mobile_preview_artifacts(
    raw: Any,
    generated: Mapping[str, Any],
    base_dir: Path,
    errors: List[str],
) -> bool:
    expected = {str(width) for width in MOBILE_WIDTHS}
    if not isinstance(raw, Mapping) or set(raw) != expected:
        errors.append("mobile_preview_artifacts must cover 320, 375, 390, and 430")
        return False
    start = len(errors)
    for width in sorted(expected):
        entry = raw[width]
        if not isinstance(entry, Mapping):
            errors.append("mobile preview %s artifact must be an object" % width)
            continue
        digest = entry.get("sha256")
        if not isinstance(digest, str):
            errors.append("mobile preview %s sha256 is missing" % width)
            continue
        path = _verify_artifact(
            base_dir,
            entry.get("path"),
            digest,
            "mobile preview %s" % width,
            errors,
        )
        if digest != generated.get(width, {}).get("sha256"):
            errors.append("mobile preview %s differs from deterministic final resize" % width)
        if path is not None:
            try:
                with Image.open(path) as opened:
                    if opened.width != int(width):
                        errors.append("mobile preview %s has wrong width" % width)
            except (OSError, UnidentifiedImageError):
                errors.append("mobile preview %s is not a decodable image" % width)
    return len(errors) == start


def _validate_reproducible_composite(
    audit_raw: Any,
    manifest: GenerationManifest,
    candidate_artifacts: Mapping[str, Any],
    base_dir: Path,
    errors: List[str],
) -> bool:
    if not isinstance(audit_raw, Mapping):
        errors.append("reproducible composite requires audit_artifacts")
        return False
    if manifest.selected_candidate_hash is None:
        errors.append("reproducible composite requires a selected candidate")
        return False
    start = len(errors)
    try:
        generation_entry = audit_raw["generation_spec"]
        overlay_entry = audit_raw["overlay_spec"]
        if not isinstance(generation_entry, Mapping) or not isinstance(
            overlay_entry, Mapping
        ):
            raise TypeError("generation_spec and overlay_spec artifacts must be objects")
        generation_path = _safe_artifact_path(
            base_dir,
            generation_entry.get("path"),
            "generation_spec audit artifact",
        )
        overlay_path = _safe_artifact_path(
            base_dir,
            overlay_entry.get("path"),
            "overlay_spec audit artifact",
        )
        candidate_path = _safe_artifact_path(
            base_dir,
            candidate_artifacts[manifest.selected_candidate_hash],
            "selected candidate artifact",
        )
        with tempfile.TemporaryDirectory() as temporary:
            rendered = Path(temporary) / "final.png"
            completed = subprocess.run(
                [
                    sys.executable,
                    str(Path(__file__).with_name("compose_editorial.py")),
                    "--image",
                    str(candidate_path),
                    "--generation-spec",
                    str(generation_path),
                    "--overlay",
                    str(overlay_path),
                    "--out",
                    str(rendered),
                ],
                check=False,
                capture_output=True,
                text=True,
                timeout=30,
            )
            if completed.returncode != 0 or not rendered.is_file():
                errors.append(
                    "deterministic composite reproduction failed: "
                    + (completed.stderr.strip() or completed.stdout.strip())
                )
            elif _sha256(rendered) != manifest.final_artifact_sha256:
                errors.append("final artifact differs from reproducible deterministic composite")
    except (KeyError, OSError, TypeError, ValueError, subprocess.SubprocessError) as exc:
        errors.append("deterministic composite verification failed: %s" % exc)
    return len(errors) == start


def _validate_generation_preflight(
    receipt_raw: Any,
    runtime_policy_artifact: Any,
    capability_snapshot_artifact: Any,
    visual_spec: VisualSpec,
    spec: GenerationSpec,
    manifest: GenerationManifest,
    base_dir: Path,
    *,
    live_release: bool,
    errors: List[str],
) -> bool:
    start = len(errors)
    try:
        if not isinstance(receipt_raw, Mapping):
            raise TypeError("preflight_receipt must be an object")
        receipt = GenerationPreflightReceipt.from_dict(receipt_raw)
        if receipt.digest() != manifest.preflight_receipt_sha256:
            errors.append("manifest preflight_receipt_sha256 mismatch")
        if receipt.execution_mode != manifest.execution_mode:
            errors.append("preflight receipt execution_mode mismatch")
        if live_release and PLACEHOLDER_RE.search(receipt.run_id):
            errors.append("live preflight receipt run_id is mock evidence")
        occupied = set(manifest.request_ids)
        occupied.add(spec.model_entity_audit.run_id)
        occupied.update(
            asset.entity_audit.run_id for asset in spec.reference_assets
        )
        if receipt.run_id in occupied:
            errors.append(
                "preflight run_id must be independent from audits and generation requests"
            )
        if not isinstance(runtime_policy_artifact, Mapping):
            raise TypeError("preflight_runtime_policy_artifact must be an object")
        runtime_digest = runtime_policy_artifact.get("sha256")
        if not isinstance(runtime_digest, str):
            raise ValueError("preflight runtime policy sha256 is missing")
        runtime_policy = _load_verified_json_artifact(
            runtime_policy_artifact,
            base_dir,
            "preflight runtime policy artifact",
            errors,
        )
        if runtime_policy is not None:
            try:
                errors.extend(
                    validate_runtime_policy_values(
                        runtime_policy,
                        visual_spec,
                        generation_spec=spec,
                        execution_mode=manifest.execution_mode,
                    )
                )
            except TypeError as exc:
                errors.append("preflight runtime policy is invalid: %s" % exc)
        if not isinstance(capability_snapshot_artifact, Mapping):
            raise TypeError(
                "preflight_capability_snapshot_artifact must be an object"
            )
        capability_digest = capability_snapshot_artifact.get("sha256")
        if not isinstance(capability_digest, str):
            raise ValueError("preflight capability snapshot sha256 is missing")
        capability_snapshot = _load_verified_json_artifact(
            capability_snapshot_artifact,
            base_dir,
            "preflight capability snapshot artifact",
            errors,
        )
        if capability_snapshot is not None:
            try:
                errors.extend(
                    validate_capability_snapshot_values(
                        capability_snapshot,
                        spec,
                    )
                )
                if isinstance(capability_snapshot, Mapping):
                    if capability_snapshot.get("model") != dict(manifest.model):
                        errors.append(
                            "preflight capability model differs from GenerationManifest"
                        )
                    if capability_snapshot.get("capability_resolution") != dict(
                        manifest.capability_resolution
                    ):
                        errors.append(
                            "preflight capabilities differ from GenerationManifest"
                        )
            except (TypeError, ValueError) as exc:
                errors.append(
                    "preflight capability snapshot is invalid: %s" % exc
                )
        source_digest = manifest.source_payload_sha256
        receipt.validate_against(
            visual_spec,
            spec,
            source_payload_sha256=source_digest,
            runtime_policy_sha256=runtime_digest,
            capability_snapshot_sha256=capability_digest,
        )
    except (KeyError, TypeError, ValueError) as exc:
        errors.append("generation preflight validation failed: %s" % exc)
    return len(errors) == start


def _validate_generation_chronology(
    receipt_raw: Any,
    audit_raw: Any,
    spec: GenerationSpec,
    manifest: GenerationManifest,
    base_dir: Path,
    errors: List[str],
) -> bool:
    """Bind preflight, model-facing audit, and provider requests in that order."""

    start = len(errors)
    try:
        if not isinstance(receipt_raw, Mapping):
            raise TypeError("preflight_receipt must be an object")
        receipt = GenerationPreflightReceipt.from_dict(receipt_raw)
        if receipt.version != "1.1":
            raise ValueError("live chronology requires preflight receipt version 1.1")
        preflight_time = _parse_rfc3339(
            receipt.issued_at,
            "preflight receipt issued_at",
        )
        audit_time = _parse_rfc3339(
            spec.model_entity_audit.issued_at,
            "model entity audit issued_at",
        )
        if audit_time < preflight_time:
            errors.append("model entity audit predates the preflight receipt")

        if not isinstance(audit_raw, Mapping):
            raise TypeError("live chronology requires audit_artifacts")
        provider_entry = audit_raw.get("provider_metadata")
        provider = _load_verified_json_artifact(
            provider_entry,
            base_dir,
            "provider metadata chronology artifact",
            errors,
        )
        if provider is None:
            return False
        expected_receipt_map = {
            request_id: receipt.digest() for request_id in manifest.request_ids
        }
        if provider.get("preflight_receipt_sha256") != receipt.digest():
            errors.append(
                "provider_metadata preflight_receipt_sha256 differs from receipt"
            )
        if provider.get("request_preflight_receipt_sha256") != expected_receipt_map:
            errors.append(
                "provider_metadata request receipt bindings differ from preflight"
            )
        if dict(manifest.request_preflight_receipt_sha256) != expected_receipt_map:
            errors.append(
                "GenerationManifest request receipt bindings differ from preflight"
            )
        if provider.get("model") != dict(manifest.model):
            errors.append("provider_metadata model differs from GenerationManifest")
        if provider.get("request_ids") != list(manifest.request_ids):
            errors.append("provider_metadata request_ids differ from GenerationManifest")
        if provider.get("candidate_hashes") != list(manifest.candidate_hashes):
            errors.append(
                "provider_metadata candidate_hashes differ from GenerationManifest"
            )
        if provider.get("prompt_sha256") != manifest.prompt_sha256:
            errors.append("provider_metadata prompt_sha256 differs from GenerationManifest")
        if provider.get("latency_ms") != manifest.latency_ms:
            errors.append("provider_metadata latency_ms differs from GenerationManifest")

        started = provider.get("request_started_at_by_id")
        if not isinstance(started, Mapping) or set(started) != set(
            manifest.request_ids
        ):
            errors.append(
                "provider_metadata request_started_at_by_id must cover requests exactly"
            )
        else:
            for request_id in manifest.request_ids:
                request_time = _parse_rfc3339(
                    started[request_id],
                    "provider request %s started_at" % request_id,
                )
                if request_time < audit_time:
                    errors.append(
                        "provider request %s predates the model entity audit"
                        % request_id
                    )
    except (KeyError, TypeError, ValueError) as exc:
        errors.append(str(exc))
    return len(errors) == start


def _validate_trusted_release_attestation(
    *,
    bundle_path: Optional[Path],
    bundle_snapshot: Optional[bytes],
    bundle_snapshot_sha256: Optional[str],
    base_dir: Path,
    attestation_path: Any,
    trusted_public_key: Any,
    repository_root: Any,
    expected_attestor_id: Any,
    expected_audience: Any,
    expected_release_id: Any,
    expected_nonce: Any,
    expected_signing_key_spki_sha256: Any,
    openssl: str,
    errors: List[str],
) -> Dict[str, Any]:
    """Verify the detached trust anchor required by every live bundle."""

    missing: List[str] = []
    if bundle_path is None:
        missing.append("path-based bundle input")
    if bundle_snapshot is None or bundle_snapshot_sha256 is None:
        missing.append("read-once bundle snapshot")
    for label, value in (
        ("release attestation", attestation_path),
        ("trusted public key", trusted_public_key),
        ("repository root", repository_root),
        ("expected attestor id", expected_attestor_id),
        ("expected audience", expected_audience),
        ("expected release id", expected_release_id),
        ("expected nonce", expected_nonce),
    ):
        if value is None or (isinstance(value, str) and not value.strip()):
            missing.append(label)
    if not isinstance(openssl, str) or not openssl.strip():
        missing.append("OpenSSL executable")
    if missing:
        message = "live release requires " + ", ".join(missing)
        errors.append(message)
        return {"status": "missing", "missing_inputs": missing}

    try:
        verified = verify_attestation(
            bundle_path,
            Path(attestation_path),
            base_dir=base_dir,
            repository_root=Path(repository_root),
            trusted_public_key=Path(trusted_public_key),
            expected_attestor_id=str(expected_attestor_id),
            expected_audience=str(expected_audience),
            expected_release_id=str(expected_release_id),
            expected_nonce=str(expected_nonce),
            openssl=openssl,
            bundle_snapshot=bundle_snapshot,
            expected_signing_key_spki_sha256=(
                str(expected_signing_key_spki_sha256)
                if expected_signing_key_spki_sha256 is not None
                else None
            ),
        )
    except (AttestationError, OSError, TypeError, ValueError) as exc:
        message = "trusted release attestation failed: %s" % exc
        errors.append(message)
        return {"status": "failed", "error": str(exc)}

    if verified.bundle_file_sha256 != bundle_snapshot_sha256:
        message = (
            "trusted release attestation failed: verified bundle digest differs "
            "from the validator read-once snapshot"
        )
        errors.append(message)
        return {"status": "failed", "error": message}

    return {
        "status": "verified",
        "attestor_id": verified.attestor_id,
        "audience": verified.audience,
        "release_id": verified.release_id,
        "nonce": verified.nonce,
        "issued_at": verified.issued_at,
        "signing_key_spki_sha256": verified.signing_key_spki_sha256,
        "statement_sha256": verified.statement_sha256,
        "bundle_file_sha256": verified.bundle_file_sha256,
    }


def validate_generated_visual(
    bundle_source: Any,
    *,
    base_dir: Any = None,
    require_live: bool = False,
    require_verified_credentials: bool = False,
    mobile_preview_dir: Any = None,
    release_attestation_path: Any = None,
    trusted_public_key: Any = None,
    repository_root: Any = None,
    expected_attestor_id: Any = None,
    expected_attestation_audience: Any = None,
    expected_release_id: Any = None,
    expected_attestation_nonce: Any = None,
    expected_signing_key_spki_sha256: Any = None,
    openssl: str = "openssl",
) -> Dict[str, Any]:
    """Validate one generation bundle without performing any model call."""

    checks: Dict[str, bool] = {}
    errors: List[str] = []
    warnings: List[str] = []
    candidate_results: List[Dict[str, Any]] = []
    mobile_results: Dict[str, Any] = {}
    release_tier: Any = None
    manifest_outcome: Any = None
    live_release = False
    evidence_release = False
    legacy_attested_capability: Any = None
    attestation_summary: Dict[str, Any] = {
        "status": "not_applicable",
        "reason": "fixture and non-live validation do not require release attestation",
    }
    try:
        raw, bundle_path, bundle_snapshot, bundle_snapshot_sha256 = _load_mapping(
            bundle_source,
            "generation bundle",
        )
        root = (
            Path(base_dir)
            if base_dir is not None
            else bundle_path.parent
            if bundle_path is not None
            else Path.cwd()
        )
        preview_dir = Path(mobile_preview_dir) if mobile_preview_dir is not None else None
        checks["bundle_schema"] = raw.get("schema_version") == BUNDLE_VERSION
        if not checks["bundle_schema"]:
            errors.append("unsupported generation bundle schema_version")
        release_tier = raw.get("release_tier")
        checks["release_tier"] = release_tier in ("fixture", "live")
        if not checks["release_tier"]:
            errors.append("release_tier must be fixture or live")
        live_release = release_tier == "live"
        evidence_release = live_release
        if live_release:
            attestation_summary = _validate_trusted_release_attestation(
                bundle_path=bundle_path,
                bundle_snapshot=bundle_snapshot,
                bundle_snapshot_sha256=bundle_snapshot_sha256,
                base_dir=root,
                attestation_path=release_attestation_path,
                trusted_public_key=trusted_public_key,
                repository_root=repository_root,
                expected_attestor_id=expected_attestor_id,
                expected_audience=expected_attestation_audience,
                expected_release_id=expected_release_id,
                expected_nonce=expected_attestation_nonce,
                expected_signing_key_spki_sha256=(
                    expected_signing_key_spki_sha256
                ),
                openssl=openssl,
                errors=errors,
            )
            checks["trusted_release_attestation"] = (
                attestation_summary.get("status") == "verified"
            )
            if checks["trusted_release_attestation"]:
                legacy_attested_capability = _ATTESTED_LEGACY_READ_CAPABILITY
        else:
            checks["trusted_release_attestation"] = True

        visual_raw = raw.get("visual_spec")
        spec_raw = raw.get("generation_spec")
        manifest_raw = raw.get("generation_manifest")
        if not isinstance(visual_raw, Mapping):
            raise TypeError("visual_spec must be an object")
        if not isinstance(spec_raw, Mapping):
            raise TypeError("generation_spec must be an object")
        if not isinstance(manifest_raw, Mapping):
            raise TypeError("generation_manifest must be an object")
        visual_spec = VisualSpec.from_dict(
            visual_raw,
            allow_legacy_untyped_v2=(
                legacy_attested_capability
                is _ATTESTED_LEGACY_READ_CAPABILITY
            ),
        )
        if visual_spec._allow_legacy_untyped_v2:
            warnings.append(
                "historical untyped VisualSpec 2.0 compatibility is active; "
                "new compilation must emit typed evidence"
            )
        spec = GenerationSpec.from_dict(spec_raw)
        manifest = GenerationManifest.from_dict(manifest_raw)
        manifest_outcome = manifest.outcome
        spec.validate_against_visual_spec(visual_spec)
        manifest.validate_against(spec)
        checks["contract_compilation"] = True

        entity_audit_errors = _model_entity_audit_provenance_errors(
            spec,
            manifest,
            live_release=evidence_release,
            final_artifact=raw.get("final_artifact"),
        )
        checks["model_entity_audit_provenance"] = not entity_audit_errors
        errors.extend(entity_audit_errors)

        source_errors: List[str] = []
        _validate_source_payload(
            raw.get("source_payload_artifact"),
            visual_spec,
            spec,
            root,
            source_errors,
        )
        checks["source_payload_truth"] = not source_errors
        errors.extend(source_errors)
        source_artifact = raw.get("source_payload_artifact")
        if (
            not isinstance(source_artifact, Mapping)
            or source_artifact.get("sha256") != manifest.source_payload_sha256
        ):
            errors.append("manifest source_payload_sha256 mismatch")
            checks["source_payload_truth"] = False

        preflight_errors: List[str] = []
        _validate_generation_preflight(
            raw.get("preflight_receipt"),
            raw.get("preflight_runtime_policy_artifact"),
            raw.get("preflight_capability_snapshot_artifact"),
            visual_spec,
            spec,
            manifest,
            root,
            live_release=evidence_release,
            errors=preflight_errors,
        )
        checks["generation_preflight"] = not preflight_errors
        errors.extend(preflight_errors)
        if evidence_release:
            chronology_errors: List[str] = []
            _validate_generation_chronology(
                raw.get("preflight_receipt"),
                raw.get("audit_artifacts"),
                spec,
                manifest,
                root,
                chronology_errors,
            )
            checks["generation_chronology"] = not chronology_errors
            errors.extend(chronology_errors)
        else:
            checks["generation_chronology"] = True

        facts = set(spec.truth_contract.claim_ids)
        native = set(spec.content_partition.native_text_claim_ids)
        overlay = set(spec.content_partition.deterministic_overlay_claim_ids)
        allowed_shared = set(spec.content_partition.allowed_shared_claim_ids)
        checks["claim_sources"] = all(
            claim.source_paths for claim in spec.truth_contract.claims
        )
        checks["content_partition"] = (
            native | overlay == facts and native & overlay == allowed_shared
        )
        if not checks["content_partition"]:
            errors.append("content partition does not assign factual claims exactly")
        prompt_text = "%s\n%s" % (
            spec.compiled_provider_prompt(),
            spec.compiled_provider_negative_prompt(),
        )
        leaked_claims = [
            claim.id
            for claim in spec.truth_contract.claims
            if claim.text in prompt_text
        ]
        leaked_numeric_claims = _numeric_claim_prompt_leaks(spec, prompt_text)
        checks["generated_layer_has_no_exact_claims"] = not (
            leaked_claims or leaked_numeric_claims
        )
        if leaked_claims:
            errors.append(
                "generation prompts contain exact claim text: "
                + ", ".join(leaked_claims)
            )
        if leaked_numeric_claims:
            errors.append(
                "generation prompts contain exact numeric claim literals: "
                + ", ".join(leaked_numeric_claims)
            )

        prompt_errors: List[str] = []
        _validate_candidate_prompts(
            raw.get("candidate_prompt_artifacts"),
            spec,
            manifest,
            root,
            prompt_errors,
        )
        checks["candidate_prompt_provenance"] = not prompt_errors
        errors.extend(prompt_errors)

        artifacts = raw.get("candidate_artifacts")
        if not isinstance(artifacts, Mapping):
            raise TypeError("candidate_artifacts must be an object keyed by hash")
        checks["candidate_hash_coverage"] = set(artifacts) == set(
            manifest.candidate_hashes
        )
        if not checks["candidate_hash_coverage"]:
            errors.append("candidate_artifacts must cover manifest candidates exactly")
        artifact_states: Dict[str, Dict[str, Any]] = {}
        for digest in manifest.candidate_hashes:
            local_errors: List[str] = []
            path = None
            if digest in artifacts:
                path = _verify_artifact(
                    root,
                    artifacts[digest],
                    digest,
                    "candidate artifact %s" % digest[:12],
                    local_errors,
                )
            if path is not None:
                state = _inspect_visual_artifact(
                    path,
                    expected_motion=spec.is_motion,
                    aspect_ratio=spec.aspect_ratio,
                )
                local_errors.extend(state["errors"])
                if spec.is_motion and state.get("format") != "GIF":
                    local_errors.append(
                        "live generated motion currently supports audited GIF only; "
                        "MP4 requires dedicated motion release gates"
                    )
            else:
                state = {"kind": "unknown", "errors": []}
            state = dict(state)
            state["errors"] = local_errors
            state["path"] = str(path) if path is not None else None
            artifact_states[digest] = state
        checks["candidate_media_valid"] = all(
            not state["errors"] for state in artifact_states.values()
        )
        if not checks["candidate_media_valid"]:
            errors.append("one or more candidate artifacts failed media validation")
            errors.extend(
                "candidate %s: %s" % (digest[:12], message)
                for digest, state in artifact_states.items()
                for message in state["errors"]
            )

        if evidence_release:
            credential_errors: List[str] = []
            credentials_verified = _validate_content_credentials(
                raw.get("content_credentials"),
                manifest,
                artifacts,
                root,
                credential_errors,
                warnings,
                require_verified=require_verified_credentials,
            )
            checks["content_credentials"] = credentials_verified
            errors.extend(credential_errors)
        else:
            checks["content_credentials"] = False

        references = raw.get("reference_artifacts", {})
        if not isinstance(references, Mapping):
            raise TypeError("reference_artifacts must be an object keyed by hash")
        checks["reference_hash_coverage"] = set(references) == set(
            manifest.reference_hashes
        )
        if not checks["reference_hash_coverage"]:
            errors.append("reference_artifacts must cover reference_hashes exactly")
        for digest in manifest.reference_hashes:
            if digest in references:
                reference_path = _verify_artifact(
                    root,
                    references[digest],
                    digest,
                    "reference artifact %s" % digest[:12],
                    errors,
                )
                if reference_path is not None:
                    errors.extend(
                        "reference artifact %s: %s" % (digest[:12], message)
                        for message in _reference_image_errors(reference_path)
                    )

        candidate_results = [
            _candidate_report_state(
                digest,
                spec,
                manifest,
                live_release=evidence_release,
                artifact_state=artifact_states[digest],
            )
            for digest in manifest.candidate_hashes
        ]
        structural_report_errors = [
            "%s: %s" % (result["candidate_hash"][:12], error)
            for result in candidate_results
            for error in result["errors"]
            if error not in artifact_states[result["candidate_hash"]]["errors"]
        ]
        checks["review_reports_complete"] = not structural_report_errors
        errors.extend(structural_report_errors)

        caption_errors: List[str] = []
        _validate_native_caption(
            raw.get("native_caption"),
            spec,
            root,
            caption_errors,
        )
        checks["native_caption"] = not caption_errors
        errors.extend(caption_errors)

        if evidence_release:
            strategy_errors: List[str] = []
            _validate_strategy_fallback_artifacts(
                raw.get("strategy_fallback_artifacts"),
                visual_spec,
                spec,
                raw.get("source_payload_artifact"),
                root,
                strategy_errors,
                warnings,
                _legacy_attested_capability=legacy_attested_capability,
            )
            checks["strategy_fallback_artifacts"] = not strategy_errors
            errors.extend(strategy_errors)
        else:
            checks["strategy_fallback_artifacts"] = True

        fallback_errors: List[str] = []
        fallback_state = _validate_fallback(
            raw.get("fallback"),
            spec,
            root,
            fallback_errors,
        )
        checks["fail_closed_fallback"] = not fallback_errors
        errors.extend(fallback_errors)

        final = raw.get("final_artifact")
        if not isinstance(final, Mapping):
            raise TypeError("final_artifact must be an object")
        checks["final_artifact_hash"] = (
            final.get("sha256") == manifest.final_artifact_sha256
        )
        if not checks["final_artifact_hash"]:
            errors.append("final_artifact sha256 differs from manifest")
            final_path = None
        else:
            final_path = _verify_artifact(
                root,
                final.get("path"),
                manifest.final_artifact_sha256,
                "final artifact",
                errors,
            )

        if manifest.outcome == "selected":
            selected = next(
                result
                for result in candidate_results
                if result["candidate_hash"] == manifest.selected_candidate_hash
            )
            checks["selected_candidate_passes_threshold"] = bool(selected["passed"])
            if not selected["passed"]:
                errors.append("selected candidate failed hard or fixed threshold gates")
            checks["selected_candidate_standalone_release_eligible"] = bool(
                selected["standalone_release_eligible"]
            )
            checks["selected_candidate_release_eligible"] = bool(
                selected["standalone_release_eligible"]
            )
            overlay_errors: List[str] = []
            _validate_overlay(
                final,
                spec,
                manifest,
                live_release=evidence_release,
                errors=overlay_errors,
            )
            checks["deterministic_overlay_authorized"] = not overlay_errors
            errors.extend(overlay_errors)
            if final_path is not None:
                final_state = _inspect_visual_artifact(
                    final_path,
                    expected_motion=spec.is_motion,
                    aspect_ratio=spec.aspect_ratio,
                )
                checks["final_media_valid"] = not final_state["errors"]
                errors.extend("final artifact: %s" % error for error in final_state["errors"])
                if evidence_release:
                    if spec.is_motion:
                        motion_errors: List[str] = []
                        _validate_generated_motion_companions(
                            raw.get("motion_companion_artifacts"),
                            final_path,
                            root,
                            motion_errors,
                        )
                        checks["final_release_visual"] = not motion_errors
                        errors.extend(
                            "final generated-motion gate: %s" % error
                            for error in motion_errors
                        )
                        mobile_results, mobile_errors = _mobile_previews(
                            final_path,
                            preview_dir,
                        )
                    elif spec.content_partition.deterministic_overlay_claim_ids:
                        final_release_report = validate_release_visual(
                            final_path,
                            allow_unverified=True,
                        )
                        checks["final_release_visual"] = bool(
                            final_release_report.get("ok")
                        )
                        if not checks["final_release_visual"]:
                            errors.extend(
                                "final release gate: %s" % error
                                for error in final_release_report.get("errors", [])
                            )
                        temporary_preview: Any
                        if preview_dir is None:
                            temporary_preview = tempfile.TemporaryDirectory()
                            release_preview_dir = Path(temporary_preview.name) / "mobile"
                        else:
                            temporary_preview = None
                            release_preview_dir = preview_dir
                        try:
                            mobile_results, mobile_errors = _release_mobile_preview_results(
                                final_path,
                                release_preview_dir,
                            )
                            if temporary_preview is not None:
                                for item in mobile_results.values():
                                    if isinstance(item, dict):
                                        item.pop("path", None)
                        finally:
                            if temporary_preview is not None:
                                temporary_preview.cleanup()
                    else:
                        # Raw editorial media is governed by the generated-media
                        # hash, blind/OCR/critic/safety, dimension, and pixel gates;
                        # deterministic-card metadata does not apply to model bytes.
                        checks["final_release_visual"] = not final_state["errors"]
                        mobile_results, mobile_errors = _mobile_previews(
                            final_path,
                            preview_dir,
                        )
                else:
                    checks["final_release_visual"] = True
                    mobile_results, mobile_errors = _mobile_previews(
                        final_path,
                        preview_dir,
                    )
                checks["mobile_previews"] = (
                    not mobile_errors and set(mobile_results) == {str(width) for width in MOBILE_WIDTHS}
                )
                errors.extend(mobile_errors)
                if evidence_release:
                    preview_artifact_errors: List[str] = []
                    _validate_mobile_preview_artifacts(
                        raw.get("mobile_preview_artifacts"),
                        mobile_results,
                        root,
                        preview_artifact_errors,
                    )
                    checks["mobile_preview_artifacts"] = not preview_artifact_errors
                    errors.extend(preview_artifact_errors)
                else:
                    checks["mobile_preview_artifacts"] = True
                if selected["required_disclosure_mitigation_ids"]:
                    disclosure_metadata_errors: List[str] = []
                    _validate_disclosure_artifact_metadata(
                        final_path,
                        spec,
                        disclosure_metadata_errors,
                    )
                    checks["disclosure_artifact_metadata"] = not disclosure_metadata_errors
                    errors.extend(disclosure_metadata_errors)
                else:
                    checks["disclosure_artifact_metadata"] = True
            else:
                checks["final_media_valid"] = False
                checks["mobile_previews"] = False
                checks["mobile_preview_artifacts"] = False
                checks["disclosure_artifact_metadata"] = False
        else:
            checks["fallback_has_no_acceptable_candidate"] = not any(
                result["passed"] for result in candidate_results
            )
            if not checks["fallback_has_no_acceptable_candidate"]:
                errors.append("fallback outcome contains an acceptable candidate")
            checks["fallback_final_hash"] = (
                fallback_state.get("sha256") == manifest.final_artifact_sha256
            )
            if not checks["fallback_final_hash"]:
                errors.append("fallback outcome final hash must match fallback artifact")
            if final_path is not None and fallback_state.get("path") is not None:
                if final_path.resolve() != fallback_state["path"].resolve():
                    errors.append("fallback outcome final path must be the fallback artifact")
            checks["mobile_previews"] = True
            checks["mobile_preview_artifacts"] = True
            checks["disclosure_artifact_metadata"] = True
            mobile_results = {"not_applicable": True, "reason": "text fallback"}

        if evidence_release:
            audit_errors: List[str] = []
            _validate_live_audit_artifacts(
                raw.get("audit_artifacts"),
                visual_spec,
                spec,
                manifest,
                final,
                root,
                audit_errors,
            )
            checks["audit_artifacts"] = not audit_errors
            errors.extend(audit_errors)
            if (
                manifest.outcome == "selected"
                and spec.content_partition.deterministic_overlay_claim_ids
            ):
                composite_errors: List[str] = []
                _validate_reproducible_composite(
                    raw.get("audit_artifacts"),
                    manifest,
                    artifacts,
                    root,
                    composite_errors,
                )
                checks["reproducible_composite"] = not composite_errors
                errors.extend(composite_errors)
            else:
                checks["reproducible_composite"] = True
        else:
            checks["audit_artifacts"] = True
            checks["reproducible_composite"] = True

        if manifest.outcome == "selected":
            required_mitigation_ids = selected[
                "required_disclosure_mitigation_ids"
            ]
            if required_mitigation_ids:
                checks["selected_candidate_release_eligible"] = bool(
                    selected["component_passed"]
                    and not selected["release_blockers"]
                    and checks.get("deterministic_overlay_authorized", False)
                    and checks.get("final_artifact_hash", False)
                    and manifest.final_artifact_sha256
                    != manifest.selected_candidate_hash
                    and checks.get("final_media_valid", False)
                    and checks.get("final_release_visual", False)
                    and checks.get("disclosure_artifact_metadata", False)
                    and checks.get("mobile_previews", False)
                    and checks.get("mobile_preview_artifacts", False)
                    and checks.get("audit_artifacts", False)
                    and checks.get("reproducible_composite", False)
                )
            if live_release and not checks["selected_candidate_release_eligible"]:
                details = list(selected["release_blockers"])
                if required_mitigation_ids:
                    details.append(
                        "disclosure_mitigation:" + ",".join(required_mitigation_ids)
                    )
                errors.append(
                    "selected candidate has unverified release evidence"
                    + (": " + ", ".join(details) if details else "")
                )

        checks["rejections_are_explained"] = all(
            digest in manifest.rejection_reasons
            and bool(manifest.rejection_reasons[digest])
            for digest in (
                manifest.candidate_hashes
                if manifest.outcome == "fallback"
                else tuple(
                    item
                    for item in manifest.candidate_hashes
                    if item != manifest.selected_candidate_hash
                )
            )
        )
        if not checks["rejections_are_explained"]:
            errors.append("every rejected candidate needs a rejection reason")

        model_values = " ".join(str(value) for value in manifest.model.values())
        request_values = " ".join(manifest.request_ids)
        checks["live_evidence"] = (
            live_release
            and manifest.execution_mode == "live"
            and not PLACEHOLDER_RE.search(model_values)
            and not PLACEHOLDER_RE.search(request_values)
            and not structural_report_errors
            and checks["model_entity_audit_provenance"]
            and checks["generation_preflight"]
            and checks["trusted_release_attestation"]
            and (
                manifest.outcome != "selected"
                or checks.get("selected_candidate_release_eligible", False)
            )
            and checks["candidate_prompt_provenance"]
            and (
                not require_verified_credentials
                or checks["content_credentials"]
            )
            and checks["audit_artifacts"]
            and checks["reproducible_composite"]
            and checks["strategy_fallback_artifacts"]
            and checks["mobile_preview_artifacts"]
        )
        if live_release and not checks["live_evidence"]:
            errors.append("mock, placeholder, or incomplete evidence cannot pass live release")
        if require_verified_credentials and not checks["content_credentials"]:
            errors.append("verified content credentials are required by validator policy")
        if release_tier == "fixture":
            warnings.append("fixture validation is not real-model or live release evidence")
        if require_live and not live_release:
            errors.append("--require-live rejects fixture bundles")
        expected_carrier = Modality.VIDEO if spec.is_motion else Modality.IMAGE
        checks["carrier_matches_generation"] = (
            visual_spec.selected_modality is expected_carrier
        )
        if not checks["carrier_matches_generation"]:
            errors.append("VisualSpec carrier conflicts with GenerationSpec")
    except (KeyError, TypeError, ValueError, OSError, json.JSONDecodeError) as exc:
        checks.setdefault("contract_compilation", False)
        errors.append("invalid generation bundle: %s" % exc)

    release_ready = bool(live_release and not errors and checks.get("live_evidence"))
    return {
        "ok": not errors,
        "release_ready": release_ready,
        "release_tier": release_tier,
        "outcome": manifest_outcome,
        "checks": checks,
        "release_attestation": attestation_summary,
        "errors": errors,
        "warnings": warnings,
        "candidate_results": candidate_results,
        "mobile_previews": mobile_results,
    }


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Validate a TG Watch GenerationSpec/GenerationManifest bundle."
    )
    parser.add_argument("bundle", type=Path)
    parser.add_argument("--base-dir", type=Path)
    parser.add_argument("--require-live", action="store_true")
    parser.add_argument(
        "--release-attestation",
        type=Path,
        help="detached signed attestation required for every live bundle",
    )
    parser.add_argument(
        "--trusted-public-key",
        type=Path,
        help="trusted RSA public key supplied outside the repository",
    )
    parser.add_argument(
        "--repository-root",
        type=Path,
        help="repository root used to enforce an external trust anchor",
    )
    parser.add_argument("--expected-attestor-id")
    parser.add_argument("--expected-attestation-audience")
    parser.add_argument("--expected-release-id")
    parser.add_argument(
        "--expected-attestation-nonce",
        help="externally supplied 32-byte base64url release nonce",
    )
    parser.add_argument(
        "--expected-signing-key-spki-sha256",
        help="optional externally pinned lowercase SHA-256 of the trusted RSA SPKI",
    )
    parser.add_argument(
        "--openssl",
        default="openssl",
        help="OpenSSL executable used for release-attestation verification",
    )
    parser.add_argument(
        "--require-verified-credentials",
        action="store_true",
        help="require trusted C2PA verification by a locally installed c2patool",
    )
    parser.add_argument(
        "--mobile-preview-dir",
        type=Path,
        help="write 320/375/390/430 px validation previews",
    )
    return parser


def main(argv: Optional[Sequence[str]] = None) -> int:
    args = build_parser().parse_args(argv)
    result = validate_generated_visual(
        args.bundle,
        base_dir=args.base_dir,
        require_live=args.require_live,
        require_verified_credentials=args.require_verified_credentials,
        mobile_preview_dir=args.mobile_preview_dir,
        release_attestation_path=args.release_attestation,
        trusted_public_key=args.trusted_public_key,
        repository_root=args.repository_root,
        expected_attestor_id=args.expected_attestor_id,
        expected_attestation_audience=args.expected_attestation_audience,
        expected_release_id=args.expected_release_id,
        expected_attestation_nonce=args.expected_attestation_nonce,
        expected_signing_key_spki_sha256=(
            args.expected_signing_key_spki_sha256
        ),
        openssl=args.openssl,
    )
    json.dump(result, sys.stdout, ensure_ascii=False, indent=2, sort_keys=True)
    sys.stdout.write("\n")
    return 0 if result["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
