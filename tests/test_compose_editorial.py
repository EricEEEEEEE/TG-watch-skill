from __future__ import annotations

import copy
import hashlib
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

from PIL import Image, ImageDraw, PngImagePlugin


ROOT = Path(__file__).resolve().parents[1]
SCRIPTS = ROOT / "scripts"
sys.path.insert(0, str(SCRIPTS))

from compose_editorial import ComposeError, compose  # noqa: E402
from generation_spec import (  # noqa: E402
    ContentPartition,
    SceneBeat,
    StyleBible,
    TruthContract,
    compile_model_facing_fields,
    model_entity_occurrence_fields,
)
from validate_visual import validate_mobile_previews, validate_visual  # noqa: E402


def _sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _spec() -> dict:
    spec = {
        "version": "1.0",
        "representation_role": "hybrid",
        "kind": "illustrated-infographic",
        "aspect_ratio": "1:1",
        "prompt": "A text-free symbolic filtering mechanism with a focused output.",
        "negative_prompt": "No text, numbers, faces, logos, flags, or locations.",
        "candidate_count": 2,
        "max_generation_rounds": 2,
        "truth_contract": {
            "claims": [
                {
                    "id": "title",
                    "text": "信号漏斗（合成示例）",
                    "source_paths": ["$.title"],
                    "risk": "descriptive",
                    "depiction_permission": "text-only",
                },
                {
                    "id": "input",
                    "text": "输入：17",
                    "source_paths": ["$.counts.input"],
                    "risk": "exact",
                    "role": "metric",
                    "depiction_permission": "text-only",
                },
                {
                    "id": "kept",
                    "text": "保留：1",
                    "source_paths": ["$.counts.kept"],
                    "risk": "exact",
                    "role": "metric",
                    "depiction_permission": "text-only",
                },
                {
                    "id": "summary",
                    "text": "多源噪声经过筛选后形成单一方向。",
                    "source_paths": ["$.summary"],
                    "risk": "descriptive",
                    "depiction_permission": "metaphor-source",
                    "allowed_entities": [
                        "signal funnel",
                        "central lens",
                        "single beam",
                    ],
                },
            ],
            "metaphors": [
                {
                    "id": "funnel",
                    "meaning": "聚焦光束象征筛选后的清晰方向。",
                    "source_claim_ids": ["summary"],
                    "must_not_imply": ["真实地点", "真实事件"],
                }
            ],
            "forbidden_depictions": ["文字或数字", "真实人物", "真实地点"],
            "required_disclosures": ["AI插画"],
            "documentary_boundaries": ["不得表现为新闻现场照片"],
        },
        "content_partition": {
            "native_text_claim_ids": ["summary"],
            "deterministic_overlay_claim_ids": ["title", "input", "kept"],
            "generated_metaphor_ids": ["funnel"],
            "allowed_shared_claim_ids": [],
        },
        "scene_beats": [
            {
                "id": "scene",
                "description": "A signal funnel receives fragments; its central lens emits a single beam.",
                "metaphor_ids": ["funnel"],
                "depiction_mode": "editorial",
            }
        ],
        "text_policy": {
            "in_model_text": "forbidden",
            "deterministic_overlay_claim_ids": ["title", "input", "kept"],
            "disclosure": "AI插画",
        },
        "layout": {"mode": "single-panel", "panel_count": 1, "safe_margin_pct": 6},
        "style_bible": {
            "style": "flat editorial vector illustration",
            "palette": ["navy", "amber", "cyan"],
            "continuity_keys": ["central instrument", "focused output"],
        },
        "model_entity_inventory": [
            {
                "surface": surface,
                "metaphor_id": "funnel",
                "source_claim_id": "summary",
                "entity_class": "symbol",
                "authorization_source_paths": [],
            }
            for surface in ("signal funnel", "central lens", "single beam")
        ],
        "reference_assets": [],
        "required_capabilities": [
            "llm_planner",
            "image_generator",
            "vision_critic",
            "ocr",
        ],
        "sensitivity": "standard",
        "tone": "neutral",
        "latency_budget_ms": 120000,
        "minimum_complementarity_score": 70,
        "minimum_mobile_score": 70,
    }
    fields = compile_model_facing_fields(
        prompt=spec["prompt"],
        negative_prompt=spec["negative_prompt"],
        truth_contract=TruthContract.from_dict(spec["truth_contract"]),
        content_partition=ContentPartition.from_dict(spec["content_partition"]),
        scene_beats=tuple(
            SceneBeat.from_dict(item) for item in spec["scene_beats"]
        ),
        style_bible=StyleBible.from_dict(spec["style_bible"]),
    )
    canonical = json.dumps(
        fields,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
    )
    spec["model_entity_audit"] = {
        "audited_model_fields": fields,
        "detected_entities": [
            {
                "surface": surface,
                "entity_class": "symbol",
                "occurrence_fields": list(
                    model_entity_occurrence_fields(fields, surface)
                ),
                "field_metaphor_bindings": {
                    label: "funnel"
                    for label in model_entity_occurrence_fields(fields, surface)
                    if label != "negative_prompt"
                },
            }
            for surface in ("signal funnel", "central lens", "single beam")
        ],
        "input_sha256": hashlib.sha256(canonical.encode("utf-8")).hexdigest(),
        "provenance": {
            "execution_mode": "mock",
            "provider": "fixture-entity-review",
            "model": "fixture-ner",
            "run_id": "fixture-entity-run-001",
        },
    }
    return spec


class ComposeEditorialTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temp = tempfile.TemporaryDirectory()
        self.work = Path(self.temp.name)
        self.image = self.work / "candidate.png"
        Image.new("RGB", (800, 800), (24, 40, 64)).save(self.image)
        self.overlay = {
            "version": "1.0",
            "source_candidate_sha256": _sha256(self.image),
            "title_claim_id": "title",
            "metric_claim_ids": ["input", "kept"],
            "footer_claim_ids": [],
            "output_width": 960,
            "accent": "#f4b942",
        }

    def tearDown(self) -> None:
        self.temp.cleanup()

    def test_composes_exact_claims_and_embeds_provenance(self) -> None:
        output = self.work / "final.png"
        compose(self.image, _spec(), self.overlay, output)
        self.assertTrue(output.is_file())
        with Image.open(output) as rendered:
            self.assertEqual(rendered.size, (960, 960))
            self.assertEqual(rendered.info["tg_watch_artifact"], "generated-hybrid-v1")
            self.assertEqual(
                json.loads(rendered.info["overlay_claim_ids"]),
                ["title", "input", "kept"],
            )
            self.assertEqual(rendered.info["generated_candidate_sha256"], _sha256(self.image))
            self.assertEqual(rendered.info["ai_disclosure"], "AI插画")

    def test_composes_exact_four_line_disclosure_without_omission(self) -> None:
        disclosure = "AI插画\n关键事实由代码叠加\n不得推断因果\n不得推断价值"
        spec = copy.deepcopy(_spec())
        spec["truth_contract"]["required_disclosures"] = [disclosure]
        spec["text_policy"]["disclosure"] = disclosure
        output = self.work / "final-four-line-disclosure.png"
        rendered_disclosures = []
        original_multiline_text = ImageDraw.ImageDraw.multiline_text

        def record_multiline_text(draw, xy, value, *args, **kwargs):
            rendered_disclosures.append(value)
            return original_multiline_text(draw, xy, value, *args, **kwargs)

        with patch.object(
            ImageDraw.ImageDraw,
            "multiline_text",
            new=record_multiline_text,
        ):
            compose(self.image, spec, self.overlay, output)

        self.assertEqual(rendered_disclosures, [disclosure])
        with Image.open(output) as rendered:
            self.assertEqual(rendered.info["ai_disclosure"], disclosure)
            self.assertEqual(rendered.info["ai_disclosure_line_count"], "4")
            self.assertEqual(
                int(rendered.info["ai_disclosure_font_px"]),
                40,
            )
            disclosure_box = json.loads(rendered.info["ai_disclosure_bbox"])
            disclosure_text_box = json.loads(
                rendered.info["ai_disclosure_text_bbox"]
            )
            element_boxes = json.loads(rendered.info["overlay_element_bboxes"])
            self.assertEqual(element_boxes["disclosure"], disclosure_box)
            self.assertLess(disclosure_box[0], disclosure_text_box[0])
            self.assertLess(disclosure_box[1], disclosure_text_box[1])
            self.assertLess(disclosure_text_box[2], disclosure_box[2])
            self.assertLess(disclosure_text_box[3], disclosure_box[3])

    def test_rejects_disclosure_with_more_than_four_explicit_lines(self) -> None:
        disclosure = "AI插画\n关键事实由代码叠加\n不得推断因果\n不得推断价值\n第五行"
        spec = copy.deepcopy(_spec())
        spec["truth_contract"]["required_disclosures"] = [disclosure]
        spec["text_policy"]["disclosure"] = disclosure

        with self.assertRaisesRegex(ComposeError, "at most four lines"):
            compose(self.image, spec, self.overlay, self.work / "five-lines.png")

    def test_rejects_two_line_disclosure_when_either_line_is_too_wide(self) -> None:
        disclosure = "AI插画\n" + "过宽内容" * 80
        spec = copy.deepcopy(_spec())
        spec["truth_contract"]["required_disclosures"] = [disclosure]
        spec["text_policy"]["disclosure"] = disclosure

        with self.assertRaisesRegex(
            ComposeError,
            "AI disclosure line 2 does not fit without truncation",
        ):
            compose(self.image, spec, self.overlay, self.work / "overwide-line.png")

    def test_composes_declared_landscape_aspect_ratio(self) -> None:
        spec = copy.deepcopy(_spec())
        spec["aspect_ratio"] = "16:9"
        overlay = dict(self.overlay)
        overlay["output_width"] = 1280
        output = self.work / "final-16x9.png"

        compose(self.image, spec, overlay, output)

        with Image.open(output) as rendered:
            self.assertEqual(rendered.size, (1280, 720))
        artifact = validate_visual(output, allow_unverified=True)
        self.assertTrue(artifact["ok"], artifact)
        mobile = validate_mobile_previews(output, self.work / "mobile-16x9")
        self.assertTrue(mobile["ok"], mobile)

    def test_2400px_typography_and_three_footers_do_not_overlap(self) -> None:
        spec = copy.deepcopy(_spec())
        footer_ids = []
        for index in range(3):
            claim_id = "footer%d" % index
            footer_ids.append(claim_id)
            spec["truth_contract"]["claims"].append(
                {
                    "id": claim_id,
                    "text": "来源脚注 %d" % (index + 1),
                    "source_paths": ["$.footer%d" % index],
                    "risk": "exact",
                    "role": "fact",
                    "depiction_permission": "text-only",
                }
            )
        overlay_ids = ["title", "input", "kept"] + footer_ids
        spec["content_partition"]["deterministic_overlay_claim_ids"] = overlay_ids
        spec["text_policy"]["deterministic_overlay_claim_ids"] = overlay_ids
        overlay = dict(self.overlay)
        overlay["output_width"] = 2400
        overlay["footer_claim_ids"] = footer_ids
        output = self.work / "final-2400.png"

        compose(self.image, spec, overlay, output)

        with Image.open(output) as rendered:
            boxes = json.loads(rendered.info["overlay_element_bboxes"])
        vertical_groups = [
            boxes["title"],
            [
                min(item[0] for item in boxes["metrics"]),
                min(item[1] for item in boxes["metrics"]),
                max(item[2] for item in boxes["metrics"]),
                max(item[3] for item in boxes["metrics"]),
            ],
            *boxes["footers"],
            boxes["disclosure"],
        ]
        for upper, lower in zip(vertical_groups, vertical_groups[1:]):
            self.assertLessEqual(upper[3], lower[1], (upper, lower))

    def test_rejects_arbitrary_or_missing_overlay_claims(self) -> None:
        overlay = dict(self.overlay)
        overlay["metric_claim_ids"] = ["input"]
        with self.assertRaisesRegex(ComposeError, "every deterministic overlay claim"):
            compose(self.image, _spec(), overlay, self.work / "missing.png")

    def test_rejects_candidate_hash_mismatch(self) -> None:
        overlay = dict(self.overlay)
        overlay["source_candidate_sha256"] = "0" * 64
        with self.assertRaisesRegex(ComposeError, "SHA-256"):
            compose(self.image, _spec(), overlay, self.work / "bad.png")

    def test_rejects_non_hybrid_generation_spec(self) -> None:
        spec = copy.deepcopy(_spec())
        spec["representation_role"] = "editorial"
        spec["kind"] = "editorial-illustration"
        with self.assertRaisesRegex(ValueError, "use hybrid representation"):
            compose(self.image, spec, self.overlay, self.work / "editorial.png")

    def test_rejects_overlay_copy_that_would_be_truncated(self) -> None:
        spec = copy.deepcopy(_spec())
        spec["truth_contract"]["claims"][1]["text"] = "极长指标" * 80
        with self.assertRaisesRegex(ComposeError, "without truncation"):
            compose(self.image, spec, self.overlay, self.work / "truncated.png")

    def test_mobile_gate_passes_real_1200px_composite_and_disclosure_floor(self) -> None:
        overlay = dict(self.overlay)
        overlay["output_width"] = 1200
        output = self.work / "final-1200.png"
        compose(self.image, _spec(), overlay, output)

        artifact = validate_visual(output, allow_unverified=True)
        self.assertTrue(artifact["ok"], artifact)
        mobile = validate_mobile_previews(output, self.work / "mobile")
        self.assertTrue(mobile["ok"], mobile)
        self.assertEqual(mobile["required_widths"], [320, 375, 390, 430])

        with Image.open(output) as rendered:
            disclosure_font_px = int(rendered.info["ai_disclosure_font_px"])
            self.assertEqual(disclosure_font_px, 40)
            self.assertGreaterEqual(disclosure_font_px * 320 / rendered.width, 9.5)
            self.assertEqual(int(rendered.info["min_metadata_font_px"]), 36)
        self.assertGreaterEqual(
            mobile["results"]["320"]["display_font_px"]["metadata"],
            9.5,
        )

    def test_mobile_gate_rejects_composite_claiming_the_old_30px_floor(self) -> None:
        overlay = dict(self.overlay)
        overlay["output_width"] = 1200
        output = self.work / "final-1200.png"
        compose(self.image, _spec(), overlay, output)

        attacked = self.work / "old-30px-floor.png"
        with Image.open(output) as rendered:
            pixels = rendered.convert("RGB")
            metadata = PngImagePlugin.PngInfo()
            for key, value in rendered.info.items():
                if isinstance(value, (str, int, float)):
                    metadata.add_text(str(key), str(value))
            metadata.add_text("min_metadata_font_px", "30")
            pixels.save(attacked, format="PNG", pnginfo=metadata)

        mobile = validate_mobile_previews(attacked, self.work / "attacked-mobile")
        self.assertFalse(mobile["ok"])
        self.assertFalse(
            mobile["results"]["320"]["checks"]["metadata_readability"]
        )
        self.assertIn(
            "320px metadata_readability failed",
            mobile["results"]["320"]["errors"],
        )


if __name__ == "__main__":
    unittest.main()
