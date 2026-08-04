#!/usr/bin/env python3
"""Render a RenderSpec JSON document to a Telegram-ready PNG or GIF.

RenderSpec is intentionally small and domain-neutral::

    {
      "version": "1.0",
      "kind": "anchor",
      "title": "Asset value",
      "subtitle": "Current price against two anchors",
      "theme": "light",
      "data": {...},
      "meta": {"source": "Example API", "timestamp": "2026-07-23 10:00 SGT"}
    }

The renderer also accepts a decision/render bundle shaped as
``{"visual_spec": <decision IR>, "render_spec": <RenderSpec>}``. In bundle
mode, the selected modality, known grammar mapping, and evidence bindings are
checked before pixels are generated.

Supported kinds are implemented by sibling modules:
anchor/value-band, threshold/bullet, comparison/ranking, trend, timeline,
route/radius, and sequence (animated GIF).
"""
from __future__ import annotations

import argparse
import copy
import hashlib
import json
import math
import re
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Any, Dict, Iterable, Mapping, Optional, Sequence, Tuple

from PIL import Image, ImageDraw, ImageFont, PngImagePlugin

try:
    import layout as L
except ImportError:  # pragma: no cover - package-style import
    from . import layout as L

try:
    from jsonpath_utils import jsonpath_ancestry_overlaps, parse_jsonpath
except ImportError:  # pragma: no cover - package-style import
    from .jsonpath_utils import jsonpath_ancestry_overlaps, parse_jsonpath

try:
    from visual_spec import (
        evidence_path_is_display_authorized,
        normalize_visible_semantic_text,
    )
except ImportError:  # pragma: no cover - package-style import
    from .visual_spec import (  # type: ignore
        evidence_path_is_display_authorized,
        normalize_visible_semantic_text,
    )

RGB = Tuple[int, int, int]
BBox = Tuple[int, int, int, int]

KIND_ALIASES = {
    "value-band": "anchor",
    "value_band": "anchor",
    "bullet": "threshold",
    "static-route": "route",
    "static_route": "route",
    "radius-map": "radius",
    "radius_map": "radius",
    "animation": "sequence",
}
CHART_KINDS = {
    "hero",
    "anchor",
    "threshold",
    "comparison",
    "ranking",
    "trend",
    "timeline",
    "composition",
    "uncertainty",
    "network",
}
MAP_KINDS = {"route", "radius", "point"}
MOTION_KINDS = {"sequence"}
SUPPORTED_KINDS = CHART_KINDS | MAP_KINDS | MOTION_KINDS
_LEGACY_COMPAT_SENTINEL = object()
_ATTESTED_LEGACY_READ_CAPABILITY = object()
_VALIDATED_RENDER_SPEC_SENTINEL = object()

# Source-space typography gates for 1200px Telegram assets. At the common
# 390px mobile display width these remain legible instead of collapsing into
# 4–7px text. Renderers may go larger, never smaller for user-facing content.
MIN_TITLE_FONT = 48
MIN_BODY_FONT = 34
MIN_METADATA_FONT = 36


class RenderSpecError(ValueError):
    """Raised when a RenderSpec cannot be rendered faithfully."""


def _public_render_spec(spec: Mapping[str, Any]) -> Dict[str, Any]:
    return {str(key): value for key, value in spec.items() if not str(key).startswith("_")}


def canonical_render_spec(spec: Mapping[str, Any]) -> str:
    return json.dumps(_public_render_spec(spec), ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def render_spec_digest(spec: Mapping[str, Any]) -> str:
    return hashlib.sha256(canonical_render_spec(spec).encode("utf-8")).hexdigest()


def decision_spec_digest(spec: Mapping[str, Any]) -> str:
    return hashlib.sha256(
        json.dumps(spec, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8")
    ).hexdigest()


def _validated_bundle_integrity_digest(spec: Mapping[str, Any]) -> str:
    """Bind the in-process validation capability to every contract-bearing byte."""

    payload = {
        "render_spec": _public_render_spec(spec),
        "visual_spec": spec.get("_visual_spec"),
        "decision_grammar": spec.get("_decision_grammar"),
        "source_binding_status": spec.get("_source_binding_status"),
        "source_binding_warning": spec.get("_source_binding_warning"),
        "legacy_compat_active": (
            spec.get("_legacy_compat_token") is _LEGACY_COMPAT_SENTINEL
        ),
    }
    encoded = json.dumps(
        payload,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
    ).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


def _wide_script_character(char: str) -> bool:
    code = ord(char)
    return (
        0x1100 <= code <= 0x11FF  # Hangul Jamo
        or 0x3130 <= code <= 0x318F  # Hangul compatibility Jamo
        or 0xAC00 <= code <= 0xD7AF  # Hangul syllables
        or 0x3000 <= code <= 0x30FF  # CJK punctuation, Hiragana, Katakana
        or 0x3400 <= code <= 0x4DBF  # CJK Extension A
        or 0x4E00 <= code <= 0x9FFF  # CJK Unified Ideographs
        or 0x20000 <= code <= 0x2EBEF  # CJK Extensions B–F
        or 0x30000 <= code <= 0x323AF  # CJK Extensions G–H
        or 0xFF00 <= code <= 0xFFEF  # Full-width forms
    )


def _contains_hangul(text: str) -> bool:
    return any(
        0x1100 <= ord(char) <= 0x11FF
        or 0x3130 <= ord(char) <= 0x318F
        or 0xAC00 <= ord(char) <= 0xD7AF
        for char in text
    )


def contains_cjk(value: Any) -> bool:
    if isinstance(value, str):
        return any(_wide_script_character(ch) for ch in value)
    if isinstance(value, Mapping):
        return any(contains_cjk(k) or contains_cjk(v) for k, v in value.items())
    if isinstance(value, Sequence) and not isinstance(value, (bytes, bytearray)):
        return any(contains_cjk(item) for item in value)
    return False


def cjk_sample(value: Any, limit: int = 16) -> str:
    characters = []

    def visit(item: Any) -> None:
        if len(characters) >= limit:
            return
        if isinstance(item, str):
            for char in item:
                code = ord(char)
                if _wide_script_character(char) and char not in characters:
                    characters.append(char)
                    if len(characters) >= limit:
                        return
        elif isinstance(item, Mapping):
            for key, child in item.items():
                visit(key)
                visit(child)
        elif isinstance(item, Sequence) and not isinstance(item, (bytes, bytearray)):
            for child in item:
                visit(child)

    visit(value)
    return "".join(characters)


def resolve_font_path(text: str, bold: bool = False) -> str:
    """Return the concrete font used for metadata and CJK validation."""
    is_cjk = contains_cjk(text)
    if _contains_hangul(text):
        candidates = L._HANGUL_BOLD if bold else L._HANGUL_REGULAR
    elif is_cjk:
        candidates = L._CJK_BOLD if bold else L._CJK_REGULAR
    else:
        candidates = L._LATIN_BOLD if bold else L._LATIN_REGULAR
    for candidate in candidates:
        if Path(candidate).exists():
            try:
                ImageFont.truetype(candidate, size=20)
                return str(candidate)
            except OSError:
                continue
    return ""


def font(text: str, size: int, bold: bool = False) -> ImageFont.ImageFont:
    return L.pick_font(str(text), int(size), bool(bold))


def palette_for(spec: Mapping[str, Any]) -> L.Palette:
    theme = str(spec.get("theme", "light")).lower()
    accent = spec.get("accent")
    parsed_accent = parse_color(accent) if accent else None
    if theme == "dark":
        return L.dark_palette(parsed_accent or (96, 165, 250))
    if theme != "light":
        raise RenderSpecError("theme must be 'light' or 'dark'")
    return L.light_palette(parsed_accent or (37, 99, 235))


def parse_color(value: Any, fallback: RGB = (37, 99, 235)) -> RGB:
    if isinstance(value, (list, tuple)) and len(value) == 3:
        try:
            return tuple(max(0, min(255, int(v))) for v in value)  # type: ignore[return-value]
        except (TypeError, ValueError):
            return fallback
    if isinstance(value, str):
        raw = value.strip().lstrip("#")
        if len(raw) == 6:
            try:
                return tuple(int(raw[i : i + 2], 16) for i in (0, 2, 4))  # type: ignore[return-value]
            except ValueError:
                return fallback
    return fallback


def color_hex(color: RGB) -> str:
    return "#" + "".join(f"{max(0, min(255, int(channel))):02x}" for channel in color)


def _relative_luminance(color: RGB) -> float:
    channels = []
    for value in color:
        channel = value / 255.0
        channels.append(
            channel / 12.92
            if channel <= 0.04045
            else ((channel + 0.055) / 1.055) ** 2.4
        )
    return 0.2126 * channels[0] + 0.7152 * channels[1] + 0.0722 * channels[2]


def color_contrast(a: RGB, b: RGB) -> float:
    high, low = sorted((_relative_luminance(a), _relative_luminance(b)), reverse=True)
    return (high + 0.05) / (low + 0.05)


def accessible_foreground(background: RGB) -> RGB:
    dark = (9, 13, 20)
    light = (255, 255, 255)
    return max((dark, light), key=lambda candidate: color_contrast(background, candidate))


def readable_color(candidate: RGB, background: RGB, fallback: RGB, minimum: float = 4.5) -> RGB:
    """Keep custom text colors only when they remain readable on the supplied background."""
    if color_contrast(candidate, background) >= minimum:
        return candidate
    if color_contrast(fallback, background) >= minimum:
        return fallback
    return accessible_foreground(background)


def visible_mark_color(candidate: RGB, background: RGB, fallback: RGB) -> RGB:
    """Keep custom non-text marks only when they are distinguishable from the background."""
    if color_contrast(candidate, background) >= 3.0:
        return candidate
    if color_contrast(fallback, background) >= 3.0:
        return fallback
    return accessible_foreground(background)


def number(value: Any, field: str) -> float:
    if isinstance(value, bool):
        raise RenderSpecError(f"{field} must be numeric, not boolean")
    if isinstance(value, int):
        return value
    if not isinstance(value, (float, Decimal)):
        raise RenderSpecError(f"{field} must be a JSON number")
    result = float(value)
    if not math.isfinite(result):
        raise RenderSpecError(f"{field} must be finite")
    return result


def _validate_quantitative_render_data(spec: Mapping[str, Any]) -> None:
    """Reject non-number values before any quantitative visual is admitted."""

    kind = str(spec["kind"])
    data = spec["data"]

    def require(value: Any, path: str) -> None:
        number(value, path)

    def item_value(value: Any, path: str) -> None:
        require(value.get("value") if isinstance(value, Mapping) else value, path)

    def items(values: Any, path: str) -> None:
        if isinstance(values, list):
            for index, value in enumerate(values):
                item_value(value, "%s[%d].value" % (path, index))

    def domain() -> None:
        raw = data.get("domain")
        if isinstance(raw, (list, tuple)):
            for index, value in enumerate(raw):
                require(value, "data.domain[%d]" % index)

    def point(value: Any, path: str) -> None:
        if not isinstance(value, Mapping):
            return
        if "lat" in value and ("lon" in value or "lng" in value):
            require(value.get("lat"), path + ".lat")
            require(value.get("lon", value.get("lng")), path + ".lon")
        elif "x" in value and "y" in value:
            require(value.get("x"), path + ".x")
            require(value.get("y"), path + ".y")

    if kind == "anchor":
        require(data.get("current"), "data.current")
        raw_anchors = data.get("anchors")
        if isinstance(raw_anchors, list):
            items(raw_anchors, "data.anchors")
        elif "anchor" in data:
            item_value(data["anchor"], "data.anchor.value")
        for index, band in enumerate(data.get("bands", ())):
            if isinstance(band, Mapping):
                require(band.get("low"), "data.bands[%d].low" % index)
                require(band.get("high"), "data.bands[%d].high" % index)
        domain()
    elif kind == "threshold":
        require(data.get("value"), "data.value")
        if "threshold" in data:
            require(data["threshold"], "data.threshold")
        items(data.get("thresholds"), "data.thresholds")
        domain()
    elif kind in {"comparison", "ranking", "composition"}:
        items(data.get("items"), "data.items")
        domain()
    elif kind == "trend":
        raw_points = data.get("points")
        if isinstance(raw_points, list):
            for index, value in enumerate(raw_points):
                require(
                    value.get("value", value.get("y"))
                    if isinstance(value, Mapping)
                    else value,
                    "data.points[%d].value" % index,
                )
        if "threshold" in data:
            require(data["threshold"], "data.threshold")
        domain()
    elif kind == "uncertainty":
        item_value(data.get("estimate"), "data.estimate")
        raw_intervals = data.get("intervals")
        if isinstance(raw_intervals, list):
            for index, value in enumerate(raw_intervals):
                if isinstance(value, Mapping):
                    require(value.get("low"), "data.intervals[%d].low" % index)
                    require(value.get("high"), "data.intervals[%d].high" % index)
        else:
            if "low" in data:
                require(data["low"], "data.low")
            if "high" in data:
                require(data["high"], "data.high")
        domain()
    elif kind in {"point", "route", "radius"}:
        raw_points = data.get("points")
        if isinstance(raw_points, list):
            for index, value in enumerate(raw_points):
                point(value, "data.points[%d]" % index)
        if "point" in data:
            point(data["point"], "data.point")
        if "center" in data:
            point(data["center"], "data.center")
        if "distance" in data:
            require(data["distance"], "data.distance")
        if kind == "radius":
            require(
                data.get("radius_km", data.get("radius")),
                "data.radius_km",
            )
    elif kind == "sequence":
        if "threshold" in data:
            require(data["threshold"], "data.threshold")
        domain()


_COMMON_NUMBER_FORMAT_KEYS = {"prefix", "suffix", "unit", "decimals", "domain"}
_SCALAR_NUMBER_FORMAT_KEYS = _COMMON_NUMBER_FORMAT_KEYS - {"domain"}
_RENDER_DATA_KEYS = {
    "hero": {"value", "value_label", "context", "status", "status_color", "value_color"}
    | _SCALAR_NUMBER_FORMAT_KEYS,
    "anchor": {
        "current", "anchors", "anchor", "bands", "current_label",
        "anchor_label", "axis_label", "delta_text",
    } | _COMMON_NUMBER_FORMAT_KEYS,
    "threshold": {
        "value", "threshold", "thresholds", "status", "value_label",
        "axis_label", "value_color",
    } | _COMMON_NUMBER_FORMAT_KEYS,
    "comparison": {"items", "max_items", "compact"} | _COMMON_NUMBER_FORMAT_KEYS,
    "ranking": {"items", "max_items", "compact", "preserve_order"}
    | _COMMON_NUMBER_FORMAT_KEYS,
    "trend": {"points", "threshold", "value_label"} | _COMMON_NUMBER_FORMAT_KEYS,
    "timeline": {"events", "max_items"},
    "composition": {"items", "composition_label", "total_label"}
    | _SCALAR_NUMBER_FORMAT_KEYS,
    "uncertainty": {
        "estimate", "intervals", "low", "high", "estimate_label",
        "interval_label",
    } | _COMMON_NUMBER_FORMAT_KEYS,
    "network": {"nodes", "edges", "directed"},
    "route": {
        "points", "distance_label", "distance", "distance_unit",
        "route_color", "unit", "decimals",
    },
    "radius": {
        "center", "radius_km", "radius", "points", "radius_label",
        "radius_color",
    },
    "point": {"points", "point", "location_label"},
    "sequence": {
        "frames", "points", "max_frames", "duration_ms", "threshold",
        "start_label", "end_label",
    } | _COMMON_NUMBER_FORMAT_KEYS,
}


def _reject_unknown_object_keys(
    value: Any,
    allowed: set,
    path: str,
) -> None:
    if not isinstance(value, Mapping):
        return
    unknown = set(value) - allowed
    if unknown:
        raise RenderSpecError(
            "%s contains renderer-ignored fields: %s"
            % (path, ", ".join(sorted(str(key) for key in unknown)))
        )


def _validate_render_data_schema(spec: Mapping[str, Any]) -> None:
    """Reject hidden/ignored fields before they can launder source coverage."""

    kind = str(spec["kind"])
    data = spec["data"]
    _reject_unknown_object_keys(data, _RENDER_DATA_KEYS[kind], "RenderSpec.data")
    _reject_unknown_object_keys(spec["meta"], {"source", "timestamp"}, "RenderSpec.meta")

    def exactly_one_branch(branches: Sequence[Sequence[str]], message: str) -> None:
        selected = [branch for branch in branches if all(key in data for key in branch)]
        if len(selected) != 1:
            raise RenderSpecError(message)

    def present_aliases(value: Mapping[str, Any], aliases: Sequence[str]) -> list:
        return [alias for alias in aliases if alias in value]

    def at_most_one_alias(
        value: Mapping[str, Any], aliases: Sequence[str], path: str
    ) -> None:
        present = present_aliases(value, aliases)
        if len(present) > 1:
            raise RenderSpecError(
                "%s contains mutually exclusive aliases: %s"
                % (path, ", ".join(present))
            )

    def exactly_one_alias(
        value: Mapping[str, Any], aliases: Sequence[str], path: str
    ) -> None:
        present = present_aliases(value, aliases)
        if len(present) != 1:
            raise RenderSpecError(
                "%s requires exactly one of: %s"
                % (path, ", ".join(aliases))
            )

    def require_strings(
        value: Mapping[str, Any], fields: Sequence[str], path: str
    ) -> None:
        for field in fields:
            if field in value and not isinstance(value[field], str):
                raise RenderSpecError("%s.%s must be a JSON string" % (path, field))

    def require_visible_scalar(value: Any, path: str) -> None:
        if isinstance(value, bool) or not isinstance(value, (str, int, float)):
            raise RenderSpecError(
                "%s must be a non-null JSON string or number" % path
            )

    def validate_point_aliases(value: Any, path: str) -> None:
        if not isinstance(value, Mapping):
            return
        at_most_one_alias(value, ("label", "name"), path)
        geo_keys = {"lat", "lon", "lng"} & set(value)
        cartesian_keys = {"x", "y"} & set(value)
        if geo_keys and cartesian_keys:
            raise RenderSpecError(
                "%s cannot mix geographic lat/lon with Cartesian x/y" % path
            )
        if geo_keys:
            if "lat" not in value:
                raise RenderSpecError("%s geographic coordinates require lat" % path)
            exactly_one_alias(value, ("lon", "lng"), path)
            return
        if cartesian_keys:
            if cartesian_keys != {"x", "y"}:
                raise RenderSpecError(
                    "%s Cartesian coordinates require both x and y" % path
                )
            return
        raise RenderSpecError("%s needs exactly one coordinate system" % path)

    bool_fields = {
        "comparison": ("compact",),
        "ranking": ("compact", "preserve_order"),
        "network": ("directed",),
    }.get(kind, ())
    for field in bool_fields:
        if field in data and type(data[field]) is not bool:
            raise RenderSpecError("data.%s must be a JSON boolean" % field)
    visible_text_fields = {
        "hero": ("value_label", "context", "status"),
        "anchor": ("current_label", "anchor_label", "axis_label"),
        "threshold": ("status", "value_label", "axis_label"),
        "trend": ("value_label",),
        "composition": ("composition_label", "total_label"),
        "uncertainty": ("estimate_label", "interval_label"),
        "route": ("distance_label", "distance_unit"),
        "radius": ("radius_label",),
        "point": ("location_label",),
        "sequence": ("start_label", "end_label"),
    }.get(kind, ())
    require_strings(data, visible_text_fields, "data")
    if kind == "anchor" and "delta_text" in data:
        require_visible_scalar(data["delta_text"], "data.delta_text")
    if kind == "hero":
        if "value" not in data:
            raise RenderSpecError("hero requires data.value")
        require_visible_scalar(data["value"], "data.value")
    if "decimals" in data and (
        type(data["decimals"]) is not int or not 0 <= data["decimals"] <= 8
    ):
        raise RenderSpecError("data.decimals must be an integer from 0 to 8")
    if "domain" in data and (
        not isinstance(data["domain"], list) or len(data["domain"]) != 2
    ):
        raise RenderSpecError("data.domain must be a two-number JSON array")
    if "max_items" in data and (
        type(data["max_items"]) is not int or data["max_items"] < 1
    ):
        raise RenderSpecError("data.max_items must be a positive integer")
    if "max_frames" in data and (
        type(data["max_frames"]) is not int
        or not 3 <= data["max_frames"] <= 24
    ):
        raise RenderSpecError("data.max_frames must be an integer from 3 to 24")
    if "duration_ms" in data and (
        type(data["duration_ms"]) is not int
        or not 200 <= data["duration_ms"] <= 5000
    ):
        raise RenderSpecError("data.duration_ms must be an integer from 200 to 5000")

    if kind == "anchor":
        exactly_one_branch(
            (("anchors",), ("anchor",)),
            "anchor visual requires exactly one of data.anchors or data.anchor",
        )
        if "anchor_label" in data and (
            "anchors" in data or isinstance(data.get("anchor"), Mapping)
        ):
            raise RenderSpecError(
                "data.anchor_label is valid only with scalar data.anchor"
            )
    elif kind == "threshold":
        exactly_one_branch(
            (("thresholds",), ("threshold",)),
            "threshold visual requires exactly one of data.thresholds or data.threshold",
        )
    elif kind == "uncertainty":
        exactly_one_branch(
            (("intervals",), ("low", "high")),
            "uncertainty requires exactly one of data.intervals or data.low/data.high",
        )
        if "intervals" in data and "interval_label" in data:
            raise RenderSpecError(
                "data.interval_label is valid only with data.low/data.high"
            )
        if ("low" in data) != ("high" in data):
            raise RenderSpecError("data.low and data.high must be supplied together")
        if (
            isinstance(data.get("estimate"), Mapping)
            and "label" in data["estimate"]
            and "estimate_label" in data
        ):
            raise RenderSpecError(
                "uncertainty estimate label must use data.estimate.label or "
                "data.estimate_label, not both"
            )
    elif kind == "point":
        exactly_one_branch(
            (("points",), ("point",)),
            "point map requires exactly one of data.points or data.point",
        )
    elif kind == "sequence":
        exactly_one_branch(
            (("frames",), ("points",)),
            "sequence requires exactly one of data.frames or data.points",
        )
    elif kind == "radius":
        exactly_one_branch(
            (("radius_km",), ("radius",)),
            "radius map requires exactly one of data.radius_km or data.radius",
        )
    elif kind == "route":
        if "distance_label" in data:
            ignored = {
                "distance", "distance_unit", "unit", "decimals"
            } & set(data)
            if ignored:
                raise RenderSpecError(
                    "data.distance_label cannot be combined with renderer-ignored "
                    "distance fields: " + ", ".join(sorted(ignored))
                )
        elif "distance" not in data:
            ignored = {"distance_unit", "unit", "decimals"} & set(data)
            if ignored:
                raise RenderSpecError(
                    "route unit/decimal fields require data.distance: "
                    + ", ".join(sorted(ignored))
                )

    unit_affixes = ["prefix", "suffix", "unit"]
    if kind == "route":
        unit_affixes.append("distance_unit")
    for key in unit_affixes:
        if key in data and not isinstance(data[key], str):
            raise RenderSpecError("data.%s must be a string" % key)
    declared_affixes = [
        key
        for key in unit_affixes
        if key in data and normalize_visible_semantic_text(str(data[key]))
    ]
    if len(declared_affixes) > 1:
        raise RenderSpecError(
            "RenderSpec.data quantitative display must use one unit affix, not: %s"
            % ", ".join(declared_affixes)
        )
    if declared_affixes and kind == "hero":
        raw_value = data.get("value")
        if isinstance(raw_value, bool) or not isinstance(raw_value, (int, float)):
            raise RenderSpecError(
                "hero values with a quantitative affix must be JSON numbers"
            )
    if declared_affixes and kind == "sequence":
        raw_frames = data.get("frames", data.get("points", ()))
        if isinstance(raw_frames, list):
            for index, raw in enumerate(raw_frames):
                value = raw.get("value") if isinstance(raw, Mapping) else raw
                if value is None:
                    continue
                if isinstance(value, bool) or not isinstance(value, (int, float)):
                    raise RenderSpecError(
                        "sequence values with a quantitative affix must be JSON "
                        "numbers: data frame %d" % index
                    )

    nested: Tuple[Tuple[str, set], ...] = ()
    if kind == "anchor":
        nested = (("anchors", {"label", "value", "primary", "color"}),
                  ("bands", {"label", "low", "high", "color"}))
        if isinstance(data.get("anchor"), Mapping):
            _reject_unknown_object_keys(
                data["anchor"], {"label", "value", "primary", "color"}, "data.anchor"
            )
    elif kind == "threshold":
        nested = (("thresholds", {"label", "value", "color"}),)
    elif kind in {"comparison", "ranking"}:
        nested = (("items", {"label", "value", "note", "color"}),)
    elif kind == "trend":
        nested = (("points", {"label", "value", "x", "y", "time", "timestamp"}),)
    elif kind == "timeline":
        nested = (("events", {"label", "title", "time", "timestamp", "note", "color"}),)
    elif kind == "composition":
        nested = (("items", {"label", "value", "color"}),)
    elif kind == "uncertainty":
        nested = (("intervals", {"label", "low", "high", "color"}),)
        if isinstance(data.get("estimate"), Mapping):
            _reject_unknown_object_keys(
                data["estimate"], {"label", "value"}, "data.estimate"
            )
    elif kind == "network":
        nested = (("nodes", {"id", "label", "color"}),
                  ("edges", {"source", "target", "label"}))
    elif kind in {"point", "route", "radius"}:
        point_keys = {"lat", "lon", "lng", "x", "y", "label", "name", "color"}
        nested = (("points", point_keys),)
        for field in ("point", "center"):
            if isinstance(data.get(field), Mapping):
                _reject_unknown_object_keys(data[field], point_keys, "data." + field)
    elif kind == "sequence":
        frame_keys = {"label", "title", "note", "status", "value", "duration_ms"}
        nested = (("frames", frame_keys), ("points", frame_keys))

    for field, allowed in nested:
        values = data.get(field)
        if not isinstance(values, list):
            continue
        for index, value in enumerate(values):
            if isinstance(value, Mapping):
                _reject_unknown_object_keys(
                    value, allowed, "data.%s[%d]" % (field, index)
                )
                path = "data.%s[%d]" % (field, index)
                if kind == "anchor" and field == "anchors":
                    if "primary" in value and type(value["primary"]) is not bool:
                        raise RenderSpecError(
                            "%s.primary must be a JSON boolean" % path
                        )
                    require_strings(value, ("label",), path)
                elif kind == "anchor" and field == "bands":
                    require_strings(value, ("label",), path)
                elif kind == "threshold" and field == "thresholds":
                    require_strings(value, ("label",), path)
                elif kind in {"comparison", "ranking", "composition"}:
                    require_strings(value, ("label", "note"), path)
                elif kind == "trend" and field == "points":
                    exactly_one_alias(value, ("value", "y"), path)
                    at_most_one_alias(value, ("x", "time", "timestamp"), path)
                    require_strings(value, ("label",), path)
                    for axis_field in ("x", "time", "timestamp"):
                        if axis_field in value:
                            require_visible_scalar(
                                value[axis_field], path + "." + axis_field
                            )
                elif kind == "timeline" and field == "events":
                    at_most_one_alias(value, ("label", "title"), path)
                    at_most_one_alias(value, ("time", "timestamp"), path)
                    require_strings(value, ("label", "title", "note"), path)
                    for time_field in ("time", "timestamp"):
                        if time_field in value:
                            require_visible_scalar(
                                value[time_field], path + "." + time_field
                            )
                elif kind == "uncertainty" and field == "intervals":
                    require_strings(value, ("label",), path)
                elif kind == "network" and field == "nodes":
                    require_strings(value, ("label",), path)
                elif kind == "network" and field == "edges":
                    require_strings(value, ("label",), path)
                elif kind in {"point", "route", "radius"} and field == "points":
                    validate_point_aliases(value, path)
                    require_strings(value, ("label", "name"), path)
                elif kind == "sequence" and field in {"frames", "points"}:
                    at_most_one_alias(value, ("label", "title"), path)
                    require_strings(
                        value,
                        ("label", "title", "note", "status"),
                        path,
                    )
                    if "value" in value and value["value"] is not None:
                        require_visible_scalar(value["value"], path + ".value")
                    if "duration_ms" in value and (
                        type(value["duration_ms"]) is not int
                        or not 200 <= value["duration_ms"] <= 5000
                    ):
                        raise RenderSpecError(
                            "%s.duration_ms must be an integer from 200 to 5000"
                            % path
                        )

    if kind == "anchor" and isinstance(data.get("anchor"), Mapping):
        require_strings(data["anchor"], ("label",), "data.anchor")
        if "primary" in data["anchor"] and type(data["anchor"]["primary"]) is not bool:
            raise RenderSpecError("data.anchor.primary must be a JSON boolean")
    if kind == "uncertainty" and isinstance(data.get("estimate"), Mapping):
        require_strings(data["estimate"], ("label",), "data.estimate")
    if kind in {"point", "radius"}:
        for field in ("point", "center"):
            if isinstance(data.get(field), Mapping):
                validate_point_aliases(data[field], "data." + field)
                require_strings(
                    data[field],
                    ("label", "name"),
                    "data." + field,
                )
    if kind == "network":
        raw_nodes = data.get("nodes")
        raw_edges = data.get("edges")
        if isinstance(raw_nodes, list) and isinstance(raw_edges, list):
            pairs = {
                tuple(
                    sorted(
                        (
                            repr((type(edge.get("source")).__name__, edge.get("source"))),
                            repr((type(edge.get("target")).__name__, edge.get("target"))),
                        )
                    )
                )
                for edge in raw_edges
                if isinstance(edge, Mapping)
            }
            maximum_pairs = len(raw_nodes) * (len(raw_nodes) - 1) / 2
            density = len(pairs) / maximum_pairs if maximum_pairs else 0
            dense = len(raw_nodes) >= 6 and (
                density > 0.35 or len(raw_edges) > 18
            )
            has_edge_labels = any(
                isinstance(edge, Mapping)
                and normalize_visible_semantic_text(str(edge.get("label", "")))
                for edge in raw_edges
            )
            if has_edge_labels and (dense or len(raw_edges) > 6):
                raise RenderSpecError(
                    "network edge labels would be hidden by the selected dense/large "
                    "encoding; split or remove them explicitly"
                )


def clamp(value: float, low: float, high: float) -> float:
    return max(low, min(high, value))


def format_value(value: float, data: Mapping[str, Any], compact: bool = False) -> str:
    prefix = str(data.get("prefix", ""))
    suffix = str(data.get("suffix", data.get("unit", "")))
    compact = compact and bool(data.get("compact", False))
    if compact and abs(value) >= 1_000_000:
        body = f"{value / 1_000_000:.1f}M"
    elif compact and abs(value) >= 1_000:
        body = f"{value / 1_000:.1f}K"
    elif "decimals" in data:
        raw_decimals = data["decimals"]
        if isinstance(raw_decimals, bool):
            raise RenderSpecError("data.decimals must be an integer from 0 to 8")
        try:
            decimals = max(0, min(8, int(raw_decimals)))
        except (TypeError, ValueError) as exc:
            raise RenderSpecError("data.decimals must be an integer from 0 to 8") from exc
        body = f"{value:,.{decimals}f}"
    else:
        try:
            body = f"{Decimal(str(value)):,f}"
        except InvalidOperation as exc:
            raise RenderSpecError("display value must be finite numeric data") from exc
    spacer = " " if suffix and not suffix.startswith(("%", "x", "°")) else ""
    return f"{prefix}{body}{spacer}{suffix}".strip()


def normalize_kind(spec: Mapping[str, Any]) -> str:
    raw = str(spec.get("kind", spec.get("intent", ""))).strip().lower()
    kind = KIND_ALIASES.get(raw, raw)
    if kind not in SUPPORTED_KINDS:
        supported = ", ".join(sorted(SUPPORTED_KINDS))
        raise RenderSpecError(f"unsupported render kind {raw!r}; expected one of: {supported}")
    return kind


def normalize_render_spec(spec: Mapping[str, Any]) -> Dict[str, Any]:
    if not isinstance(spec, Mapping):
        raise RenderSpecError("RenderSpec must be a JSON object")
    allowed_top_level = {
        "version", "kind", "intent", "title", "subtitle", "theme",
        "width", "accent", "data", "meta", "source_bindings",
    }
    unknown_top_level = {
        str(key)
        for key in spec
        if key not in allowed_top_level
    }
    if unknown_top_level:
        raise RenderSpecError(
            "RenderSpec contains renderer-ignored top-level fields: "
            + ", ".join(sorted(unknown_top_level))
        )
    if "kind" in spec and "intent" in spec:
        raise RenderSpecError(
            "RenderSpec must use kind or its legacy intent alias, not both"
        )
    for field in ("title", "subtitle", "theme"):
        if field in spec and not isinstance(spec[field], str):
            raise RenderSpecError("RenderSpec.%s must be a JSON string" % field)
    normalized = dict(spec)
    normalized["version"] = str(spec.get("version", "1.0"))
    if normalized["version"] != "1.0":
        raise RenderSpecError("unsupported RenderSpec version; expected '1.0'")
    normalized["kind"] = normalize_kind(spec)
    if "kind" not in spec:
        normalized.pop("intent", None)
    normalized["title"] = str(spec.get("title", "")).strip()
    normalized["subtitle"] = str(spec.get("subtitle", "")).strip()
    normalized["theme"] = str(spec.get("theme", "light")).lower()
    if not normalize_visible_semantic_text(normalized["title"]):
        raise RenderSpecError("RenderSpec.title is required")
    if normalized["subtitle"] and not normalize_visible_semantic_text(
        normalized["subtitle"]
    ):
        raise RenderSpecError("RenderSpec.subtitle must contain visible text")
    data = spec.get("data", {})
    meta = spec.get("meta", {})
    if not isinstance(data, Mapping):
        raise RenderSpecError("RenderSpec.data must be an object")
    if not isinstance(meta, Mapping):
        raise RenderSpecError("RenderSpec.meta must be an object")
    for field in ("source", "timestamp"):
        if field in meta and not isinstance(meta[field], str):
            raise RenderSpecError("RenderSpec.meta.%s must be a JSON string" % field)
    normalized["data"] = dict(data)
    normalized["meta"] = dict(meta)
    bindings = spec.get("source_bindings")
    if bindings is not None and not isinstance(bindings, (list, Mapping)):
        raise RenderSpecError("RenderSpec.source_bindings must be an array or object")
    if bindings is not None:
        normalized["source_bindings"] = bindings
    _validate_render_data_schema(normalized)
    _validate_quantitative_render_data(normalized)
    return normalized


GRAMMAR_TO_KIND = {
    "verdict-key-values": "__text__",
    "rich-verdict-evidence-source": "__text__",
    "html-verdict-evidence-source": "__text__",
    "rich-digest": "__text__",
    "html-digest": "__text__",
    "native-location": "__text__",
    "hero-evidence-source": "__unsupported__",
    "hero-card": "hero",
    "anchor": "anchor",
    "value-anchor": "anchor",
    "value-band": "anchor",
    "anchor-ruler": "anchor",
    "discount-premium": "anchor",
    "threshold": "threshold",
    "bullet": "threshold",
    "threshold-bullet": "threshold",
    "bullet-threshold": "threshold",
    "threshold-distance": "threshold",
    "comparison": "comparison",
    "aligned-bars": "comparison",
    "dot-plot": "comparison",
    "ranking": "ranking",
    "ranked-bars": "ranking",
    "trend": "trend",
    "line": "trend",
    "annotated-line": "trend",
    "line-event": "trend",
    "stacked-composition": "composition",
    "range-band": "uncertainty",
    "node-link": "network",
    "timeline": "timeline",
    "event-timeline": "timeline",
    "point-map": "point",
    "route": "route",
    "route-map": "route",
    "distance-route": "route",
    "radius": "radius",
    "radius-map": "radius",
    "sequence": "sequence",
    "motion-sequence": "sequence",
    "sequence-replay": "sequence",
}


def _evidence_paths(decision: Mapping[str, Any]) -> set:
    evidence = decision.get("evidence")
    if not isinstance(evidence, list):
        return set()
    return {
        str(item["source_path"]).strip()
        for item in evidence
        if isinstance(item, Mapping)
        and isinstance(item.get("source_path"), str)
        and str(item["source_path"]).strip()
    }


def _evidence_records(decision: Mapping[str, Any]) -> Dict[str, Mapping[str, Any]]:
    evidence = decision.get("evidence")
    if not isinstance(evidence, list):
        return {}
    return {
        str(item["source_path"]).strip(): item
        for item in evidence
        if isinstance(item, Mapping)
        and isinstance(item.get("source_path"), str)
        and str(item["source_path"]).strip()
    }


def _evidence_values(decision: Mapping[str, Any]) -> Tuple[Dict[str, Any], set]:
    values = {}
    typed_paths = set()
    evidence = decision.get("evidence")
    if not isinstance(evidence, list):
        return values, typed_paths
    for item in evidence:
        if not isinstance(item, Mapping):
            continue
        path = item.get("source_path")
        if isinstance(path, str) and path.strip() and "value" in item:
            typed_value = item.get("source_value_json")
            values[path.strip()] = (
                json.loads(typed_value)
                if isinstance(typed_value, str)
                else item["value"]
            )
            if isinstance(typed_value, str):
                typed_paths.add(path.strip())
    return values, typed_paths


def _resolve_render_path(render_spec: Mapping[str, Any], path: str) -> Any:
    matches = list(re.finditer(r"([^\.\[\]]+)|\[(\d+)\]", path))
    if not matches or "".join(match.group(0) for match in matches).replace(".", "") != path.replace(".", ""):
        raise RenderSpecError(f"invalid source_bindings target path: {path!r}")
    current: Any = render_spec
    for match in matches:
        key, index = match.group(1), match.group(2)
        if key is not None:
            if not isinstance(current, Mapping) or key not in current:
                raise RenderSpecError(f"source_bindings target does not exist: {path!r}")
            current = current[key]
        else:
            if not isinstance(current, list) or int(index) >= len(current):
                raise RenderSpecError(f"source_bindings target does not exist: {path!r}")
            current = current[int(index)]
    return current


def _numeric_decimal(value: Any) -> Optional[Decimal]:
    if isinstance(value, bool):
        return None
    if isinstance(value, (int, float, Decimal)):
        try:
            result = Decimal(str(value))
            return result if result.is_finite() else None
        except InvalidOperation:
            return None
    if isinstance(value, str):
        try:
            result = Decimal(value.strip())
            return result if result.is_finite() else None
        except (InvalidOperation, ValueError):
            return None
    return None


def _strict_json_values_equal(rendered: Any, evidence: Any) -> bool:
    if isinstance(rendered, bool) or isinstance(evidence, bool):
        return isinstance(rendered, bool) and isinstance(evidence, bool) and rendered is evidence
    if rendered is None or evidence is None:
        return rendered is None and evidence is None
    if (
        isinstance(rendered, (int, float, Decimal))
        and not isinstance(rendered, bool)
        and isinstance(evidence, (int, float, Decimal))
        and not isinstance(evidence, bool)
    ):
        left = _numeric_decimal(rendered)
        right = _numeric_decimal(evidence)
        return left is not None and right is not None and left == right
    if isinstance(rendered, Mapping) or isinstance(evidence, Mapping):
        if not isinstance(rendered, Mapping) or not isinstance(evidence, Mapping):
            return False
        if set(rendered) != set(evidence):
            return False
        return all(
            _strict_json_values_equal(rendered[key], evidence[key])
            for key in rendered
        )
    if isinstance(rendered, (list, tuple)) or isinstance(evidence, (list, tuple)):
        if not isinstance(rendered, (list, tuple)) or not isinstance(
            evidence,
            (list, tuple),
        ):
            return False
        return len(rendered) == len(evidence) and all(
            _strict_json_values_equal(left, right)
            for left, right in zip(rendered, evidence)
        )
    return type(rendered) is type(evidence) and rendered == evidence


def _values_equal(
    rendered: Any,
    evidence: Any,
    *,
    strict_json_types: bool = False,
) -> bool:
    if strict_json_types:
        return _strict_json_values_equal(rendered, evidence)
    if isinstance(rendered, bool):
        if isinstance(evidence, bool):
            return rendered is evidence
        if isinstance(evidence, str):
            return evidence.strip().casefold() == ("true" if rendered else "false")
        return False
    if rendered is None:
        return evidence is None or (
            isinstance(evidence, str) and evidence.strip().casefold() == "null"
        )
    if isinstance(rendered, (int, float, Decimal)) and not isinstance(rendered, bool):
        rendered_number = _numeric_decimal(rendered)
        evidence_number = _numeric_decimal(evidence)
        return (
            rendered_number is not None
            and evidence_number is not None
            and rendered_number == evidence_number
        )
    if isinstance(rendered, Mapping):
        candidate = evidence
        if isinstance(evidence, str):
            try:
                candidate = json.loads(evidence)
            except json.JSONDecodeError:
                return False
        if not isinstance(candidate, Mapping) or set(rendered) != set(candidate):
            return False
        return all(
            _values_equal(rendered[key], candidate[key])
            for key in rendered
        )
    if isinstance(rendered, (list, tuple)):
        candidate = evidence
        if isinstance(evidence, str):
            try:
                candidate = json.loads(evidence)
            except json.JSONDecodeError:
                return False
        if not isinstance(candidate, (list, tuple)) or len(rendered) != len(candidate):
            return False
        return all(
            _values_equal(rendered_item, evidence_item)
            for rendered_item, evidence_item in zip(rendered, candidate)
        )
    return type(rendered) is type(evidence) and rendered == evidence


def _derived_result_equal(
    computed: Any,
    candidate: Any,
    *,
    strict_json_types: bool,
) -> bool:
    """Compare derived output, permitting only exact Decimal display strings."""

    if strict_json_types and isinstance(computed, Decimal) and isinstance(
        candidate,
        str,
    ):
        return candidate == str(computed)
    return _values_equal(
        computed,
        candidate,
        strict_json_types=strict_json_types,
    )


def _structured_input(value: Any) -> Any:
    if isinstance(value, str):
        stripped = value.strip()
        if stripped.startswith(("[", "{")):
            try:
                return json.loads(stripped)
            except json.JSONDecodeError:
                return value
    return value


def _operation_number(
    value: Any,
    operation: str,
    *,
    strict_json_types: bool = False,
) -> Decimal:
    if strict_json_types and (
        isinstance(value, bool)
        or not isinstance(value, (int, float, Decimal))
    ):
        raise RenderSpecError(
            f"derived operation {operation!r} requires JSON-number inputs"
        )
    candidate = _numeric_decimal(value)
    if candidate is None:
        raise RenderSpecError(f"derived operation {operation!r} requires numeric inputs")
    return candidate


def _is_json_number(value: Any) -> bool:
    return (
        not isinstance(value, bool)
        and isinstance(value, (int, float, Decimal))
        and _numeric_decimal(value) is not None
    )


def execute_binding_operation(
    operation: str,
    inputs: Sequence[Any],
    *,
    strict_json_types: bool = False,
) -> Any:
    """Execute the audited, deterministic derived-binding operation registry."""
    values = (
        list(inputs)
        if strict_json_types
        else [_structured_input(value) for value in inputs]
    )
    if operation == "copy":
        if len(values) != 1:
            raise RenderSpecError("copy operation requires exactly one input")
        return values[0]
    if operation == "delta":
        if len(values) != 2:
            raise RenderSpecError("delta operation requires exactly two inputs")
        return _operation_number(
            values[0], operation, strict_json_types=strict_json_types
        ) - _operation_number(
            values[1], operation, strict_json_types=strict_json_types
        )
    if operation == "ratio":
        if len(values) != 2:
            raise RenderSpecError("ratio operation requires exactly two inputs")
        denominator = _operation_number(
            values[1], operation, strict_json_types=strict_json_types
        )
        if denominator == 0:
            raise RenderSpecError("ratio operation denominator must not be zero")
        return _operation_number(
            values[0], operation, strict_json_types=strict_json_types
        ) / denominator
    if operation == "percent_delta":
        if len(values) != 2:
            raise RenderSpecError("percent_delta operation requires exactly two inputs")
        denominator = _operation_number(
            values[1], operation, strict_json_types=strict_json_types
        )
        if denominator == 0:
            raise RenderSpecError("percent_delta denominator must not be zero")
        return (
            (
                _operation_number(
                    values[0], operation, strict_json_types=strict_json_types
                )
                - denominator
            )
            / denominator
            * Decimal("100")
        )
    if operation == "format_percent_delta":
        percent = execute_binding_operation(
            "percent_delta",
            values,
            strict_json_types=strict_json_types,
        )
        rendered = f"{percent:f}"
        if "." in rendered:
            rendered = rendered.rstrip("0").rstrip(".")
        return rendered + "%"
    if operation == "sum":
        sequence = values[0] if len(values) == 1 and isinstance(values[0], list) else values
        return sum(
            (
                _operation_number(
                    value,
                    operation,
                    strict_json_types=strict_json_types,
                )
                for value in sequence
            ),
            Decimal("0"),
        )
    if operation == "zip_items":
        if (
            len(values) != 2
            or not isinstance(values[0], list)
            or not isinstance(values[1], list)
            or len(values[0]) != len(values[1])
        ):
            raise RenderSpecError("zip_items requires two equal-length arrays")
        return [
            {"label": str(label), "value": value}
            for label, value in zip(values[0], values[1])
        ]
    if operation == "object_items":
        if len(values) != 1 or not isinstance(values[0], Mapping):
            raise RenderSpecError("object_items requires one object")
        if not 2 <= len(values[0]) <= 12:
            raise RenderSpecError("object_items requires 2–12 entries")
        result = []
        for key in sorted(values[0]):
            if not isinstance(key, str) or not normalize_visible_semantic_text(key):
                raise RenderSpecError("object_items keys must be visible strings")
            value = values[0][key]
            if not _is_json_number(value):
                raise RenderSpecError("object_items values must be JSON numbers")
            result.append({"label": key, "value": value})
        return result
    if operation == "indexed_points":
        if len(values) != 1 or not isinstance(values[0], list):
            raise RenderSpecError("indexed_points requires one array")
        result = []
        for index, value in enumerate(values[0]):
            if isinstance(value, Mapping):
                point = dict(value)
                point.setdefault("label", str(index + 1))
            else:
                point = {"label": str(index + 1), "value": value}
            result.append(point)
        return result
    if operation == "sequence_frames":
        if len(values) != 1 or not isinstance(values[0], list):
            raise RenderSpecError("sequence_frames requires one array")
        result = []
        for index, value in enumerate(values[0]):
            if isinstance(value, Mapping):
                frame = dict(value)
                frame.setdefault("label", f"Step {index + 1}")
            else:
                frame = {"label": f"Step {index + 1}", "value": value}
            result.append(frame)
        return result
    if operation == "endpoint_points":
        if len(values) != 2:
            raise RenderSpecError("endpoint_points requires two endpoints")
        result = []
        for index, value in enumerate(values):
            if isinstance(value, Mapping):
                point = dict(value)
                coordinate_keys = (
                    ("lat", "lon")
                    if "lat" in point and "lon" in point
                    else ("lat", "lng")
                    if "lat" in point and "lng" in point
                    else ("x", "y")
                    if "x" in point and "y" in point
                    else ()
                )
                if not coordinate_keys or (
                    strict_json_types
                    and not all(_is_json_number(point[key]) for key in coordinate_keys)
                ):
                    raise RenderSpecError(
                        "endpoint_points point objects need JSON-number coordinates"
                    )
            elif (
                isinstance(value, (list, tuple))
                and len(value) == 2
                and all(
                    _is_json_number(coordinate)
                    if strict_json_types
                    else _numeric_decimal(coordinate) is not None
                    for coordinate in value
                )
            ):
                point = {"lat": value[0], "lon": value[1]}
            else:
                raise RenderSpecError(
                    "endpoint_points entries must be point objects or [lat, lon] pairs"
                )
            point.setdefault("label", "Origin" if index == 0 else "Destination")
            result.append(point)
        return result
    if operation == "node_objects":
        if len(values) != 1 or not isinstance(values[0], list):
            raise RenderSpecError("node_objects requires one array")
        result = []
        for index, value in enumerate(values[0]):
            if isinstance(value, Mapping):
                node = dict(value)
                node.setdefault("id", f"n{index + 1}")
                node.setdefault("label", str(node["id"]))
            else:
                if (
                    isinstance(value, bool)
                    or not isinstance(value, (str, int, float))
                    or isinstance(value, float)
                    and not math.isfinite(value)
                ):
                    raise RenderSpecError(
                        "node_objects entries must be JSON strings or numbers"
                    )
                node = {"id": value, "label": str(value)}
            result.append(node)
        return result
    if operation == "edge_objects":
        if len(values) != 1 or not isinstance(values[0], list):
            raise RenderSpecError("edge_objects requires one array")
        result = []
        for value in values[0]:
            if isinstance(value, Mapping) and "source" in value and "target" in value:
                result.append(dict(value))
            elif isinstance(value, (list, tuple)) and len(value) == 2:
                result.append({"source": value[0], "target": value[1]})
            else:
                raise RenderSpecError("edge_objects entries need source/target pairs")
        return result
    if operation == "timeline_events":
        if len(values) != 1 or not isinstance(values[0], list):
            raise RenderSpecError("timeline_events requires one array")
        result = []
        for value in values[0]:
            if isinstance(value, Mapping) and "time" in value and "label" in value:
                result.append({"time": value["time"], "label": value["label"]})
            elif isinstance(value, (list, tuple)) and len(value) == 2:
                result.append({"time": value[0], "label": value[1]})
            else:
                raise RenderSpecError("timeline_events entries need time/label pairs")
        return result
    if operation == "interval_band":
        if (
            len(values) != 1
            or not isinstance(values[0], (list, tuple))
            or len(values[0]) != 2
        ):
            raise RenderSpecError("interval_band requires one [low, high] pair")
        if strict_json_types and not all(
            _is_json_number(value) for value in values[0]
        ):
            raise RenderSpecError(
                "interval_band requires JSON-number interval endpoints"
            )
        low = _operation_number(
            values[0][0], operation, strict_json_types=strict_json_types
        )
        high = _operation_number(
            values[0][1], operation, strict_json_types=strict_json_types
        )
        if high < low:
            raise RenderSpecError("interval_band high endpoint must not be below low")
        return [
            {
                "label": "Confidence interval",
                "low": values[0][0],
                "high": values[0][1],
            }
        ]
    if operation == "before_after_items":
        if (
            len(values) != 3
            or not all(isinstance(value, list) for value in values)
            or not (len(values[0]) == len(values[1]) == len(values[2]))
        ):
            raise RenderSpecError(
                "before_after_items requires categories, previous, and current arrays"
            )
        if strict_json_types and not all(
            _is_json_number(value)
            for sequence in values[1:]
            for value in sequence
        ):
            raise RenderSpecError(
                "before_after_items values must be JSON numbers"
            )
        result = []
        for label, previous, current in zip(values[0], values[1], values[2]):
            result.append({"label": f"{label} · before", "value": previous})
            result.append({"label": f"{label} · after", "value": current})
        return result
    if operation == "format_value_unit":
        if len(values) != 2:
            raise RenderSpecError("format_value_unit requires value and unit")
        return f"{values[0]} {values[1]}".strip()
    if operation == "format_percent":
        if len(values) != 1:
            raise RenderSpecError("format_percent requires one percentage input")
        value = _operation_number(
            values[0], operation, strict_json_types=strict_json_types
        )
        rendered = f"{value:f}"
        if "." in rendered:
            rendered = rendered.rstrip("0").rstrip(".")
        return rendered + "%"
    raise RenderSpecError(f"unknown derived binding operation: {operation!r}")


def _binding_values(bindings: Any) -> list:
    if isinstance(bindings, Mapping):
        return list(bindings.values())
    return list(bindings)


_STYLE_DATA_KEYS = {
    "domain",
    "decimals",
    "max_items",
    "max_frames",
    "duration_ms",
    "compact",
}

_AUDITED_PRESENTATION_LABELS = {
    ("hero", "data.value_label"): {"CURRENT"},
    ("anchor", "data.current_label"): {"CURRENT", "PRICE", "BID"},
    ("anchor", "data.anchor_label"): {"ANCHOR", "FAIR", "ASK"},
    ("anchor", "data.axis_label"): {"Value range"},
    ("threshold", "data.value_label"): {"CURRENT VALUE"},
    ("threshold", "data.axis_label"): {"Threshold distance"},
    ("trend", "data.value_label"): {"LATEST"},
    ("composition", "data.composition_label"): {"Composition"},
    ("uncertainty", "data.estimate_label"): {"ESTIMATE"},
    ("uncertainty", "data.interval_label"): {"Range"},
    ("point", "data.location_label"): {"Location"},
    ("sequence", "data.start_label"): {"Start"},
    ("sequence", "data.end_label"): {"End"},
}


def _required_binding_paths(render_spec: Mapping[str, Any]) -> set:
    """Collect displayed factual leaves; visual/style controls are exempt."""
    required = set()
    kind = str(render_spec.get("kind", ""))

    def visit(value: Any, path: str, key: str = "") -> None:
        if key in _STYLE_DATA_KEYS or key == "color" or key.endswith("_color"):
            return
        if (
            key.endswith("_label")
            and value in _AUDITED_PRESENTATION_LABELS.get((kind, path), set())
        ):
            return
        if isinstance(value, Mapping):
            for child_key, child in value.items():
                visit(child, f"{path}.{child_key}", str(child_key))
        elif isinstance(value, list):
            for index, child in enumerate(value):
                visit(child, f"{path}[{index}]", key)
        elif value is not None and value != "":
            required.add(path)

    visit(render_spec.get("data", {}), "data")
    visit(render_spec.get("meta", {}), "meta")
    if render_spec.get("title"):
        required.add("title")
    if render_spec.get("subtitle"):
        required.add("subtitle")
    return required


def _target_covers_path(target: str, path: str) -> bool:
    return (
        path == target
        or path.startswith(target + ".")
        or path.startswith(target + "[")
    )


def _contains_json_number(value: Any) -> bool:
    if _is_json_number(value):
        return True
    if isinstance(value, Mapping):
        return any(_contains_json_number(child) for child in value.values())
    if isinstance(value, list):
        return any(_contains_json_number(child) for child in value)
    return False


def _normalize_unit(value: Any) -> str:
    if not isinstance(value, str):
        return ""
    return normalize_visible_semantic_text(value)


def _display_unit(render_spec: Mapping[str, Any], target: str) -> str:
    data = render_spec.get("data", {})
    if not isinstance(data, Mapping):
        return ""
    if target.startswith("data.distance"):
        distance_unit = _normalize_unit(data.get("distance_unit"))
        if distance_unit:
            return distance_unit
    for key in ("unit", "suffix", "prefix"):
        normalized = _normalize_unit(data.get(key))
        if normalized:
            return normalized
    return ""


def _validate_binding_units(
    render_spec: Mapping[str, Any],
    target: str,
    target_value: Any,
    records: Sequence[Mapping[str, Any]],
    operation: str,
) -> None:
    units = {
        _normalize_unit(record.get("unit"))
        for record in records
        if _normalize_unit(record.get("unit"))
    }
    if len(units) > 1:
        raise RenderSpecError(
            "source binding combines incompatible units for %r" % target
        )
    display = _display_unit(render_spec, target)
    if operation == "format_percent":
        if units != {"%"}:
            raise RenderSpecError(
                "format_percent requires evidence explicitly typed with '%'"
            )
        return
    if operation == "format_value_unit":
        if len(records) != 2 or str(records[1].get("role", "")).lower() != "unit":
            raise RenderSpecError(
                "format_value_unit requires a value and an explicit unit evidence item"
            )
        return
    if operation == "format_percent_delta":
        if len(records) != 2:
            raise RenderSpecError(
                "format_percent_delta requires current and baseline evidence"
            )
        ordered_units = [
            _normalize_unit(record.get("unit")) for record in records
        ]
        if bool(ordered_units[0]) != bool(ordered_units[1]) or (
            ordered_units[0]
            and ordered_units[0] != ordered_units[1]
        ):
            raise RenderSpecError(
                "format_percent_delta inputs must use the same source unit"
            )
        return
    if not _contains_json_number(target_value):
        return
    if operation == "percent_delta":
        if display != "%":
            raise RenderSpecError(
                "percent_delta output must use the '%' display unit"
            )
        return
    if operation == "ratio":
        if display not in {"", "x", "×"}:
            raise RenderSpecError("ratio output must be dimensionless")
        return
    if units:
        source_unit = next(iter(units))
        if not display:
            raise RenderSpecError(
                "quantitative source unit is missing from RenderSpec display"
            )
        if display != source_unit:
            raise RenderSpecError(
                "RenderSpec display unit %r conflicts with source unit %r"
                % (display, source_unit)
            )


_OPERATION_ROLE_SIGNATURES = {
    "delta": (
        ("scalar", "delta", "anchor", "threshold"),
        ("scalar", "delta", "anchor", "threshold"),
    ),
    "ratio": (
        ("scalar", "delta", "anchor", "threshold"),
        ("scalar", "delta", "anchor", "threshold"),
    ),
    "percent_delta": (("scalar",), ("anchor", "scalar", "threshold")),
    "format_percent_delta": (
        ("scalar",),
        ("anchor", "scalar", "threshold"),
    ),
    "zip_items": (("category",), ("series",)),
    "before_after_items": (("category",), ("series",), ("series",)),
    "object_items": (("series", "category"),),
    "indexed_points": (("series", "category"),),
    "sequence_frames": (("sequence", "series"),),
    "endpoint_points": (("geo_point", "geo_path"), ("geo_point", "geo_path")),
    "node_objects": (("network",),),
    "edge_objects": (("network",),),
    "timeline_events": (("sequence",),),
    "interval_band": (("uncertainty", "interval"),),
    "format_value_unit": (("scalar", "delta"), ("unit",)),
    "format_percent": (("delta",),),
}

_OPERATION_TARGETS = {
    "delta": {"data.delta_text"},
    "ratio": {"data.delta_text", "data.value"},
    "percent_delta": {"data.delta_text"},
    "format_percent_delta": {"data.delta_text"},
    "zip_items": {"data.items"},
    "before_after_items": {"data.items"},
    "object_items": {"data.items"},
    "indexed_points": {"data.points"},
    "sequence_frames": {"data.frames", "data.points"},
    "endpoint_points": {"data.points"},
    "node_objects": {"data.nodes"},
    "edge_objects": {"data.edges"},
    "timeline_events": {"data.events"},
    "interval_band": {"data.intervals"},
    "format_value_unit": {"data.delta_text", "data.distance_label"},
    "format_percent": {"data.delta_text"},
}


def _record_role(record: Mapping[str, Any]) -> str:
    return str(record.get("role", "")).strip().lower()


def _validate_operation_role_signature(
    target: str,
    operation: str,
    records: Sequence[Mapping[str, Any]],
) -> None:
    if operation == "copy":
        if len(records) != 1:
            raise RenderSpecError("copy requires exactly one evidence input")
        return
    if operation == "sum":
        roles = tuple(_record_role(record) for record in records)
        if not roles or any(role not in {"scalar", "delta", "series"} for role in roles):
            raise RenderSpecError(
                "derived operation 'sum' requires scalar|delta|series evidence"
            )
        if target not in {
            "data.value",
            "data.current",
            "data.distance",
            "data.radius",
            "data.radius_km",
        }:
            raise RenderSpecError(
                "derived operation 'sum' is incompatible with semantic target %r"
                % target
            )
        return
    signature = _OPERATION_ROLE_SIGNATURES.get(operation)
    if signature is None:
        raise RenderSpecError(
            "derived operation %r has no evidence-role signature" % operation
        )
    if target not in _OPERATION_TARGETS[operation]:
        raise RenderSpecError(
            "derived operation %r is incompatible with semantic target %r"
            % (operation, target)
        )
    roles = tuple(_record_role(record) for record in records)
    if len(roles) != len(signature) or any(
        role not in allowed for role, allowed in zip(roles, signature)
    ):
        expected = ", ".join("|".join(value) for value in signature)
        raise RenderSpecError(
            "derived operation %r requires evidence roles [%s], got [%s]"
            % (operation, expected, ", ".join(roles))
        )


def _target_expected_roles(kind: str, target: str) -> Optional[set]:
    """Return the evidence roles that may author one unambiguous semantic slot."""

    if target == "title":
        return {"category", "status"}
    if target == "subtitle":
        return {"category", "status", "uncertainty"}
    if target == "meta.source":
        return {"source"}
    if target == "meta.timestamp":
        return {"time"}
    if target in {
        "data.unit", "data.prefix", "data.suffix", "data.distance_unit"
    }:
        return {"unit"}

    if kind == "hero":
        if target == "data.value":
            return {"scalar", "status"}
        if target in {"data.value_label", "data.context"}:
            return {"category", "status"}
        if target == "data.status":
            return {"status"}
    elif kind == "anchor":
        if target == "data.current":
            return {"scalar"}
        if target == "data.anchor" or target == "data.anchors":
            return {"anchor"}
        if target == "data.anchor.value":
            return {"anchor"}
        if target == "data.anchor.label":
            return {"category"}
        if target == "data.anchor.primary":
            return {"status"}
        if re.fullmatch(r"data\.anchors\[\d+\]\.value", target):
            return {"anchor"}
        if re.fullmatch(r"data\.anchors\[\d+\]\.label", target):
            return {"category"}
        if re.fullmatch(r"data\.anchors\[\d+\]\.primary", target):
            return {"status"}
        if target == "data.bands" or re.fullmatch(
            r"data\.bands\[\d+\]\.(?:low|high)", target
        ):
            return {"anchor", "interval"}
        if re.fullmatch(r"data\.bands\[\d+\]\.label", target):
            return {"category"}
        if target == "data.delta_text":
            return {"delta"}
    elif kind == "threshold":
        if target == "data.value":
            return {"scalar"}
        if target in {"data.threshold", "data.thresholds"} or re.fullmatch(
            r"data\.thresholds\[\d+\]\.value", target
        ):
            return {"threshold"}
        if re.fullmatch(r"data\.thresholds\[\d+\]\.label", target):
            return {"category"}
        if target == "data.status":
            return {"status"}
    elif kind in {"comparison", "ranking", "composition"}:
        if target == "data.items":
            return {"category", "series"}
        if re.fullmatch(r"data\.items\[\d+\]\.label", target):
            return {"category"}
        if re.fullmatch(r"data\.items\[\d+\]\.value", target):
            return {"scalar", "delta"}
        if re.fullmatch(r"data\.items\[\d+\]\.note", target):
            return {"category", "status"}
    elif kind == "trend":
        if target == "data.points":
            return {"series"}
        if re.fullmatch(r"data\.points\[\d+\]\.(?:value|y)", target):
            return {"scalar", "series"}
        if re.fullmatch(
            r"data\.points\[\d+\]\.(?:label|x|time|timestamp)", target
        ):
            return {"category", "time"}
        if target == "data.threshold":
            return {"threshold"}
    elif kind == "timeline":
        if target == "data.events":
            return {"sequence"}
        if re.fullmatch(r"data\.events\[\d+\]\.(?:time|timestamp)", target):
            return {"time", "sequence"}
        if re.fullmatch(
            r"data\.events\[\d+\]\.(?:label|title|note)", target
        ):
            return {"category", "status", "sequence"}
    elif kind == "uncertainty":
        if target == "data.estimate" or target == "data.estimate.value":
            return {"scalar"}
        if target == "data.estimate.label":
            return {"category"}
        if target in {"data.intervals", "data.low", "data.high"} or re.fullmatch(
            r"data\.intervals\[\d+\]\.(?:low|high)", target
        ):
            return {"uncertainty", "interval"}
        if re.fullmatch(r"data\.intervals\[\d+\]\.label", target):
            return {"category"}
    elif kind == "network":
        if target in {"data.nodes", "data.edges", "data.directed"}:
            return {"network"}
        if re.fullmatch(r"data\.nodes\[\d+\]\.id", target):
            return {"network", "category"}
        if re.fullmatch(r"data\.nodes\[\d+\]\.label", target):
            return {"network", "category", "scalar"}
        if re.fullmatch(
            r"data\.edges\[\d+\]\.(?:source|target)", target
        ):
            return {"network"}
        if re.fullmatch(r"data\.edges\[\d+\]\.label", target):
            return {"network", "category"}
    elif kind in {"point", "route", "radius"}:
        if target in {"data.points", "data.point", "data.center"}:
            return {"geo_point", "geo_path", "geo_region"}
        if re.fullmatch(
            r"data\.(?:points\[\d+\]|point|center)\.(?:lat|lon|lng|x|y)",
            target,
        ):
            return {"geo_point", "geo_path", "geo_region"}
        if re.fullmatch(
            r"data\.(?:points\[\d+\]|point|center)\.(?:label|name)",
            target,
        ):
            return {"category", "status", "geo_point", "geo_path", "geo_region"}
        if target in {"data.distance", "data.distance_label"}:
            return {"scalar", "delta"}
        if target in {"data.radius", "data.radius_km"}:
            return {"scalar", "geo_region"}
    elif kind == "sequence":
        if target in {"data.frames", "data.points"}:
            return {"sequence", "series"}
        if re.fullmatch(
            r"data\.(?:frames|points)\[\d+\]\.value", target
        ):
            return {"scalar", "series"}
        if re.fullmatch(
            r"data\.(?:frames|points)\[\d+\]\.(?:label|title|note|status)",
            target,
        ):
            return {"category", "status", "sequence"}
        if target == "data.threshold":
            return {"threshold"}
    if target in {
        "data.value_label",
        "data.current_label",
        "data.anchor_label",
        "data.composition_label",
        "data.total_label",
        "data.estimate_label",
        "data.interval_label",
        "data.radius_label",
        "data.location_label",
        "data.start_label",
        "data.end_label",
    }:
        return {"category", "status"}
    if target == "data.axis_label":
        return {"category", "status", "unit"}
    return None


def _validate_role_target(
    render_spec: Mapping[str, Any],
    target: str,
    operation: str,
    record: Mapping[str, Any],
    *,
    active: bool,
) -> None:
    role = _record_role(record)
    unit_targets = {
        "data.unit", "data.prefix", "data.suffix", "data.distance_unit"
    }
    if role == "unit":
        if target not in unit_targets | {"data.axis_label"} and operation not in {
            "format_value_unit", "format_percent"
        }:
            raise RenderSpecError(
                "unit evidence is incompatible with semantic target %r" % target
            )
        return
    if role == "source" and target != "meta.source":
        raise RenderSpecError(
            "source evidence is incompatible with semantic target %r" % target
        )
    if role == "time" and not (
        target == "meta.timestamp"
        or re.fullmatch(
            r"data\.(?:events|points|frames)\[\d+\]\.(?:time|timestamp|x)",
            target,
        )
    ):
        raise RenderSpecError(
            "time evidence is incompatible with semantic target %r" % target
        )
    kind = str(render_spec.get("kind", ""))
    expected = _target_expected_roles(kind, target)
    if active and kind in SUPPORTED_KINDS and expected is None:
        raise RenderSpecError(
            "active target %r has no semantic evidence-role contract" % target
        )
    if expected is not None and role not in expected:
        raise RenderSpecError(
            "evidence role %r is incompatible with semantic target %r; expected %s"
            % (role, target, "|".join(sorted(expected)))
        )


_COMPOSITE_GROUPS = {
    "anchor": ("data.anchors", "data.bands"),
    "threshold": ("data.thresholds",),
    "comparison": ("data.items",),
    "ranking": ("data.items",),
    "composition": ("data.items",),
    "trend": ("data.points",),
    "timeline": ("data.events",),
    "uncertainty": ("data.intervals",),
    "network": ("data.nodes", "data.edges"),
    "point": ("data.points",),
    "route": ("data.points",),
    "radius": ("data.points",),
    "sequence": ("data.frames", "data.points"),
}

_COMPOSITE_PARENT_OPERATIONS = {
    "data.items": {"direct", "copy", "zip_items", "before_after_items", "object_items"},
    "data.points": {"direct", "copy", "indexed_points", "endpoint_points"},
    "data.frames": {"direct", "copy", "sequence_frames"},
    "data.events": {"direct", "copy", "timeline_events"},
    "data.intervals": {"direct", "copy", "interval_band"},
    "data.nodes": {"direct", "copy", "node_objects"},
    "data.edges": {"direct", "copy", "edge_objects"},
    "data.anchors": {"direct", "copy"},
    "data.bands": {"direct", "copy"},
    "data.thresholds": {"direct", "copy"},
}


def _binding_operation_and_sources(binding: Mapping[str, Any]) -> Tuple[str, Tuple[str, ...]]:
    direct = binding.get("source_path", binding.get("jsonpath"))
    if isinstance(direct, str):
        return "direct", (direct,)
    inputs = binding.get("inputs")
    return str(binding.get("operation", "")), tuple(inputs) if isinstance(inputs, list) else ()


def _normalized_source_leaf(source_path: str) -> str:
    tokens = parse_jsonpath(source_path)
    if not tokens or not isinstance(tokens[-1], str):
        return ""
    visible = normalize_visible_semantic_text(tokens[-1]).casefold()
    return re.sub(r"[^\w]+", "_", visible, flags=re.UNICODE).strip("_")


def _validate_ordered_operation_source_slots(
    operation: str,
    source_paths: Sequence[str],
) -> None:
    """Bind non-commutative same-role inputs to explicit source semantics."""

    if operation in {
        "delta",
        "ratio",
        "percent_delta",
        "format_percent_delta",
    }:
        if len(source_paths) != 2:
            return
        first = _normalized_source_leaf(source_paths[0])
        second = _normalized_source_leaf(source_paths[1])
        first_slots = {
            "current", "current_value", "current_values", "current_price",
            "latest", "latest_value", "latest_values", "new", "new_value",
            "new_values", "after", "after_value", "after_values", "actual",
            "actual_value", "observed", "observed_value", "estimate", "price",
            "bid", "numerator", "minuend", "value", "当前", "最新", "变更后",
        }
        second_slots = {
            "previous", "previous_value", "previous_values", "prior",
            "prior_value", "prior_values", "before", "before_value",
            "before_values", "old", "old_value", "old_values", "baseline",
            "baseline_value", "baseline_values", "anchor", "anchor_value",
            "anchor_price", "fair_anchor", "fair_anchor_price", "threshold",
            "threshold_value", "reference", "reference_value", "expected",
            "target", "denominator", "subtrahend", "先前", "之前", "变更前",
            "基准", "锚点", "阈值",
        }
        # Fail only on a known reversal. Domain/API-specific names such as
        # ``a``/``b`` remain valid because verified_result is still recomputed;
        # a generic visual skill must not require one source naming convention.
        if first in second_slots or second in first_slots:
            raise RenderSpecError(
                "%s inputs must preserve current/numerator/minuend then "
                "baseline/denominator/subtrahend semantics" % operation
            )
        return

    if operation == "endpoint_points":
        if len(source_paths) != 2:
            return
        first_tokens = parse_jsonpath(source_paths[0])
        second_tokens = parse_jsonpath(source_paths[1])
        indexed_pair = (
            bool(first_tokens)
            and bool(second_tokens)
            and first_tokens[:-1] == second_tokens[:-1]
            and first_tokens[-1] == 0
            and second_tokens[-1] == 1
        )
        first = _normalized_source_leaf(source_paths[0])
        second = _normalized_source_leaf(source_paths[1])
        origin_slots = {
            "origin", "start", "from", "source", "origin_point",
            "start_point", "from_point", "起点", "出发地",
        }
        destination_slots = {
            "destination", "end", "to", "target", "destination_point",
            "end_point", "to_point", "终点", "目的地",
        }
        reversed_indexed_pair = (
            bool(first_tokens)
            and bool(second_tokens)
            and first_tokens[:-1] == second_tokens[:-1]
            and isinstance(first_tokens[-1], int)
            and isinstance(second_tokens[-1], int)
            and first_tokens[-1] > second_tokens[-1]
        )
        if (
            not indexed_pair
            and (
                reversed_indexed_pair
                or first in destination_slots
                or second in origin_slots
            )
        ):
            raise RenderSpecError(
                "endpoint_points inputs must preserve origin/start then destination/end"
            )
        return

    if operation == "before_after_items":
        if len(source_paths) != 3:
            return
        previous = _normalized_source_leaf(source_paths[1])
        current = _normalized_source_leaf(source_paths[2])
        previous_slots = {
            "previous", "previous_values", "before", "before_values",
            "baseline", "baseline_values", "old", "old_values", "prior",
            "prior_values", "先前", "之前", "变更前",
        }
        current_slots = {
            "current", "current_values", "after", "after_values", "latest",
            "latest_values", "new", "new_values", "当前", "之后", "变更后",
        }
        if previous in current_slots or current in previous_slots:
            raise RenderSpecError(
                "before_after_items inputs must preserve previous/before then current/after"
            )
        return

def _validate_source_slot_contract(target: str, source_path: str) -> None:
    """Prevent same-role leaves from being permuted across semantic slots."""

    leaf = _normalized_source_leaf(source_path)
    coordinate_match = re.fullmatch(
        r"data\.(?:points\[\d+\]|point|center)\.(lat|lon|lng|x|y)",
        target,
    )
    if coordinate_match:
        axis = coordinate_match.group(1)
        latitude_slots = {"lat", "latitude", "纬度"}
        longitude_slots = {"lon", "lng", "longitude", "经度"}
        x_slots = {"x"}
        y_slots = {"y"}
        contradictions = {
            "lat": longitude_slots | x_slots | y_slots,
            "lon": latitude_slots | x_slots | y_slots,
            "lng": latitude_slots | x_slots | y_slots,
            "x": latitude_slots | longitude_slots | y_slots,
            "y": latitude_slots | longitude_slots | x_slots,
        }[axis]
        if leaf in contradictions:
            raise RenderSpecError(
                "source leaf %r is incompatible with coordinate slot %r"
                % (leaf, target)
            )
        return

    sequence_label_match = re.fullmatch(
        r"data\.(start_label|end_label)",
        target,
    )
    if sequence_label_match:
        slot = sequence_label_match.group(1)
        start_slots = {
            "start", "start_label", "origin", "origin_label", "before",
            "before_label", "initial", "initial_label", "first",
            "first_label", "previous", "previous_label", "起点", "开始",
        }
        end_slots = {
            "end", "end_label", "destination", "destination_label", "after",
            "after_label", "final", "final_label", "last", "last_label",
            "current", "current_label", "latest", "latest_label", "终点", "结束",
        }
        if (
            slot == "start_label" and leaf in end_slots
        ) or (
            slot == "end_label" and leaf in start_slots
        ):
            raise RenderSpecError(
                "source leaf %r reverses sequence label slot %r" % (leaf, target)
            )
        return

    edge_match = re.fullmatch(
        r"data\.edges\[\d+\]\.(source|target)",
        target,
    )
    if edge_match:
        endpoint = edge_match.group(1)
        source_slots = {"source", "from"}
        target_slots = {"target", "to"}
        if (
            endpoint == "source" and leaf in target_slots
        ) or (
            endpoint == "target" and leaf in source_slots
        ):
            raise RenderSpecError(
                "source leaf %r is incompatible with network endpoint slot %r"
                % (leaf, target)
            )
        return

    bound_match = re.fullmatch(
        r"data\.(?:bands|intervals)\[\d+\]\.(low|high)|data\.(low|high)",
        target,
    )
    if bound_match:
        endpoint = bound_match.group(1) or bound_match.group(2)
        low_slots = {
            "low", "lower", "min", "p10", "lower_bound", "下限", "低值"
        }
        high_slots = {
            "high", "upper", "max", "p90", "upper_bound", "上限", "高值"
        }
        if (
            endpoint == "low" and leaf in high_slots
        ) or (
            endpoint == "high" and leaf in low_slots
        ):
            raise RenderSpecError(
                "source leaf %r is incompatible with interval endpoint slot %r"
                % (leaf, target)
            )
        return

def _direct_leaf_record(
    target: str,
    binding: Mapping[str, Any],
) -> Tuple[Any, ...]:
    operation, sources = _binding_operation_and_sources(binding)
    if operation != "direct" or len(sources) != 1:
        raise RenderSpecError(
            "%s leaf association must use one direct source field" % target
        )
    tokens = parse_jsonpath(sources[0])
    if not tokens:
        raise RenderSpecError("%s cannot bind a leaf from source root" % target)
    return tokens[:-1]


def _association_neutral_target(target: str) -> bool:
    return target in {
        "title",
        "subtitle",
        "meta.source",
        "meta.timestamp",
        "data.unit",
        "data.prefix",
        "data.suffix",
        "data.distance_unit",
        "data.axis_label",
    }


def _require_dedicated_source_record(
    record_tokens: Tuple[Any, ...],
    member_targets: Sequence[str],
    bindings: Mapping[str, Any],
    context: str,
) -> None:
    """Keep a dynamic label/value record from also authoring another slot."""

    for raw_target, raw_binding in bindings.items():
        target = str(raw_target)
        if _association_neutral_target(target) or any(
            _target_covers_path(member, target)
            or _target_covers_path(target, member)
            for member in member_targets
        ):
            continue
        if not isinstance(raw_binding, Mapping):
            continue
        _, sources = _binding_operation_and_sources(raw_binding)
        for source in sources:
            tokens = parse_jsonpath(source)
            if tokens == record_tokens or (tokens and tokens[:-1] == record_tokens):
                raise RenderSpecError(
                    "%s source record is also consumed by semantic target %r"
                    % (context, target)
                )


def _validate_composite_associations(
    render_spec: Mapping[str, Any],
    bindings: Mapping[str, Any],
) -> None:
    """Require rendered list rows to retain a source-proven association."""

    kind = str(render_spec.get("kind"))
    for group in _COMPOSITE_GROUPS.get(kind, ()):
        try:
            value = _resolve_render_path(render_spec, group)
        except RenderSpecError:
            continue
        if not isinstance(value, list) or not value:
            continue
        parent_binding = bindings.get(group)
        if isinstance(parent_binding, Mapping):
            operation, _ = _binding_operation_and_sources(parent_binding)
            if operation not in _COMPOSITE_PARENT_OPERATIONS[group]:
                raise RenderSpecError(
                    "%s requires an association-preserving parent operation" % group
                )
            continue

        row_bindings: Dict[int, List[Tuple[str, Mapping[str, Any]]]] = {}
        pattern = re.compile(r"^%s\[(\d+)\](?:\.|$)" % re.escape(group))
        for raw_target, binding in bindings.items():
            match = pattern.match(str(raw_target))
            if match and isinstance(binding, Mapping):
                row_bindings.setdefault(int(match.group(1)), []).append(
                    (str(raw_target), binding)
                )

        collection_identity: Optional[Tuple[Any, ...]] = None
        seen_records = set()
        for index in range(len(value)):
            entries = row_bindings.get(index, [])
            if not entries:
                raise RenderSpecError(
                    "%s[%d] lacks a source-proven row association" % (group, index)
                )
            row_target = "%s[%d]" % (group, index)
            exact = [entry for entry in entries if entry[0] == row_target]
            if exact:
                if len(entries) != 1:
                    raise RenderSpecError(
                        "%s[%d] mixes parent and leaf associations" % (group, index)
                    )
                operation, sources = _binding_operation_and_sources(exact[0][1])
                if operation not in {"direct", "copy"} or len(sources) != 1:
                    raise RenderSpecError(
                        "%s[%d] needs one direct source record" % (group, index)
                    )
                record_tokens = parse_jsonpath(sources[0])
            else:
                parents = set()
                for _, binding in entries:
                    operation, sources = _binding_operation_and_sources(binding)
                    if operation != "direct" or len(sources) != 1:
                        raise RenderSpecError(
                            "%s[%d] leaf association must use direct source fields"
                            % (group, index)
                        )
                    tokens = parse_jsonpath(sources[0])
                    if len(tokens) < 2:
                        raise RenderSpecError(
                            "%s[%d] leaf fields lack a non-root source record"
                            % (group, index)
                        )
                    parents.add(tokens[:-1])
                if len(parents) != 1:
                    raise RenderSpecError(
                        "%s[%d] leaf fields do not share one source record"
                        % (group, index)
                    )
                record_tokens = next(iter(parents))

            if not record_tokens:
                raise RenderSpecError(
                    "%s[%d] source record must be non-root"
                    % (group, index)
                )
            if len(value) > 1:
                if not isinstance(record_tokens[-1], int):
                    raise RenderSpecError(
                        "%s[%d] source record must be an indexed collection item"
                        % (group, index)
                    )
                if record_tokens[-1] != index:
                    raise RenderSpecError(
                        "%s[%d] source index is permuted" % (group, index)
                    )
                collection = record_tokens[:-1]
                if collection_identity is None:
                    collection_identity = collection
                elif collection != collection_identity:
                    raise RenderSpecError(
                        "%s rows do not share one source collection" % group
                    )
            if record_tokens in seen_records:
                raise RenderSpecError(
                    "%s reuses one source record across rows" % group
                )
            seen_records.add(record_tokens)
            if any(
                target.endswith((".label", ".name", ".title"))
                for target, _ in entries
            ):
                _require_dedicated_source_record(
                    record_tokens,
                    (row_target,),
                    bindings,
                    row_target,
                )


_OBJECT_COMPOSITE_GROUPS = {
    "anchor": ("data.anchor",),
    "uncertainty": ("data.estimate",),
    "point": ("data.point",),
    "radius": ("data.center",),
}


def _validate_object_and_tuple_associations(
    render_spec: Mapping[str, Any],
    bindings: Mapping[str, Any],
) -> None:
    """Bind singleton composites and flat tuples to one source record."""

    kind = str(render_spec.get("kind"))
    required = _required_binding_paths(render_spec)
    for group in _OBJECT_COMPOSITE_GROUPS.get(kind, ()):
        try:
            value = _resolve_render_path(render_spec, group)
        except RenderSpecError:
            continue
        if not isinstance(value, Mapping):
            continue
        parent_binding = bindings.get(group)
        if isinstance(parent_binding, Mapping):
            operation, sources = _binding_operation_and_sources(parent_binding)
            if operation not in {"direct", "copy"} or len(sources) != 1:
                raise RenderSpecError(
                    "%s needs one direct source object" % group
                )
            record_tokens = parse_jsonpath(sources[0])
        else:
            entries = [
                (str(target), binding)
                for target, binding in bindings.items()
                if isinstance(binding, Mapping)
                and str(target).startswith(group + ".")
            ]
            if not entries:
                raise RenderSpecError(
                    "%s lacks a source-proven object association" % group
                )
            parents = {
                _direct_leaf_record(target, binding)
                for target, binding in entries
            }
            if len(parents) != 1:
                raise RenderSpecError(
                    "%s leaf fields do not share one source record" % group
                )
            record_tokens = next(iter(parents))

        dynamic_labels = {
            path
            for path in required
            if path.startswith(group + ".")
            and path.endswith((".label", ".name", ".title"))
        }
        if dynamic_labels and kind in {"anchor", "uncertainty"}:
            if not record_tokens:
                raise RenderSpecError(
                    "%s dynamic label/value association requires a non-root source record"
                    % group
                )
            _require_dedicated_source_record(
                record_tokens,
                (group,),
                bindings,
                group,
            )

    if kind == "uncertainty" and "intervals" not in render_spec.get("data", {}):
        parents = {
            _direct_leaf_record(target, bindings[target])
            for target in ("data.low", "data.high")
            if target in bindings and isinstance(bindings[target], Mapping)
        }
        if len(parents) != 1:
            raise RenderSpecError(
                "data.low/data.high do not share one source record"
            )


def _validate_dynamic_label_associations(
    render_spec: Mapping[str, Any],
    bindings: Mapping[str, Any],
) -> None:
    """Require every dynamic singleton label to travel with its value slot."""

    data = render_spec.get("data", {})
    if not isinstance(data, Mapping):
        return
    kind = str(render_spec.get("kind"))
    groups: List[Tuple[str, str]] = []
    if kind in {"hero", "threshold"}:
        groups.append(("data.value_label", "data.value"))
    elif kind == "anchor":
        groups.append(("data.current_label", "data.current"))
        if "anchor" in data and not isinstance(data.get("anchor"), Mapping):
            groups.append(("data.anchor_label", "data.anchor"))
    elif kind == "uncertainty" and not isinstance(data.get("estimate"), Mapping):
        groups.append(("data.estimate_label", "data.estimate"))
    elif kind == "radius":
        radius_target = "data.radius_km" if "radius_km" in data else "data.radius"
        groups.append(("data.radius_label", radius_target))

    required = _required_binding_paths(render_spec)
    for label_target, value_target in groups:
        if label_target not in required:
            continue
        pair = (label_target, value_target)
        if not all(
            target in bindings and isinstance(bindings[target], Mapping)
            for target in pair
        ):
            raise RenderSpecError(
                "%s requires a source-bound value association" % label_target
            )
        parents = {
            _direct_leaf_record(target, bindings[target])
            for target in pair
        }
        if len(parents) != 1 or not next(iter(parents)):
            raise RenderSpecError(
                "%s and %s must share one non-root source record" % pair
            )
        record_tokens = next(iter(parents))
        _require_dedicated_source_record(
            record_tokens,
            pair,
            bindings,
            label_target,
        )

    if (
        kind == "uncertainty"
        and "intervals" not in data
        and "data.interval_label" in required
    ):
        interval_targets = (
            "data.interval_label",
            "data.low",
            "data.high",
        )
        if not all(
            target in bindings and isinstance(bindings[target], Mapping)
            for target in interval_targets
        ):
            raise RenderSpecError(
                "data.interval_label requires source-bound low/high association"
            )
        parents = {
            _direct_leaf_record(target, bindings[target])
            for target in interval_targets
        }
        if len(parents) != 1 or not next(iter(parents)):
            raise RenderSpecError(
                "data.interval_label, data.low, and data.high must share one "
                "non-root source record"
            )
        record_tokens = next(iter(parents))
        _require_dedicated_source_record(
            record_tokens,
            interval_targets,
            bindings,
            "data.interval_label",
        )


def _validate_source_bindings(
    render_spec: Mapping[str, Any],
    decision: Mapping[str, Any],
    *,
    strict_semantic_contract: bool = True,
) -> Tuple[str, str]:
    bindings = render_spec.get("source_bindings")
    if bindings is None:
        raise RenderSpecError("bundle RenderSpec.source_bindings is required")
    if not isinstance(bindings, Mapping) or not bindings:
        raise RenderSpecError(
            "bundle RenderSpec.source_bindings must be an object keyed by RenderSpec path"
        )
    evidence_paths = _evidence_paths(decision)
    evidence_records = _evidence_records(decision)
    evidence_values, typed_evidence_paths = _evidence_values(decision)
    if not evidence_paths:
        raise RenderSpecError("bundle VisualSpec has no evidence.source_path values")

    required = _required_binding_paths(render_spec)
    consumed_evidence_paths = set()
    active_consumptions = []
    targets = set()
    if strict_semantic_contract:
        declared_targets = [str(target) for target in bindings]
        for index, left in enumerate(declared_targets):
            for right in declared_targets[index + 1 :]:
                if _target_covers_path(left, right) or _target_covers_path(right, left):
                    raise RenderSpecError(
                        "source_bindings targets overlap ambiguously: %r and %r"
                        % (left, right)
                    )
    for raw_target, binding in bindings.items():
        target = str(raw_target)
        targets.add(target)
        if not isinstance(binding, Mapping):
            raise RenderSpecError(f"source_bindings[{raw_target!r}] must be an object")
        keys = set(binding)
        if "spec_field" in keys:
            raise RenderSpecError(
                f"source_bindings[{raw_target!r}] spec_field is not source-traceable"
            )
        direct_aliases = keys & {"jsonpath", "source_path"}
        if direct_aliases:
            if len(direct_aliases) != 1 or keys != direct_aliases:
                raise RenderSpecError(
                    f"source_bindings[{raw_target!r}] direct binding must contain "
                    "exactly one of jsonpath or source_path"
                )
            direct_key = next(iter(direct_aliases))
            direct_path = binding[direct_key]
            derived_inputs = None
            operation = "direct"
        else:
            expected = {"inputs", "operation", "verified_result"}
            if keys != expected:
                raise RenderSpecError(
                    f"source_bindings[{raw_target!r}] derived binding must contain "
                    "exactly inputs, operation, and verified_result"
                )
            direct_path = None
            derived_inputs = binding["inputs"]
            operation = str(binding["operation"]).strip()

        if target in {"title", "subtitle"} and direct_path is not None:
            raise RenderSpecError(
                f"source_bindings[{raw_target!r}] must use the evidence-backed copy operation"
            )
        target_value = _resolve_render_path(render_spec, target)
        active = any(_target_covers_path(target, path) for path in required)

        if direct_path is not None:
            if not isinstance(direct_path, str) or direct_path not in evidence_paths:
                raise RenderSpecError(
                    f"source_bindings[{raw_target!r}] path {direct_path!r} "
                    "is absent from VisualSpec evidence"
                )
            if direct_path not in evidence_values:
                raise RenderSpecError(
                    f"VisualSpec evidence {direct_path!r} has no value for direct binding"
                )
            record = evidence_records.get(direct_path, {})
            if not evidence_path_is_display_authorized(
                direct_path, record.get("representation_authority")
            ):
                raise RenderSpecError(
                    f"source_bindings[{raw_target!r}] consumes audit-only evidence "
                    f"{direct_path!r}"
                )
            if strict_semantic_contract:
                _validate_source_slot_contract(target, direct_path)
            if not _values_equal(
                target_value,
                evidence_values[direct_path],
                strict_json_types=direct_path in typed_evidence_paths,
            ):
                raise RenderSpecError(
                    f"direct binding value mismatch for {raw_target!r} "
                    f"against VisualSpec evidence {direct_path!r}"
                )
            _validate_binding_units(
                render_spec, target, target_value, (record,), operation
            )
            if strict_semantic_contract:
                _validate_role_target(
                    render_spec,
                    target,
                    operation,
                    record,
                    active=active,
                )
            source_paths = (direct_path,)
        else:
            if (
                not isinstance(derived_inputs, list)
                or not derived_inputs
                or not operation
                or not all(
                    isinstance(item, str)
                    and item in evidence_paths
                    and item in evidence_values
                    for item in derived_inputs
                )
            ):
                raise RenderSpecError(
                    f"source_bindings[{raw_target!r}] derived binding needs "
                    "evidence-backed inputs, operation, and verified_result"
                )
            source_paths = tuple(derived_inputs)
            records = tuple(evidence_records.get(path, {}) for path in source_paths)
            unauthorized = [
                path
                for path, record in zip(source_paths, records)
                if not evidence_path_is_display_authorized(
                    path, record.get("representation_authority")
                )
            ]
            if unauthorized:
                raise RenderSpecError(
                    f"source_bindings[{raw_target!r}] consumes audit-only evidence: "
                    + ", ".join(unauthorized)
                )
            if strict_semantic_contract:
                _validate_ordered_operation_source_slots(operation, source_paths)
            typed_derivation = any(
                path in typed_evidence_paths for path in source_paths
            )
            computed = execute_binding_operation(
                operation,
                [evidence_values[path] for path in source_paths],
                strict_json_types=typed_derivation,
            )
            if not _derived_result_equal(
                computed,
                binding["verified_result"],
                strict_json_types=typed_derivation,
            ):
                raise RenderSpecError(
                    f"derived binding verified_result mismatch for {raw_target!r}"
                )
            if not _derived_result_equal(
                computed,
                target_value,
                strict_json_types=typed_derivation,
            ):
                raise RenderSpecError(
                    f"derived binding target mismatch for {raw_target!r}"
                )
            if target in {"title", "subtitle"} and operation != "copy":
                raise RenderSpecError(
                    f"source_bindings[{raw_target!r}] permits only the copy operation"
                )
            _validate_binding_units(
                render_spec, target, target_value, records, operation
            )
            if strict_semantic_contract:
                _validate_operation_role_signature(target, operation, records)
                if operation == "copy":
                    _validate_source_slot_contract(target, source_paths[0])
                    _validate_role_target(
                        render_spec,
                        target,
                        operation,
                        records[0],
                        active=active,
                    )

        if active:
            consumed_evidence_paths.update(source_paths)
            active_consumptions.append((target, source_paths, operation))

    missing = sorted(
        path
        for path in required
        if not any(_target_covers_path(target, path) for target in targets)
    )
    if missing:
        raise RenderSpecError(
            "RenderSpec factual leaves missing source_bindings: "
            + ", ".join(missing[:12])
        )
    if strict_semantic_contract:
        _validate_composite_associations(render_spec, bindings)
        _validate_object_and_tuple_associations(render_spec, bindings)
        _validate_dynamic_label_associations(render_spec, bindings)

    motion_admission = decision.get("motion_admission")
    if isinstance(motion_admission, Mapping):
        raw_states = motion_admission.get("states", ())
        state_paths = tuple(
            state.get("source_path")
            for state in raw_states
            if isinstance(state, Mapping)
            and isinstance(state.get("source_path"), str)
        )
        motion_sources = {
            source_path
            for target, source_paths, operation in active_consumptions
            if (target == "data.frames" or target.startswith("data.frames["))
            and operation in {"direct", "copy", "sequence_frames"}
            for source_path in source_paths
        }
        missing_motion_states = tuple(
            state_path
            for state_path in state_paths
            if not any(
                jsonpath_ancestry_overlaps(source_path, state_path)
                for source_path in motion_sources
            )
        )
        if missing_motion_states:
            raise RenderSpecError(
                "MotionAdmission source states are not consumed by active "
                "RenderSpec data.frames bindings: "
                + ", ".join(missing_motion_states)
            )

    trust_roles = {"unit", "source", "time"}
    kind_roles = {
        "hero": {"scalar", "category"},
        "anchor": {"scalar", "anchor", "delta", "category"},
        "threshold": {"scalar", "threshold", "delta", "category"},
        "comparison": {"scalar", "delta", "series", "category"},
        "ranking": {"scalar", "series", "category"},
        "composition": {"scalar", "series", "category"},
        "trend": {"scalar", "series", "category", "threshold"},
        "timeline": {"sequence", "category"},
        "uncertainty": {"scalar", "uncertainty", "interval", "category"},
        "network": {"network", "category"},
        "point": {"geo_point", "category"},
        "route": {"geo_point", "geo_path", "category", "scalar"},
        "radius": {"geo_point", "geo_region", "category", "scalar"},
        "sequence": {"sequence", "series", "scalar", "threshold"},
    }
    trust_roles.update(kind_roles.get(str(render_spec.get("kind")), set()))
    required_trust_paths = {
        path
        for path, item in evidence_records.items()
        if str(item.get("role", "")).strip().lower() in trust_roles
        and evidence_path_is_display_authorized(
            path, item.get("representation_authority")
        )
    }
    unconsumed_trust = sorted(
        path
        for path in required_trust_paths
        if not any(
            jsonpath_ancestry_overlaps(path, consumed)
            for consumed in consumed_evidence_paths
        )
    )
    if unconsumed_trust:
        raise RenderSpecError(
            "VisualSpec trust evidence is not consumed by active RenderSpec bindings: "
            + ", ".join(unconsumed_trust)
        )
    return "verified", ""


def _validate_bundle(
    decision: Mapping[str, Any],
    render_spec: Dict[str, Any],
    *,
    _legacy_attested_capability: Any = None,
) -> Dict[str, Any]:
    allow_legacy_untyped_v2 = (
        _legacy_attested_capability is _ATTESTED_LEGACY_READ_CAPABILITY
    )
    try:
        try:
            import visual_spec as visual_spec_module
        except ImportError:  # pragma: no cover
            from . import visual_spec as visual_spec_module
        parsed_visual_spec = visual_spec_module.VisualSpec.from_dict(
            decision,
            allow_legacy_untyped_v2=allow_legacy_untyped_v2,
        )
    except (KeyError, TypeError, ValueError) as exc:
        raise RenderSpecError(f"invalid VisualSpec: {exc}") from exc
    canonical_decision = parsed_visual_spec.to_dict()
    binding_decision = copy.deepcopy(canonical_decision)
    legacy_compat_active = bool(parsed_visual_spec._allow_legacy_untyped_v2)
    if legacy_compat_active:
        # This capability is reachable only after detached-attestation
        # verification. Preserve the historical contract bytes so its
        # deterministic fallback remains reproducible; new/unsigned callers
        # never receive this compatibility path.
        binding_decision = copy.deepcopy(dict(decision))
    # VisualSpec 1.0 stored display values without a typed source JSON field.
    # Preserve a validated legacy array/object value for binding execution while
    # keeping every control field, role, path, and persisted metadata canonical.
    if parsed_visual_spec.schema_version == "1.0":
        raw_evidence = decision.get("evidence")
        canonical_evidence = binding_decision.get("evidence")
        if isinstance(raw_evidence, list) and isinstance(canonical_evidence, list):
            for raw_item, canonical_item in zip(raw_evidence, canonical_evidence):
                if (
                    isinstance(raw_item, Mapping)
                    and isinstance(canonical_item, dict)
                    and "source_value_json" not in raw_item
                    and "value" in raw_item
                ):
                    canonical_item["value"] = raw_item["value"]
    selected = parsed_visual_spec.selected_modality.value
    if not selected:
        raise RenderSpecError("VisualSpec.selected_modality is required in bundle mode")
    modality_aliases = {
        "static": "image",
        "static-image": "image",
        "chart": "image",
        "map": "image",
        "gif": "video",
        "motion": "video",
        "animation": "video",
    }
    selected = modality_aliases.get(selected, selected)
    expected = "video" if render_spec["kind"] == "sequence" else "image"
    if selected != expected:
        raise RenderSpecError(
            f"VisualSpec selected_modality={selected!r} conflicts with "
            f"RenderSpec kind={render_spec['kind']!r} ({expected})"
        )
    headline = parsed_visual_spec.headline
    answer = parsed_visual_spec.answer
    if render_spec["title"] != headline:
        raise RenderSpecError(
            "RenderSpec.title must exact-match VisualSpec.headline"
        )
    if render_spec.get("subtitle", "") != answer:
        raise RenderSpecError(
            "RenderSpec.subtitle must exact-match VisualSpec.answer"
        )
    grammar = parsed_visual_spec.grammar
    mapped_kind = GRAMMAR_TO_KIND.get(grammar)
    if mapped_kind is None:
        raise RenderSpecError(
            f"VisualSpec grammar={grammar!r} has no audited RenderSpec renderer mapping"
        )
    if mapped_kind == "__text__":
        raise RenderSpecError(
            f"VisualSpec grammar={grammar!r} is a text grammar and must not enter raster rendering"
        )
    if mapped_kind == "__unsupported__":
        raise RenderSpecError(
            f"VisualSpec grammar={grammar!r} has no implemented renderer; refusing silent substitution"
        )
    if mapped_kind != render_spec["kind"]:
        raise RenderSpecError(
            f"VisualSpec grammar={grammar!r} maps to {mapped_kind!r}, "
            f"not RenderSpec kind={render_spec['kind']!r}"
        )
    binding_status, binding_warning = _validate_source_bindings(
        render_spec,
        binding_decision,
        strict_semantic_contract=not legacy_compat_active,
    )
    render_spec["_visual_spec"] = (
        copy.deepcopy(dict(decision))
        if legacy_compat_active
        else canonical_decision
    )
    render_spec["_decision_grammar"] = grammar
    render_spec["_source_binding_status"] = binding_status
    render_spec["_source_binding_warning"] = binding_warning
    if legacy_compat_active:
        render_spec["_legacy_compat_token"] = _LEGACY_COMPAT_SENTINEL
    render_spec["_validated_bundle_sha256"] = _validated_bundle_integrity_digest(
        render_spec
    )
    render_spec["_validated_bundle_capability"] = _VALIDATED_RENDER_SPEC_SENTINEL
    return render_spec


def load_render_spec(
    source: Any,
    *,
    _legacy_attested_capability: Any = None,
) -> Dict[str, Any]:
    if isinstance(source, Mapping):
        if (
            source.get("_validated_bundle_capability")
            is _VALIDATED_RENDER_SPEC_SENTINEL
        ):
            expected_digest = source.get("_validated_bundle_sha256")
            if (
                not isinstance(expected_digest, str)
                or expected_digest != _validated_bundle_integrity_digest(source)
            ):
                raise RenderSpecError(
                    "validated RenderSpec bundle was mutated after validation"
                )
            return dict(source)
        payload = source
    else:
        path = Path(source)
        try:
            payload = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            raise RenderSpecError(f"cannot read RenderSpec {path}: {exc}") from exc
    if not isinstance(payload, Mapping):
        raise RenderSpecError("RenderSpec input must be a JSON object")
    if "render_spec" in payload or "visual_spec" in payload:
        decision = payload.get("visual_spec")
        render_payload = payload.get("render_spec")
        if not isinstance(decision, Mapping) or not isinstance(render_payload, Mapping):
            raise RenderSpecError("bundle requires object-valued visual_spec and render_spec")
        return _validate_bundle(
            decision,
            normalize_render_spec(render_payload),
            _legacy_attested_capability=_legacy_attested_capability,
        )
    return normalize_render_spec(payload)


def canvas(
    spec: Mapping[str, Any],
    height: int,
    *,
    default_width: int = 1200,
) -> Tuple[Image.Image, ImageDraw.ImageDraw, BBox, L.Palette]:
    """Create the shared card shell and return the drawable content rectangle."""
    pal = palette_for(spec)
    width = int(spec.get("width", default_width))
    width = max(640, min(1600, width))
    margin = max(22, int(width * 0.023))
    left = margin + max(38, int(width * 0.04))
    right = width - margin - max(34, int(width * 0.035))
    title = str(spec["title"])
    subtitle = str(spec.get("subtitle", ""))
    title_lines = L.wrap_text(title, MIN_TITLE_FONT, True, right - left, 4)
    subtitle_lines = (
        L.wrap_text(subtitle, MIN_BODY_FONT, False, right - left, 3)
        if subtitle
        else []
    )
    height += (len(title_lines) - 1) * 62 + max(0, len(subtitle_lines) - 1) * 45
    height = max(480, min(2600, int(height)))
    image = Image.new("RGB", (width, height), pal.bg)
    image.info["text_truncated"] = (
        "true"
        if any(line.endswith("…") for line in title_lines + subtitle_lines)
        else "false"
    )
    draw = ImageDraw.Draw(image)
    card = (margin, margin, width - margin, height - margin)
    image.info["card_bbox"] = json.dumps(list(card), separators=(",", ":"))
    radius = max(24, int(width * 0.026))
    draw.rounded_rectangle(card, radius=radius, fill=pal.card, outline=pal.line, width=2)
    rail_w = max(9, int(width * 0.009))
    draw.rounded_rectangle(
        (margin, margin, margin + rail_w, height - margin),
        radius=radius,
        fill=pal.accent,
    )
    draw.rectangle(
        (margin + rail_w // 2, margin + radius // 2, margin + rail_w, height - margin - radius // 2),
        fill=pal.accent,
    )

    y = margin + 31
    for line in title_lines:
        draw.text(
            (left, y),
            line,
            font=font(line, MIN_TITLE_FONT, True),
            fill=pal.text,
        )
        y += 62
    header_bottom = y + 15
    if subtitle_lines:
        y += 2
        for line in subtitle_lines:
            draw.text((left, y), line, font=font(line, MIN_BODY_FONT), fill=pal.muted)
            y += 45
        header_bottom = y + 14
    draw.line((left, header_bottom, right, header_bottom), fill=pal.line, width=2)

    meta = spec.get("meta", {})
    footer_parts = [
        str(meta.get("source", "")).strip(),
        str(meta.get("timestamp", "")).strip(),
    ]
    footer = "  ·  ".join(part for part in footer_parts if part) or "TG Watch visual"
    footer_y = height - margin - 64
    draw.line((left, footer_y - 20, right, footer_y - 20), fill=pal.line, width=1)
    fit_text(
        draw,
        (left, footer_y),
        footer,
        max_width=right - left,
        size=MIN_METADATA_FONT,
        min_size=MIN_METADATA_FONT,
        color=pal.muted,
    )
    content = (left, header_bottom + 30, right, footer_y - 48)
    return image, draw, content, pal


def fit_text(
    draw: ImageDraw.ImageDraw,
    xy: Tuple[int, int],
    text: str,
    *,
    max_width: int,
    size: int,
    color: RGB,
    bold: bool = False,
    min_size: int = 14,
    anchor: Optional[str] = None,
) -> int:
    """Draw one line, shrinking only when necessary; return the chosen size."""
    chosen = int(size)
    while chosen > min_size:
        chosen_font = font(text, chosen, bold)
        if draw.textlength(str(text), font=chosen_font) <= max_width:
            break
        chosen -= 1
    rendered = str(text)
    chosen_font = font(rendered, chosen, bold)
    if draw.textlength(rendered, font=chosen_font) > max_width:
        tail = rendered.rstrip()
        while tail and draw.textlength(tail + "…", font=chosen_font) > max_width:
            tail = tail[:-1]
        rendered = tail + "…"
        draw._image.info["text_truncated"] = "true"
    draw.text(xy, rendered, font=chosen_font, fill=color, anchor=anchor)
    return chosen


def metadata_for(spec: Mapping[str, Any], content_bbox: BBox, pal: L.Palette) -> Dict[str, str]:
    text_probe = canonical_render_spec(spec)
    font_path = resolve_font_path(text_probe, False)
    meta = spec.get("meta", {})
    decision = spec.get("_visual_spec")
    bindings = spec.get("source_bindings")
    if "_source_binding_status" in spec:
        binding_status = str(spec["_source_binding_status"])
        binding_warning = str(spec.get("_source_binding_warning", ""))
    elif bindings is None:
        binding_status = "standalone-unbound"
        binding_warning = "standalone RenderSpec has no evidence-verified source_bindings"
    else:
        binding_status = "standalone-unverified"
        binding_warning = "standalone RenderSpec source_bindings cannot be verified without VisualSpec evidence"
    metadata = {
        "render_spec_version": str(spec.get("version", "1.0")),
        "render_kind": str(spec["kind"]),
        "title": str(spec["title"]),
        "source": str(meta.get("source", "")),
        "timestamp": str(meta.get("timestamp", "")),
        "render_spec_sha256": render_spec_digest(spec),
        "content_bbox": json.dumps(list(content_bbox), separators=(",", ":")),
        "canvas_background_color": color_hex(pal.bg),
        "background_color": color_hex(pal.card),
        "foreground_color": color_hex(pal.text),
        "cjk_required": "true" if contains_cjk(_public_render_spec(spec)) else "false",
        "cjk_sample": cjk_sample(_public_render_spec(spec)),
        "font_path": font_path,
        "source_binding_status": binding_status,
        "source_binding_warning": binding_warning,
        "traceability_status": "verified" if binding_status == "verified" else "unverified",
        "min_title_font_px": str(MIN_TITLE_FONT),
        "min_body_font_px": str(MIN_BODY_FONT),
        "min_metadata_font_px": str(MIN_METADATA_FONT),
    }
    if isinstance(decision, Mapping):
        metadata["visual_spec_sha256"] = decision_spec_digest(decision)
        metadata["selected_modality"] = str(decision.get("selected_modality", ""))
        metadata["decision_grammar"] = str(spec.get("_decision_grammar", ""))
    if bindings is not None:
        metadata["source_bindings_sha256"] = hashlib.sha256(
            json.dumps(bindings, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8")
        ).hexdigest()
    return metadata


def save_png(
    image: Image.Image,
    output: Any,
    spec: Mapping[str, Any],
    content_bbox: BBox,
    pal: L.Palette,
    *,
    extra_metadata: Optional[Mapping[str, Any]] = None,
) -> Path:
    out = Path(output)
    if out.suffix.lower() != ".png":
        raise RenderSpecError("static visuals must use a .png output path")
    out.parent.mkdir(parents=True, exist_ok=True)
    metadata = metadata_for(spec, content_bbox, pal)
    metadata["card_bbox"] = str(image.info.get("card_bbox", ""))
    metadata["text_truncated"] = str(image.info.get("text_truncated", "false"))
    if extra_metadata:
        metadata.update({str(k): str(v) for k, v in extra_metadata.items()})
    pnginfo = PngImagePlugin.PngInfo()
    for key, value in metadata.items():
        pnginfo.add_text(key, value)
    image.save(out, format="PNG", optimize=True, pnginfo=pnginfo)
    return out


def render(
    spec_source: Any,
    output: Any,
    *,
    _legacy_attested_capability: Any = None,
) -> Path:
    spec = load_render_spec(
        spec_source,
        _legacy_attested_capability=_legacy_attested_capability,
    )
    kind = spec["kind"]
    if kind in CHART_KINDS:
        try:
            import render_chart
        except ImportError:  # pragma: no cover
            from . import render_chart
        return render_chart.render_chart(spec, output)
    if kind in MAP_KINDS:
        try:
            import render_map
        except ImportError:  # pragma: no cover
            from . import render_map
        return render_map.render_map(spec, output)
    try:
        import render_motion
    except ImportError:  # pragma: no cover
        from . import render_motion
    return render_motion.render_motion(spec, output)


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Render a TG Watch RenderSpec or visual/render bundle.")
    parser.add_argument("--spec", required=True, help="Path to RenderSpec or bundle JSON")
    parser.add_argument("--out", required=True, help="Output .png or .gif path")
    return parser.parse_args()


def main() -> None:
    args = parse_args()
    try:
        result = render(
            args.spec,
            args.out,
        )
    except RenderSpecError as exc:
        raise SystemExit(f"RenderSpec error: {exc}") from exc
    print(result)


if __name__ == "__main__":
    main()
