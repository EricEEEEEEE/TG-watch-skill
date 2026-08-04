#!/usr/bin/env python3
"""Compose a generated editorial image with source-bound deterministic text.

The generated candidate owns only the illustrative scene. Every rendered word
comes verbatim from a claim listed in ``deterministic_overlay_claim_ids`` or
from the mandatory AI disclosure in ``TextPolicy``.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import math
from pathlib import Path
from typing import Any, Dict, Mapping, Optional, Sequence, Tuple

from PIL import Image, ImageDraw, PngImagePlugin

try:
    import layout as L
    import render_visual as V
    from generation_spec import GenerationSpec
except ImportError:  # pragma: no cover - package imports
    from . import layout as L
    from . import render_visual as V
    from .generation_spec import GenerationSpec


RGB = Tuple[int, int, int]

TITLE_FONT_PX = 48
METRIC_FONT_PX = 42
FOOTER_FONT_PX = 36
DISCLOSURE_FONT_PX = 40


class ComposeError(ValueError):
    """Raised when a hybrid overlay cannot be composed faithfully."""


def _canonical(value: Mapping[str, Any]) -> str:
    return json.dumps(
        value,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
    )


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _load_json(source: Any, label: str) -> Mapping[str, Any]:
    if isinstance(source, Mapping):
        return source
    path = Path(source)
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise ComposeError("invalid %s: %s" % (label, exc)) from exc
    if not isinstance(raw, Mapping):
        raise ComposeError("%s must be a JSON object" % label)
    return raw


def _claim_ids(raw: Any, label: str) -> Tuple[str, ...]:
    if isinstance(raw, str) or not isinstance(raw, (list, tuple)):
        raise ComposeError("%s must be an array" % label)
    values = tuple(raw)
    if not all(isinstance(item, str) and item for item in values):
        raise ComposeError("%s must contain non-empty claim ids" % label)
    if len(set(values)) != len(values):
        raise ComposeError("%s must not contain duplicate claim ids" % label)
    return values


def _parse_color(value: Any, fallback: RGB) -> RGB:
    if not isinstance(value, str):
        return fallback
    raw = value.strip().lstrip("#")
    if len(raw) != 6:
        raise ComposeError("accent must be a six-digit hex color")
    try:
        return tuple(int(raw[index : index + 2], 16) for index in (0, 2, 4))  # type: ignore[return-value]
    except ValueError as exc:
        raise ComposeError("accent must be a six-digit hex color") from exc


def _color_hex(color: RGB) -> str:
    return "#%02x%02x%02x" % color


def _fit_cover(image: Image.Image, width: int, height: int) -> Image.Image:
    scale = max(width / image.width, height / image.height)
    resized = image.resize(
        (max(1, round(image.width * scale)), max(1, round(image.height * scale))),
        Image.Resampling.LANCZOS,
    )
    left = max(0, (resized.width - width) // 2)
    top = max(0, (resized.height - height) // 2)
    return resized.crop((left, top, left + width, top + height))


def _centered_text(
    draw: ImageDraw.ImageDraw,
    box: Tuple[int, int, int, int],
    text: str,
    *,
    size: int,
    color: RGB,
    bold: bool,
) -> None:
    font = L.pick_font(text, size, bold)
    left, top, right, bottom = box
    max_width = right - left - 28
    # Ask the shared wrapper for enough lines that it cannot silently append an
    # ellipsis, then reject content that exceeds this fixed two-line component.
    # Exact overlay claims must never be shortened to make the composition fit.
    lines = L.wrap_text(
        text,
        size,
        bold,
        max_width,
        max(2, len(text) + text.count("\n") + 1),
    )
    if len(lines) > 2:
        raise ComposeError("overlay metric does not fit without truncation")
    metrics = [draw.textbbox((0, 0), line, font=font) for line in lines]
    heights = [item[3] - item[1] for item in metrics]
    line_gap = max(4, round(size * 0.14))
    total = sum(heights) + line_gap * max(0, len(lines) - 1)
    y = top + (bottom - top - total) // 2
    for line, metric, line_height in zip(lines, metrics, heights):
        line_width = metric[2] - metric[0]
        draw.text(
            (left + (right - left - line_width) / 2, y),
            line,
            font=font,
            fill=color,
        )
        y += line_height + line_gap


def _require_single_line_fit(
    draw: ImageDraw.ImageDraw,
    text: str,
    font: Any,
    max_width: int,
    label: str,
) -> None:
    if "\n" in text:
        raise ComposeError("%s must fit on one line" % label)
    bounds = draw.textbbox((0, 0), text, font=font)
    if bounds[2] - bounds[0] > max_width:
        raise ComposeError("%s does not fit without truncation" % label)


def _explicit_disclosure_lines(disclosure: str) -> Tuple[str, ...]:
    if "\r" in disclosure:
        raise ComposeError("AI disclosure line breaks must use LF")
    lines = tuple(disclosure.split("\n"))
    if len(lines) > 4:
        raise ComposeError("AI disclosure supports at most four lines")
    if any(not line.strip() for line in lines):
        raise ComposeError("AI disclosure lines must not be empty")
    return lines


def compose(
    image_source: Any,
    generation_spec_source: Any,
    overlay_source: Any,
    output: Any,
) -> Path:
    """Create one PNG while enforcing exact claim ownership."""

    image_path = Path(image_source)
    output_path = Path(output)
    if output_path.suffix.lower() != ".png":
        raise ComposeError("composed editorial artifacts must use .png")
    if not image_path.is_file():
        raise ComposeError("generated candidate does not exist")

    spec_raw = _load_json(generation_spec_source, "GenerationSpec")
    spec = GenerationSpec.from_dict(spec_raw)
    overlay = _load_json(overlay_source, "overlay spec")
    if overlay.get("version") != "1.0":
        raise ComposeError("unsupported overlay spec version")
    if spec.representation_role.value != "hybrid":
        raise ComposeError("deterministic composition requires a hybrid GenerationSpec")

    expected_candidate_hash = overlay.get("source_candidate_sha256")
    actual_candidate_hash = _sha256(image_path)
    if expected_candidate_hash != actual_candidate_hash:
        raise ComposeError("generated candidate SHA-256 does not match overlay spec")

    title_raw = overlay.get("title_claim_id")
    title_id = str(title_raw) if isinstance(title_raw, str) and title_raw else None
    metric_ids = _claim_ids(overlay.get("metric_claim_ids", ()), "metric_claim_ids")
    footer_ids = _claim_ids(overlay.get("footer_claim_ids", ()), "footer_claim_ids")
    ordered_ids = (() if title_id is None else (title_id,)) + metric_ids + footer_ids
    if len(set(ordered_ids)) != len(ordered_ids):
        raise ComposeError("an overlay claim may be rendered only once")
    expected_ids = set(spec.content_partition.deterministic_overlay_claim_ids)
    if set(ordered_ids) != expected_ids:
        raise ComposeError(
            "overlay layout must render every deterministic overlay claim exactly once"
        )
    if not ordered_ids:
        raise ComposeError("hybrid composition requires deterministic overlay claims")
    if len(metric_ids) > 4:
        raise ComposeError("metric_claim_ids supports at most four claims")
    if len(footer_ids) > 3:
        raise ComposeError("footer_claim_ids supports at most three claims")

    claims = {claim.id: claim.text for claim in spec.truth_contract.claims}
    missing = set(ordered_ids) - set(claims)
    if missing:
        raise ComposeError("unknown overlay claim ids: " + ", ".join(sorted(missing)))

    try:
        source = Image.open(image_path)
        source.load()
    except (OSError, ValueError) as exc:
        raise ComposeError("generated candidate is not a readable image") from exc
    source = source.convert("RGB")
    if source.width < 640 or source.height < 640:
        raise ComposeError("generated candidate must be at least 640 px in each dimension")

    width = int(overlay.get("output_width", 1200))
    if width < 960 or width > 2400:
        raise ComposeError("output_width must be between 960 and 2400")
    typography_scale = max(1.0, width / 1200.0)
    layout_scale = typography_scale
    title_font_px = math.ceil(TITLE_FONT_PX * typography_scale)
    metric_font_px = math.ceil(METRIC_FONT_PX * typography_scale)
    footer_font_px = math.ceil(FOOTER_FONT_PX * typography_scale)
    disclosure_font_px = math.ceil(DISCLOSURE_FONT_PX * typography_scale)
    ratio_width_raw, ratio_height_raw = spec.aspect_ratio.split(":", 1)
    ratio_width = int(ratio_width_raw)
    ratio_height = int(ratio_height_raw)
    height = max(1, round(width * ratio_height / ratio_width))
    background = (9, 15, 26)
    panel = (18, 29, 46)
    text = (248, 250, 252)
    muted = (178, 191, 207)
    accent = _parse_color(overlay.get("accent", "#f4b942"), (244, 185, 66))

    # Keep real pixels clear around the composed card. The mobile validator
    # inspects this margin after resampling; metadata alone cannot manufacture
    # a crop-safe boundary.
    outer_margin = max(10, round(width * 0.01))
    card_left = outer_margin
    card_top = outer_margin
    card_right = width - outer_margin  # exclusive
    card_bottom = height - outer_margin  # exclusive
    card_width = card_right - card_left
    card_height = card_bottom - card_top
    margin = round(card_width * 0.048)
    content_left = card_left + margin
    content_right = card_right - margin

    disclosure = spec.text_policy.disclosure
    disclosure_lines = _explicit_disclosure_lines(disclosure)
    disclosure_font = L.pick_font(disclosure, disclosure_font_px, True)
    disclosure_horizontal_padding = math.ceil(24 * layout_scale)
    disclosure_vertical_padding = math.ceil(12 * layout_scale)
    disclosure_line_spacing = math.ceil(6 * layout_scale)
    disclosure_max_line_width = (
        content_right - content_left - 2 * disclosure_horizontal_padding
    )
    measurement_draw = ImageDraw.Draw(Image.new("RGB", (1, 1)))
    for index, line in enumerate(disclosure_lines, start=1):
        label = (
            "AI disclosure"
            if len(disclosure_lines) == 1
            else "AI disclosure line %d" % index
        )
        _require_single_line_fit(
            measurement_draw,
            line,
            disclosure_font,
            disclosure_max_line_width,
            label,
        )
    disclosure_bounds = measurement_draw.multiline_textbbox(
        (0, 0),
        disclosure,
        font=disclosure_font,
        spacing=disclosure_line_spacing,
        align="left",
    )
    disclosure_width = (
        disclosure_bounds[2]
        - disclosure_bounds[0]
        + 2 * disclosure_horizontal_padding
    )
    disclosure_height = (
        disclosure_bounds[3]
        - disclosure_bounds[1]
        + 2 * disclosure_vertical_padding
    )

    estimated_panel_content = math.ceil(30 * layout_scale)
    if title_id is not None:
        estimated_panel_content += math.ceil(title_font_px * 1.55)
    if metric_ids:
        estimated_panel_content += math.ceil((116 + 22) * layout_scale)
    estimated_panel_content += len(footer_ids) * math.ceil(footer_font_px * 1.6)
    estimated_panel_content += max(
        math.ceil((DISCLOSURE_FONT_PX + 52) * layout_scale),
        disclosure_height + math.ceil((12 + 17) * layout_scale),
    )
    panel_height = max(
        math.ceil(390 * layout_scale),
        round(card_width * 0.34),
        estimated_panel_content,
    )
    if card_height < panel_height + 96:
        raise ComposeError(
            "aspect_ratio is too wide for the deterministic overlay panel at output_width"
        )
    canvas = Image.new("RGB", (width, height), background)
    canvas.paste(
        _fit_cover(source, card_width, card_height),
        (card_left, card_top),
    )
    draw = ImageDraw.Draw(canvas)
    overlay_bboxes: Dict[str, Any] = {
        "title": None,
        "metrics": [],
        "footers": [],
        "disclosure": None,
    }

    panel_top = card_bottom - panel_height
    draw.rectangle(
        (card_left, panel_top, card_right - 1, card_bottom - 1),
        fill=background,
    )
    draw.rectangle(
        (
            card_left,
            panel_top,
            card_right - 1,
            panel_top + math.ceil(8 * layout_scale),
        ),
        fill=accent,
    )

    y = panel_top + math.ceil(30 * layout_scale)
    if title_id is not None:
        title = claims[title_id]
        title_font = L.pick_font(title, title_font_px, True)
        _require_single_line_fit(
            draw,
            title,
            title_font,
            content_right - content_left,
            "overlay title",
        )
        draw.text(
            (content_left, y),
            title,
            font=title_font,
            fill=text,
        )
        title_bounds = draw.textbbox((0, 0), title, font=title_font)
        overlay_bboxes["title"] = [
            content_left + title_bounds[0],
            y + title_bounds[1],
            content_left + title_bounds[2],
            y + title_bounds[3],
        ]
        y += (title_bounds[3] - title_bounds[1]) + math.ceil(20 * layout_scale)

    if metric_ids:
        gap = math.ceil(18 * layout_scale)
        available = content_right - content_left - gap * (len(metric_ids) - 1)
        metric_card_width = available // len(metric_ids)
        metric_card_height = math.ceil(116 * layout_scale)
        for index, claim_id in enumerate(metric_ids):
            left = content_left + index * (metric_card_width + gap)
            box = (left, y, left + metric_card_width, y + metric_card_height)
            draw.rounded_rectangle(
                box,
                radius=math.ceil(22 * layout_scale),
                fill=panel,
                outline=(45, 61, 82),
                width=math.ceil(2 * layout_scale),
            )
            overlay_bboxes["metrics"].append(list(box))
            _centered_text(
                draw,
                box,
                claims[claim_id],
                size=metric_font_px,
                color=text,
                bold=True,
            )
        y += metric_card_height + math.ceil(22 * layout_scale)

    for claim_id in footer_ids:
        line = claims[claim_id]
        footer_font = L.pick_font(line, footer_font_px, False)
        _require_single_line_fit(
            draw,
            line,
            footer_font,
            content_right - content_left,
            "overlay footer",
        )
        draw.text(
            (content_left, y),
            line,
            font=footer_font,
            fill=muted,
        )
        footer_bounds = draw.textbbox((0, 0), line, font=footer_font)
        overlay_bboxes["footers"].append(
            [
                content_left + footer_bounds[0],
                y + footer_bounds[1],
                content_left + footer_bounds[2],
                y + footer_bounds[3],
            ]
        )
        y += (footer_bounds[3] - footer_bounds[1]) + math.ceil(12 * layout_scale)

    disclosure_right = content_right
    disclosure_bottom = card_bottom - math.ceil(17 * layout_scale)
    disclosure_box = (
        disclosure_right - disclosure_width,
        disclosure_bottom - disclosure_height,
        disclosure_right,
        disclosure_bottom,
    )
    disclosure_text_box = (
        disclosure_box[0] + disclosure_horizontal_padding,
        disclosure_box[1] + disclosure_vertical_padding,
        disclosure_box[0]
        + disclosure_horizontal_padding
        + disclosure_bounds[2]
        - disclosure_bounds[0],
        disclosure_box[1]
        + disclosure_vertical_padding
        + disclosure_bounds[3]
        - disclosure_bounds[1],
    )
    required_disclosure_gap = math.ceil(12 * layout_scale)
    if (
        disclosure_box[0] < content_left
        or disclosure_box[1] < panel_top + math.ceil(8 * layout_scale)
        or y > disclosure_box[1] - required_disclosure_gap
    ):
        raise ComposeError("overlay content exceeds the deterministic panel")
    overlay_bboxes["disclosure"] = list(disclosure_box)
    draw.rounded_rectangle(
        disclosure_box,
        radius=(
            disclosure_height // 2
            if len(disclosure_lines) == 1
            else math.ceil(19 * layout_scale)
        ),
        fill=accent,
    )
    draw.multiline_text(
        (
            disclosure_box[0]
            + disclosure_horizontal_padding
            - disclosure_bounds[0],
            disclosure_box[1]
            + disclosure_vertical_padding
            - disclosure_bounds[1],
        ),
        disclosure,
        font=disclosure_font,
        fill=(9, 15, 26),
        spacing=disclosure_line_spacing,
        align="left",
    )

    output_path.parent.mkdir(parents=True, exist_ok=True)
    rendered_text = [claims[claim_id] for claim_id in ordered_ids] + [disclosure]
    text_probe = "\n".join(rendered_text)
    contract_digest = hashlib.sha256(
        _canonical(
            {
                "generation_spec_sha256": spec.digest(),
                "overlay_spec": overlay,
            }
        ).encode("utf-8")
    ).hexdigest()
    metadata = {
        "render_spec_version": "1.0",
        "render_kind": "generated-hybrid",
        "title": claims[title_id] if title_id is not None else claims[ordered_ids[0]],
        "source": "",
        "timestamp": "",
        "render_spec_sha256": contract_digest,
        "content_bbox": json.dumps(
            [card_left, card_top, card_right, card_bottom],
            separators=(",", ":"),
        ),
        "card_bbox": json.dumps(
            [card_left, card_top, card_right - 1, card_bottom - 1],
            separators=(",", ":"),
        ),
        "canvas_background_color": _color_hex(background),
        "background_color": _color_hex(background),
        "foreground_color": _color_hex(text),
        "cjk_required": "true" if V.contains_cjk(text_probe) else "false",
        "cjk_sample": V.cjk_sample(text_probe),
        "font_path": V.resolve_font_path(text_probe),
        "source_binding_status": "generation-contract-bound",
        "source_binding_warning": (
            "original-payload traceability is validated by the generated-media "
            "release validator, not by the compositor"
        ),
        "traceability_status": "unverified",
        "min_title_font_px": str(title_font_px),
        "min_body_font_px": str(metric_font_px),
        "min_metadata_font_px": str(footer_font_px),
        "tg_watch_artifact": "generated-hybrid-v1",
        "generation_spec_sha256": spec.digest(),
        "generated_candidate_sha256": actual_candidate_hash,
        "overlay_spec_sha256": hashlib.sha256(
            _canonical(overlay).encode("utf-8")
        ).hexdigest(),
        "overlay_claim_ids": json.dumps(list(ordered_ids), separators=(",", ":")),
        "ai_disclosure": disclosure,
        "ai_disclosure_font_px": str(disclosure_font_px),
        "ai_disclosure_line_count": str(len(disclosure_lines)),
        "ai_disclosure_bbox": json.dumps(list(disclosure_box), separators=(",", ":")),
        "ai_disclosure_text_bbox": json.dumps(
            list(disclosure_text_box),
            separators=(",", ":"),
        ),
        "overlay_element_bboxes": json.dumps(
            overlay_bboxes,
            ensure_ascii=False,
            sort_keys=True,
            separators=(",", ":"),
        ),
        "text_truncated": "false",
    }
    pnginfo = PngImagePlugin.PngInfo()
    for key, value in metadata.items():
        pnginfo.add_text(key, value)
    canvas.save(output_path, format="PNG", optimize=True, pnginfo=pnginfo)
    return output_path


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Add source-bound deterministic text to an AI editorial image."
    )
    parser.add_argument("--image", required=True, type=Path)
    parser.add_argument("--generation-spec", required=True, type=Path)
    parser.add_argument("--overlay", required=True, type=Path)
    parser.add_argument("--out", required=True, type=Path)
    return parser


def main(argv: Optional[Sequence[str]] = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        compose(args.image, args.generation_spec, args.overlay, args.out)
    except (ComposeError, OSError, KeyError, TypeError, ValueError) as exc:
        raise SystemExit("compose_editorial: %s" % exc)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
