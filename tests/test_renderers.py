import copy
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from PIL import Image, ImageDraw, PngImagePlugin


ROOT = Path(__file__).resolve().parents[1]
SCRIPTS = ROOT / "scripts"
sys.path.insert(0, str(SCRIPTS))

import make_contact_sheet  # noqa: E402
from inspect_visual_semantics import inspect_payload  # noqa: E402
import render_chart  # noqa: E402
import render_map  # noqa: E402
import render_visual as V  # noqa: E402
import validate_visual  # noqa: E402
from visual_spec import ArtDirection, VisualSpec  # noqa: E402


def render_spec(kind, data, title=None):
    return {
        "version": "1.0",
        "kind": kind,
        "title": title or f"{kind.title()} 视觉",
        "subtitle": "Deterministic fixture",
        "theme": "light",
        "data": data,
        "meta": {"source": "unit fixture", "timestamp": "2026-07-23 10:00 SGT"},
    }


def visual_decision(grammar, headline, answer, evidence, *, intent, modality="image"):
    if modality == "video":
        scores = {"text": 40, "image": 65, "video": 90}
        fallback = ["video", "image", "text"]
    else:
        scores = {"text": 50, "image": 80, "video": 20}
        fallback = ["image", "text"]
    roles = []
    for item in evidence:
        role = item["role"]
        if role not in roles:
            roles.append(role)
    return {
        "schema_version": "1.0",
        "primary_question": "What does the supplied evidence show?",
        "headline": headline,
        "answer": answer,
        "semantic_roles": roles or ["scalar"],
        "intents": [intent],
        "evidence": evidence,
        "scores": scores,
        "selected_modality": modality,
        "fallback_chain": fallback,
        "selection_reason": "Fixture score selects the audited renderer.",
        "grammar": grammar,
        "feature_gate": {"rich_messages": False, "images": True, "videos": True},
        "warnings": [],
    }


class RendererTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.work = Path(self.temp.name)

    def tearDown(self):
        self.temp.cleanup()

    def test_all_static_render_kinds_produce_valid_png(self):
        cases = {
            "hero": {
                "value": "Operational",
                "value_label": "CURRENT STATE",
                "context": "Caller supplied context for the single dominant value.",
                "status": "Verified input",
            },
            "anchor": {
                "current": 92,
                "anchors": [
                    {"label": "Fair", "value": 100, "primary": True},
                    {"label": "Floor", "value": 80},
                ],
                "bands": [{"label": "Value zone", "low": 78, "high": 105}],
                "prefix": "$",
            },
            "threshold": {
                "value": 72,
                "thresholds": [
                    {"label": "Watch", "value": 80},
                    {"label": "Limit", "value": 95},
                ],
                "domain": [0, 100],
                "suffix": "%",
                "status": "Caller supplied state",
            },
            "comparison": {
                "items": [
                    {"label": "Alpha", "value": 12},
                    {"label": "Beta", "value": 28},
                    {"label": "Gamma", "value": 19},
                ],
                "unit": "ms",
            },
            "ranking": {
                "items": [
                    {"label": "One", "value": 4},
                    {"label": "Two", "value": 9},
                    {"label": "Three", "value": 6},
                ]
            },
            "trend": {
                "points": [
                    {"label": "09:00", "value": 10},
                    {"label": "10:00", "value": 14},
                    {"label": "11:00", "value": 12},
                    {"label": "12:00", "value": 18},
                ],
                "unit": "req/s",
            },
            "timeline": {
                "events": [
                    {"time": "09:00", "label": "Observed", "note": "Input event"},
                    {"time": "09:05", "label": "Changed", "note": "Input state change"},
                    {"time": "09:08", "label": "Current", "note": "Latest supplied state"},
                ]
            },
            "composition": {
                "items": [
                    {"label": "Compute", "value": 55},
                    {"label": "Storage", "value": 30},
                    {"label": "Network", "value": 15},
                ],
                "suffix": "%",
            },
            "uncertainty": {
                "estimate": 50,
                "intervals": [
                    {"label": "Likely", "low": 44, "high": 58},
                    {"label": "Wide", "low": 36, "high": 66},
                ],
                "unit": "ms",
            },
            "network": {
                "nodes": [
                    {"id": "a", "label": "Collector"},
                    {"id": "b", "label": "Processor"},
                    {"id": "c", "label": "Telegram"},
                    {"id": "d", "label": "Archive"},
                ],
                "edges": [
                    {"source": "a", "target": "b", "label": "input"},
                    {"source": "b", "target": "c", "label": "output"},
                    {"source": "b", "target": "d"},
                ],
            },
            "point": {
                "points": [
                    {"label": "Primary", "lat": 1.300, "lon": 103.850},
                    {"label": "Reference", "lat": 1.315, "lon": 103.870},
                ]
            },
            "route": {
                "points": [
                    {"label": "Start", "lat": 1.290, "lon": 103.850},
                    {"label": "Middle", "lat": 1.305, "lon": 103.875},
                    {"label": "End", "lat": 1.335, "lon": 103.910},
                ]
            },
            "radius": {
                "center": {"label": "Center", "lat": 1.300, "lon": 103.850},
                "radius_km": 4,
                "points": [
                    {"label": "A", "lat": 1.315, "lon": 103.860},
                    {"label": "B", "lat": 1.285, "lon": 103.835},
                ],
            },
        }
        outputs = []
        for kind, data in cases.items():
            with self.subTest(kind=kind):
                spec = render_spec(kind, data)
                output = self.work / f"{kind}.png"
                self.assertEqual(V.render(spec, output), output)
                result = validate_visual.validate_visual(
                    output,
                    spec,
                    allow_unverified=True,
                )
                self.assertTrue(result["ok"], result)
                self.assertTrue(result["checks"]["mobile_typography"])
                self.assertEqual(result["metadata"]["render_kind"], kind)
                self.assertEqual(int(result["metadata"]["min_title_font_px"]), V.MIN_TITLE_FONT)
                self.assertEqual(int(result["metadata"]["min_body_font_px"]), V.MIN_BODY_FONT)
                self.assertEqual(int(result["metadata"]["min_metadata_font_px"]), V.MIN_METADATA_FONT)
                outputs.append(output)

        sheet = self.work / "contact-sheet.png"
        make_contact_sheet.make_contact_sheet(outputs, sheet, columns=3)
        with Image.open(sheet) as image:
            self.assertEqual(image.format, "PNG")
            self.assertEqual(image.info["artifact_kind"], "contact-sheet")
            self.assertEqual(image.info["item_count"], str(len(outputs)))

        mobile = validate_visual.validate_mobile_previews(
            outputs[0],
            self.work / "mobile-static",
        )
        self.assertTrue(mobile["ok"], mobile)
        self.assertEqual(mobile["required_widths"], [320, 375, 390, 430])
        self.assertEqual(mobile["preview_count"], 4)
        for width in mobile["required_widths"]:
            preview = mobile["results"][str(width)]
            self.assertTrue(preview["ok"], preview)
            self.assertEqual(preview["size"][0], width)
            self.assertTrue(preview["checks"]["actual_pixel_content"])
            self.assertTrue(preview["checks"]["actual_safe_margin"])
            self.assertTrue(preview["checks"]["metadata_readability"])
            self.assertGreaterEqual(
                preview["display_font_px"]["metadata"],
                9.5,
            )
            self.assertEqual(preview["font_floor_px"]["metadata"], 9.5)
            with Image.open(preview["path"]) as image:
                self.assertEqual(image.width, width)

    def test_sequence_produces_meaningful_animated_gif(self):
        spec = render_spec(
            "sequence",
            {
                "frames": [
                    {"label": "Start", "value": 10, "note": "Initial supplied value"},
                    {"label": "Crossing", "value": 20, "note": "Middle supplied value"},
                    {"label": "End", "value": 35, "note": "Final supplied value"},
                ],
                "threshold": 20,
                "unit": "%",
                "start_label": "Observed",
                "end_label": "Latest",
            },
        )
        output = self.work / "sequence.gif"
        V.render(spec, output)
        result = validate_visual.validate_visual(
            output,
            spec,
            allow_unverified=True,
        )
        self.assertTrue(result["ok"], result)
        self.assertEqual(result["format"], "GIF")
        self.assertEqual(result["frames"], 3)
        self.assertTrue(result["checks"]["first_last_distinct"])
        self.assertEqual(result["metadata"]["first_frame_label"], "Start")
        self.assertEqual(result["metadata"]["last_frame_label"], "End")
        self.assertTrue(result["checks"]["motion_duration"])
        self.assertTrue(result["checks"]["static_fallbacks"])
        self.assertTrue(result["checks"]["motion_threshold_marker"])
        self.assertTrue(result["checks"]["motion_threshold_encoding"])
        self.assertEqual(result["metadata"]["motion_threshold_visible"], "true")
        self.assertTrue((self.work / "sequence-poster.png").is_file())
        self.assertTrue((self.work / "sequence-final.png").is_file())
        poster_result = validate_visual.validate_visual(
            self.work / "sequence-poster.png",
            spec,
            allow_unverified=True,
        )
        self.assertTrue(poster_result["ok"], poster_result)
        self.assertTrue(poster_result["checks"]["motion_threshold_encoding"])
        mobile = validate_visual.validate_mobile_previews(
            output,
            self.work / "mobile-sequence",
        )
        self.assertTrue(mobile["ok"], mobile)
        self.assertEqual(mobile["preview_count"], 4)
        for width in mobile["required_widths"]:
            preview = mobile["results"][str(width)]
            self.assertEqual(preview["format"], "GIF")
            self.assertEqual(preview["frames"], 3)
            self.assertTrue(preview["checks"]["animation_preserved"])
            with Image.open(preview["path"]) as image:
                self.assertEqual(image.width, width)
                self.assertEqual(image.n_frames, 3)

    def test_motion_bundle_consumes_each_state_by_parent_or_exact_descendant(self):
        frames = [
            {"label": "Start", "value": 10, "note": "Initial"},
            {"label": "Crossing", "value": 20, "note": "Middle"},
            {"label": "End", "value": 35, "note": "Final"},
        ]
        payload = {
            "title": "State replay",
            "summary": "Three source-bound states",
            "frames": frames,
            "other_frames": [
                {"label": "Other A", "value": 1, "note": "Unrelated"},
                {"label": "Other B", "value": 2, "note": "Unrelated"},
                {"label": "Other C", "value": 3, "note": "Unrelated"},
            ],
            "source": "unit fixture",
            "timestamp": "2026-07-23 10:00 SGT",
        }
        decision = inspect_payload(
            payload,
            primary_question="How does state evolve?",
            art_direction=ArtDirection(
                motion_is_meaningful=True,
                motion_state_path="$.frames",
            ),
        ).to_dict()
        for index, frame in enumerate(frames):
            for key, value in frame.items():
                role = "scalar" if key == "value" else "status"
                if role not in decision["semantic_roles"]:
                    decision["semantic_roles"].append(role)
                decision["evidence"].append(
                    {
                        "label": "Frame %d %s" % (index + 1, key),
                        "value": str(value),
                        "role": role,
                        "source_path": "$.frames[%d].%s" % (index, key),
                        "source_value_json": json.dumps(
                            value,
                            ensure_ascii=False,
                            sort_keys=True,
                            separators=(",", ":"),
                        ),
                        "representation_authority": "source",
                    }
                )
        decision = VisualSpec.from_dict(decision).to_dict()
        render = render_spec("sequence", {"frames": frames}, title=payload["title"])
        render["subtitle"] = payload["summary"]
        render["source_bindings"] = {
            "title": {
                "inputs": ["$.title"],
                "operation": "copy",
                "verified_result": payload["title"],
            },
            "subtitle": {
                "inputs": ["$.summary"],
                "operation": "copy",
                "verified_result": payload["summary"],
            },
            "meta.source": {"source_path": "$.source"},
            "meta.timestamp": {"source_path": "$.timestamp"},
        }
        for index, frame in enumerate(frames):
            for key in frame:
                render["source_bindings"][
                    "data.frames[%d].%s" % (index, key)
                ] = {"source_path": "$.frames[%d].%s" % (index, key)}
        bundle = {"visual_spec": decision, "render_spec": render}
        self.assertEqual(V.load_render_spec(bundle)["kind"], "sequence")

        unrelated = copy.deepcopy(bundle)
        next(
            item
            for item in unrelated["visual_spec"]["evidence"]
            if item["source_path"] == "$.other_frames"
        )["role"] = "sequence"
        if "sequence" not in unrelated["visual_spec"]["semantic_roles"]:
            unrelated["visual_spec"]["semantic_roles"].append("sequence")
        unrelated["render_spec"]["data"]["frames"] = payload["other_frames"]
        unrelated["render_spec"]["source_bindings"] = {
            key: value
            for key, value in unrelated["render_spec"]["source_bindings"].items()
            if not key.startswith("data.frames")
        }
        unrelated["render_spec"]["source_bindings"]["data.frames"] = {
            "source_path": "$.other_frames"
        }
        with self.assertRaisesRegex(
            V.RenderSpecError,
            "MotionAdmission source states are not consumed",
        ):
            V.load_render_spec(unrelated)

        laundered = copy.deepcopy(unrelated)
        laundered["render_spec"]["meta"]["source"] = frames
        laundered["render_spec"]["source_bindings"]["meta.source"] = {
            "source_path": "$.frames"
        }
        with self.assertRaisesRegex(
            V.RenderSpecError,
            "meta.source must be a JSON string",
        ):
            V.load_render_spec(laundered)

    def test_mobile_gate_rejects_a_metadata_only_blank_card(self):
        spec = render_spec("hero", {"value": "Operational"})
        source = self.work / "source.png"
        V.render(spec, source)
        with Image.open(source) as image:
            metadata = {
                str(key): str(value)
                for key, value in image.info.items()
                if isinstance(value, (str, int, float))
            }
            blank = Image.new(
                "RGB",
                image.size,
                validate_visual._rgb(metadata["canvas_background_color"]),
            )
        draw = ImageDraw.Draw(blank)
        draw.rectangle(
            tuple(json.loads(metadata["card_bbox"])),
            fill=validate_visual._rgb(metadata["background_color"]),
        )
        info = PngImagePlugin.PngInfo()
        for key, value in metadata.items():
            info.add_text(key, value)
        blank_path = self.work / "metadata-only.png"
        blank.save(blank_path, format="PNG", pnginfo=info)
        mobile = validate_visual.validate_mobile_previews(
            blank_path,
            self.work / "mobile-blank",
        )
        self.assertFalse(mobile["ok"])
        self.assertTrue(
            any(
                not result["checks"]["actual_pixel_content"]
                for result in mobile["results"].values()
            )
        )

    def test_bundle_validates_modality_grammar_and_evidence_bindings(self):
        render = render_spec(
            "anchor",
            {
                "current": 92,
                "anchors": [{"label": "Fair", "value": 100, "primary": True}],
                "prefix": "$",
            },
        )
        render["source_bindings"] = {
            "title": {
                "inputs": ["$.display.title"],
                "operation": "copy",
                "verified_result": render["title"],
            },
            "subtitle": {
                "inputs": ["$.display.subtitle"],
                "operation": "copy",
                "verified_result": render["subtitle"],
            },
            "data.current": {"source_path": "$.price.current"},
            "data.anchors[0].label": {"source_path": "$.price.anchor.label"},
            "data.anchors[0].value": {"jsonpath": "$.price.anchor.value"},
            "data.anchors[0].primary": {"source_path": "$.price.anchor.primary"},
            "data.prefix": {"source_path": "$.price.currency_symbol"},
            "meta.source": {"source_path": "$.source"},
            "meta.timestamp": {"source_path": "$.timestamp"},
        }
        decision = visual_decision(
            "value-band",
            render["title"],
            render["subtitle"],
            [
                {
                    "label": "Title",
                    "value": render["title"],
                    "role": "category",
                    "source_path": "$.display.title",
                },
                {
                    "label": "Subtitle",
                    "value": render["subtitle"],
                    "role": "status",
                    "source_path": "$.display.subtitle",
                },
                {"label": "Current", "value": "92", "role": "scalar", "source_path": "$.price.current"},
                {"label": "Fair", "value": "100", "role": "anchor", "source_path": "$.price.anchor.value"},
                {"label": "Fair label", "value": "Fair", "role": "category", "source_path": "$.price.anchor.label"},
                {"label": "Primary", "value": "true", "role": "status", "source_path": "$.price.anchor.primary"},
                {"label": "Currency", "value": "$", "role": "unit", "source_path": "$.price.currency_symbol"},
                {"label": "Source", "value": "unit fixture", "role": "source", "source_path": "$.source"},
                {
                    "label": "Timestamp",
                    "value": "2026-07-23 10:00 SGT",
                    "role": "time",
                    "source_path": "$.timestamp",
                },
            ],
            intent="value_anchor",
        )
        bundle = {"visual_spec": decision, "render_spec": render}
        output = self.work / "bundle.png"
        V.render(bundle, output)
        result = validate_visual.validate_visual(output, bundle)
        self.assertTrue(result["ok"], result)
        self.assertEqual(result["metadata"]["source_binding_status"], "verified")
        self.assertTrue(result["checks"]["artifact_pixels_match_spec"])
        self.assertIn("visual_spec_sha256", result["metadata"])
        self.assertIn("source_bindings_sha256", result["metadata"])

        forged_pixels = self.work / "bundle-forged-pixels.png"
        with Image.open(output) as image:
            pixels = image.convert("RGB")
            metadata = {
                str(key): str(value)
                for key, value in image.info.items()
                if isinstance(value, (str, int, float))
            }
        ImageDraw.Draw(pixels).rectangle((500, 500, 540, 540), fill=(255, 0, 0))
        pnginfo = PngImagePlugin.PngInfo()
        for key, value in metadata.items():
            pnginfo.add_text(key, value)
        pixels.save(forged_pixels, format="PNG", pnginfo=pnginfo)
        forged_result = validate_visual.validate_visual(forged_pixels, bundle)
        self.assertFalse(forged_result["ok"])
        self.assertFalse(forged_result["checks"]["artifact_pixels_match_spec"])

        wrong_modality = copy.deepcopy(bundle)
        wrong_modality["visual_spec"]["selected_modality"] = "text"
        with self.assertRaisesRegex(V.RenderSpecError, "selected_modality"):
            V.load_render_spec(wrong_modality)

        wrong_grammar = copy.deepcopy(bundle)
        wrong_grammar["visual_spec"]["grammar"] = "ranked-bars"
        wrong_grammar["visual_spec"]["intents"] = ["ranking"]
        with self.assertRaisesRegex(V.RenderSpecError, "maps to"):
            V.load_render_spec(wrong_grammar)

        unknown_grammar = copy.deepcopy(bundle)
        unknown_grammar["visual_spec"]["grammar"] = "invented-raster"
        with self.assertRaisesRegex(V.RenderSpecError, "invalid VisualSpec"):
            V.load_render_spec(unknown_grammar)

        bad_binding = copy.deepcopy(bundle)
        bad_binding["render_spec"]["source_bindings"]["data.current"] = {
            "source_path": "$.not.evidence"
        }
        with self.assertRaisesRegex(V.RenderSpecError, "absent from VisualSpec evidence"):
            V.load_render_spec(bad_binding)

        mismatched_value = copy.deepcopy(bundle)
        current_evidence = next(
            item
            for item in mismatched_value["visual_spec"]["evidence"]
            if item["source_path"] == "$.price.current"
        )
        current_evidence["value"] = "93"
        with self.assertRaisesRegex(V.RenderSpecError, "direct binding value mismatch"):
            V.load_render_spec(mismatched_value)

        missing_leaf = copy.deepcopy(bundle)
        del missing_leaf["render_spec"]["source_bindings"]["data.anchors[0].value"]
        with self.assertRaisesRegex(
            V.RenderSpecError,
            "trust evidence is not consumed|factual leaves missing",
        ):
            V.load_render_spec(missing_leaf)

    def test_bundle_without_bindings_is_rejected(self):
        bundle = {
            "visual_spec": visual_decision(
                "threshold-bullet",
                "Threshold 视觉",
                "Deterministic fixture",
                [
                    {"label": "Value", "value": "5", "role": "scalar", "source_path": "$.value"},
                    {"label": "Limit", "value": "10", "role": "threshold", "source_path": "$.limit"},
                ],
                intent="threshold_distance",
            ),
            "render_spec": render_spec(
                "threshold",
                {"value": 5, "threshold": 10, "domain": [0, 12]},
            ),
        }
        with self.assertRaisesRegex(V.RenderSpecError, "source_bindings is required"):
            V.render(bundle, self.work / "missing-bindings.png")

    def test_typed_evidence_bindings_do_not_coerce_json_scalar_types(self):
        cases = (
            ('"001"', "001", 1),
            ('"true"', "true", True),
            ('"null"', "null", None),
        )
        for source_value_json, display_value, rendered_value in cases:
            with self.subTest(source_value_json=source_value_json):
                decision = {
                    "evidence": [
                        {
                            "source_path": "$.value",
                            "value": display_value,
                            "source_value_json": source_value_json,
                        }
                    ]
                }
                render = {
                    "data": {"value": rendered_value},
                    "source_bindings": {
                        "data.value": {"source_path": "$.value"}
                    },
                }
                with self.assertRaisesRegex(
                    V.RenderSpecError,
                    "direct binding value mismatch",
                ):
                    V._validate_source_bindings(render, decision)

        numeric_decision = {
            "evidence": [
                {
                    "source_path": "$.value",
                    "value": "1",
                    "source_value_json": "1",
                }
            ]
        }
        numeric_render = {
            "data": {"value": 1.0},
            "source_bindings": {
                "data.value": {"source_path": "$.value"}
            },
        }
        status, _ = V._validate_source_bindings(
            numeric_render,
            numeric_decision,
        )
        self.assertEqual(status, "verified")

        derived_string_number = {
            "evidence": [
                {
                    "source_path": "$.value",
                    "value": "001",
                    "source_value_json": '"001"',
                }
            ]
        }
        derived_render = {
            "data": {"value": 1},
            "source_bindings": {
                "data.value": {
                    "inputs": ["$.value"],
                    "operation": "sum",
                    "verified_result": 1,
                }
            },
        }
        with self.assertRaisesRegex(
            V.RenderSpecError,
            "JSON-number inputs",
        ):
            V._validate_source_bindings(
                derived_render,
                derived_string_number,
            )

    def test_typed_numeric_derivation_allows_only_exact_decimal_serialization(self):
        decision = {
            "evidence": [
                {
                    "source_path": "$.current",
                    "value": "3210",
                    "source_value_json": "3210",
                    "role": "scalar",
                },
                {
                    "source_path": "$.anchor",
                    "value": "3261",
                    "source_value_json": "3261",
                    "role": "anchor",
                },
                {
                    "source_path": "$.unit",
                    "value": "%",
                    "source_value_json": '"%"',
                    "role": "unit",
                },
            ]
        }
        exact = "-1.563937442502299908003679853"
        render = {
            "kind": "anchor",
            "data": {"delta_text": exact, "suffix": "%"},
            "meta": {},
            "source_bindings": {
                "data.delta_text": {
                    "inputs": ["$.current", "$.anchor"],
                    "operation": "percent_delta",
                    "verified_result": exact,
                },
                "data.suffix": {"source_path": "$.unit"},
            },
        }
        status, _ = V._validate_source_bindings(render, decision)
        self.assertEqual(status, "verified")

        forged = copy.deepcopy(render)
        forged["data"]["delta_text"] = "-1.5639374425023"
        forged["source_bindings"]["data.delta_text"][
            "verified_result"
        ] = "-1.5639374425023"
        with self.assertRaisesRegex(
            V.RenderSpecError,
            "verified_result mismatch",
        ):
            V._validate_source_bindings(forged, decision)

        reversed_order = copy.deepcopy(render)
        reversed_value = V.execute_binding_operation(
            "percent_delta",
            [3261, 3210],
            strict_json_types=True,
        )
        reversed_order["data"]["delta_text"] = reversed_value
        reversed_order["source_bindings"]["data.delta_text"] = {
            "inputs": ["$.anchor", "$.current"],
            "operation": "percent_delta",
            "verified_result": reversed_value,
        }
        with self.assertRaises(V.RenderSpecError):
            V._validate_source_bindings(reversed_order, decision)

    def test_all_noncommutative_numeric_operations_require_semantic_order(self):
        decision = {
            "evidence": [
                {
                    "source_path": "$.current",
                    "value": "20",
                    "source_value_json": "20",
                    "role": "scalar",
                },
                {
                    "source_path": "$.previous",
                    "value": "10",
                    "source_value_json": "10",
                    "role": "scalar",
                },
            ]
        }
        for operation in (
            "delta",
            "ratio",
            "percent_delta",
            "format_percent_delta",
        ):
            with self.subTest(operation=operation):
                case_decision = copy.deepcopy(decision)
                computed = V.execute_binding_operation(
                    operation,
                    [20, 10],
                    strict_json_types=True,
                )
                data = {"delta_text": computed}
                if operation == "percent_delta":
                    data["suffix"] = "%"
                render = {
                    "kind": "anchor",
                    "data": data,
                    "meta": {},
                    "source_bindings": {
                        "data.delta_text": {
                            "inputs": ["$.current", "$.previous"],
                            "operation": operation,
                            "verified_result": computed,
                        }
                    },
                }
                if operation == "percent_delta":
                    case_decision["evidence"].append(
                        {
                            "source_path": "$.unit",
                            "value": "%",
                            "source_value_json": '"%"',
                            "role": "unit",
                        }
                    )
                    render["source_bindings"]["data.suffix"] = {
                        "source_path": "$.unit"
                    }
                status, _ = V._validate_source_bindings(render, case_decision)
                self.assertEqual(status, "verified")

                reversed_value = V.execute_binding_operation(
                    operation,
                    [10, 20],
                    strict_json_types=True,
                )
                reversed_render = copy.deepcopy(render)
                reversed_render["data"]["delta_text"] = reversed_value
                reversed_render["source_bindings"]["data.delta_text"] = {
                    "inputs": ["$.previous", "$.current"],
                    "operation": operation,
                    "verified_result": reversed_value,
                }
                with self.assertRaisesRegex(V.RenderSpecError, "must preserve"):
                    V._validate_source_bindings(reversed_render, case_decision)

        custom_decision = {
            "evidence": [
                {"source_path": "$.api.a", "value": 20, "role": "scalar"},
                {"source_path": "$.api.b", "value": 10, "role": "scalar"},
            ]
        }
        custom_render = {
            "kind": "anchor",
            "data": {"delta_text": 10},
            "meta": {},
            "source_bindings": {
                "data.delta_text": {
                    "inputs": ["$.api.a", "$.api.b"],
                    "operation": "delta",
                    "verified_result": 10,
                }
            },
        }
        status, _ = V._validate_source_bindings(custom_render, custom_decision)
        self.assertEqual(status, "verified")

    def test_format_percent_delta_keeps_currency_values_and_percent_output(self):
        decision = visual_decision(
            "value-band",
            "Anchor",
            "",
            [
                {"label": "Title", "value": "Anchor", "role": "category", "source_path": "$.title"},
                {"label": "Current", "value": 92, "unit": "USD", "role": "scalar", "source_path": "$.current"},
                {"label": "Fair", "value": 100, "unit": "USD", "role": "anchor", "source_path": "$.anchor"},
                {"label": "Unit", "value": "USD", "role": "unit", "source_path": "$.unit"},
            ],
            intent="value_anchor",
        )
        render = render_spec(
            "anchor",
            {"current": 92, "anchor": 100, "delta_text": "-8%", "unit": "USD"},
            title="Anchor",
        )
        render["subtitle"] = ""
        render["meta"] = {}
        render["source_bindings"] = {
            "title": {"inputs": ["$.title"], "operation": "copy", "verified_result": "Anchor"},
            "data.current": {"source_path": "$.current"},
            "data.anchor": {"source_path": "$.anchor"},
            "data.delta_text": {
                "inputs": ["$.current", "$.anchor"],
                "operation": "format_percent_delta",
                "verified_result": "-8%",
            },
            "data.unit": {"source_path": "$.unit"},
        }
        bundle = {"visual_spec": decision, "render_spec": render}
        loaded = V.load_render_spec(bundle)
        self.assertEqual(loaded["data"]["delta_text"], "-8%")
        output = self.work / "currency-anchor-percent-delta.png"
        V.render(bundle, output)
        self.assertTrue(output.is_file())

        docs = "\n".join(
            (ROOT / path).read_text(encoding="utf-8")
            for path in (
                "references/decision-engine.md",
                "references/anchor-price-card.md",
                "references/rendering.md",
            )
        )
        self.assertNotIn("data.delta_pct", docs)
        self.assertIn("format_percent_delta", docs)

    def test_ordered_structural_operations_preserve_direction(self):
        route_decision = visual_decision(
            "route-map",
            "Route",
            "",
            [
                {"label": "Title", "value": "Route", "role": "category", "source_path": "$.title"},
                {"label": "Origin", "value": {"lat": 1, "lon": 2}, "role": "geo_point", "source_path": "$.origin"},
                {"label": "Destination", "value": {"lat": 3, "lon": 4}, "role": "geo_point", "source_path": "$.destination"},
            ],
            intent="distance_route",
        )
        route_points = V.execute_binding_operation(
            "endpoint_points",
            [{"lat": 1, "lon": 2}, {"lat": 3, "lon": 4}],
        )
        route = render_spec("route", {"points": route_points}, title="Route")
        route["subtitle"] = ""
        route["meta"] = {}
        route["source_bindings"] = {
            "title": {"inputs": ["$.title"], "operation": "copy", "verified_result": "Route"},
            "data.points": {
                "inputs": ["$.origin", "$.destination"],
                "operation": "endpoint_points",
                "verified_result": route_points,
            },
        }
        canonical_route = {"visual_spec": route_decision, "render_spec": route}
        self.assertEqual(V.load_render_spec(canonical_route)["kind"], "route")

        reversed_route = copy.deepcopy(canonical_route)
        reversed_points = V.execute_binding_operation(
            "endpoint_points",
            [{"lat": 3, "lon": 4}, {"lat": 1, "lon": 2}],
        )
        reversed_route["render_spec"]["data"]["points"] = reversed_points
        reversed_route["render_spec"]["source_bindings"]["data.points"] = {
            "inputs": ["$.destination", "$.origin"],
            "operation": "endpoint_points",
            "verified_result": reversed_points,
        }
        with self.assertRaisesRegex(V.RenderSpecError, "preserve origin"):
            V.load_render_spec(reversed_route)

        custom_route = copy.deepcopy(canonical_route)
        for datum in custom_route["visual_spec"]["evidence"]:
            if datum["source_path"] == "$.origin":
                datum["source_path"] = "$.api.a"
            elif datum["source_path"] == "$.destination":
                datum["source_path"] = "$.api.b"
        custom_route["render_spec"]["source_bindings"]["data.points"]["inputs"] = [
            "$.api.a",
            "$.api.b",
        ]
        self.assertEqual(V.load_render_spec(custom_route)["kind"], "route")

        change_decision = visual_decision(
            "aligned-bars",
            "Change",
            "",
            [
                {"label": "Title", "value": "Change", "role": "category", "source_path": "$.title"},
                {"label": "Categories", "value": ["A"], "role": "category", "source_path": "$.categories"},
                {"label": "Previous", "value": [10], "role": "series", "source_path": "$.previous_values"},
                {"label": "Current", "value": [20], "role": "series", "source_path": "$.current_values"},
            ],
            intent="before_after",
        )
        change_items = V.execute_binding_operation(
            "before_after_items",
            [["A"], [10], [20]],
        )
        change = render_spec("comparison", {"items": change_items}, title="Change")
        change["subtitle"] = ""
        change["meta"] = {}
        change["source_bindings"] = {
            "title": {"inputs": ["$.title"], "operation": "copy", "verified_result": "Change"},
            "data.items": {
                "inputs": ["$.categories", "$.previous_values", "$.current_values"],
                "operation": "before_after_items",
                "verified_result": change_items,
            },
        }
        canonical_change = {"visual_spec": change_decision, "render_spec": change}
        self.assertEqual(V.load_render_spec(canonical_change)["kind"], "comparison")

        reversed_change = copy.deepcopy(canonical_change)
        reversed_items = V.execute_binding_operation(
            "before_after_items",
            [["A"], [20], [10]],
        )
        reversed_change["render_spec"]["data"]["items"] = reversed_items
        reversed_change["render_spec"]["source_bindings"]["data.items"] = {
            "inputs": ["$.categories", "$.current_values", "$.previous_values"],
            "operation": "before_after_items",
            "verified_result": reversed_items,
        }
        with self.assertRaisesRegex(V.RenderSpecError, "preserve previous"):
            V.load_render_spec(reversed_change)

        custom_change = copy.deepcopy(canonical_change)
        for datum in custom_change["visual_spec"]["evidence"]:
            if datum["source_path"] == "$.previous_values":
                datum["source_path"] = "$.api.a"
            elif datum["source_path"] == "$.current_values":
                datum["source_path"] = "$.api.b"
        custom_change["render_spec"]["source_bindings"]["data.items"]["inputs"] = [
            "$.categories",
            "$.api.a",
            "$.api.b",
        ]
        self.assertEqual(V.load_render_spec(custom_change)["kind"], "comparison")

    def test_sequence_endpoint_labels_cannot_be_reversed(self):
        frames = [
            {"label": "One", "value": 1},
            {"label": "Two", "value": 2},
            {"label": "Three", "value": 3},
        ]
        payload = {
            "title": "Sequence",
            "frames": frames,
            "start_label": "Observed",
            "end_label": "Latest",
        }
        decision = inspect_payload(
            payload,
            primary_question="How does state evolve?",
            art_direction=ArtDirection(
                motion_is_meaningful=True,
                motion_state_path="$.frames",
            ),
        ).to_dict()
        next(
            datum
            for datum in decision["evidence"]
            if datum["source_path"] == "$.frames"
        )["role"] = "sequence"
        if "sequence" not in decision["semantic_roles"]:
            decision["semantic_roles"].append("sequence")
        decision = VisualSpec.from_dict(decision).to_dict()
        render = render_spec(
            "sequence",
            {
                "frames": frames,
                "start_label": "Observed",
                "end_label": "Latest",
            },
            title="Sequence",
        )
        render["subtitle"] = ""
        render["meta"] = {}
        render["source_bindings"] = {
            "title": {"inputs": ["$.title"], "operation": "copy", "verified_result": "Sequence"},
            "data.frames": {"source_path": "$.frames"},
            "data.start_label": {"source_path": "$.start_label"},
            "data.end_label": {"source_path": "$.end_label"},
        }
        bundle = {"visual_spec": decision, "render_spec": render}
        self.assertEqual(V.load_render_spec(bundle)["kind"], "sequence")

        swapped = copy.deepcopy(bundle)
        swapped["render_spec"]["data"]["start_label"] = "Latest"
        swapped["render_spec"]["data"]["end_label"] = "Observed"
        swapped["render_spec"]["source_bindings"]["data.start_label"] = {
            "inputs": ["$.end_label"],
            "operation": "copy",
            "verified_result": "Latest",
        }
        swapped["render_spec"]["source_bindings"]["data.end_label"] = {
            "inputs": ["$.start_label"],
            "operation": "copy",
            "verified_result": "Observed",
        }
        with self.assertRaisesRegex(V.RenderSpecError, "reverses sequence label slot"):
            V.load_render_spec(swapped)

    def test_render_hierarchy_exactly_matches_visual_spec(self):
        decision = visual_decision(
            "hero-card",
            "Main signal",
            "Secondary detail",
            [
                {"label": "Title", "value": "Main signal", "role": "category", "source_path": "$.title"},
                {"label": "Summary", "value": "Secondary detail", "role": "category", "source_path": "$.summary"},
                {"label": "Value", "value": 10, "role": "scalar", "source_path": "$.value"},
            ],
            intent="state",
        )
        render = render_spec("hero", {"value": 10}, title="Main signal")
        render["subtitle"] = "Secondary detail"
        render["meta"] = {}
        render["source_bindings"] = {
            "title": {"inputs": ["$.title"], "operation": "copy", "verified_result": "Main signal"},
            "subtitle": {"inputs": ["$.summary"], "operation": "copy", "verified_result": "Secondary detail"},
            "data.value": {"source_path": "$.value"},
        }
        canonical = {"visual_spec": decision, "render_spec": render}
        self.assertEqual(V.load_render_spec(canonical)["kind"], "hero")

        swapped = copy.deepcopy(canonical)
        swapped["render_spec"]["title"] = "Secondary detail"
        swapped["render_spec"]["subtitle"] = "Main signal"
        swapped["render_spec"]["source_bindings"]["title"] = {
            "inputs": ["$.summary"],
            "operation": "copy",
            "verified_result": "Secondary detail",
        }
        swapped["render_spec"]["source_bindings"]["subtitle"] = {
            "inputs": ["$.title"],
            "operation": "copy",
            "verified_result": "Main signal",
        }
        with self.assertRaisesRegex(V.RenderSpecError, "VisualSpec.headline"):
            V.load_render_spec(swapped)

    def test_binding_schema_authority_units_and_types_fail_closed(self):
        decision = {
            "evidence": [
                {
                    "source_path": "$.value",
                    "value": "10",
                    "source_value_json": "10",
                    "representation_authority": "source",
                    "unit": "kg",
                },
                {
                    "source_path": "$.unit",
                    "value": "USD",
                    "source_value_json": '"USD"',
                    "representation_authority": "source",
                },
            ]
        }
        render = {
            "data": {"value": 10, "unit": "USD"},
            "source_bindings": {
                "data.value": {"source_path": "$.value"},
                "data.unit": {"source_path": "$.unit"},
            },
        }
        with self.assertRaisesRegex(V.RenderSpecError, "conflicts with source unit"):
            V._validate_source_bindings(render, decision)

        for forged_binding in (
            {"source_path": "$.value", "jsonpath": "$.value"},
            {"source_path": "$.value", "operation": "copy"},
            {"source_path": "$.value", "verified_result": 10},
            {"inputs": ["$.value"], "operation": "copy", "verified_result": 10, "formula": "x"},
        ):
            forged = {
                "data": {"value": 10},
                "source_bindings": {"data.value": forged_binding},
            }
            with self.subTest(binding=forged_binding):
                with self.assertRaisesRegex(V.RenderSpecError, "exactly"):
                    V._validate_source_bindings(forged, decision)

        audit_only = copy.deepcopy(decision)
        audit_only["evidence"][0]["representation_authority"] = "audit-only"
        audit_render = {
            "data": {"value": 10},
            "source_bindings": {"data.value": {"source_path": "$.value"}},
        }
        with self.assertRaisesRegex(V.RenderSpecError, "audit-only"):
            V._validate_source_bindings(audit_render, audit_only)

        with self.assertRaisesRegex(V.RenderSpecError, "must be a JSON number"):
            V.normalize_render_spec(
                render_spec(
                    "comparison",
                    {
                        "items": [
                            {"label": "A", "value": "001"},
                            {"label": "B", "value": "002"},
                        ]
                    },
                )
            )

    def test_quantitative_display_uses_exactly_one_unit_affix(self):
        conflicting = render_spec(
            "comparison",
            {
                "items": [
                    {"label": "A", "value": 10},
                    {"label": "B", "value": 20},
                ],
                "unit": "USD",
                "suffix": "%",
            },
        )
        with self.assertRaisesRegex(V.RenderSpecError, "one unit affix"):
            V.load_render_spec(conflicting)

        route = render_spec(
            "route",
            {
                "points": [
                    {"label": "A", "lat": 1, "lon": 2},
                    {"label": "B", "lat": 3, "lon": 4},
                ],
                "distance": 10,
                "unit": "mi",
                "distance_unit": "km",
            },
        )
        with self.assertRaisesRegex(V.RenderSpecError, "one unit affix"):
            V.load_render_spec(route)

    def test_semantic_roles_cannot_launder_into_wrong_targets(self):
        unit_decision = visual_decision(
            "aligned-bars",
            "A vs B",
            "",
            [
                {
                    "label": "Title",
                    "value": "A vs B",
                    "role": "category",
                    "source_path": "$.title",
                },
                {
                    "label": "Categories",
                    "value": '["A","B"]',
                    "role": "category",
                    "source_path": "$.categories",
                },
                {
                    "label": "Values",
                    "value": "[10,20]",
                    "role": "series",
                    "source_path": "$.values",
                },
                {
                    "label": "Unit",
                    "value": "USD",
                    "role": "unit",
                    "source_path": "$.unit",
                },
            ],
            intent="comparison",
        )
        unit_render = render_spec(
            "comparison",
            {
                "items": [
                    {"label": "A", "value": 10},
                    {"label": "B", "value": 20},
                ]
            },
            title="A vs B",
        )
        unit_render["subtitle"] = ""
        unit_render["meta"] = {"source": "USD"}
        unit_render["source_bindings"] = {
            "title": {
                "inputs": ["$.title"],
                "operation": "copy",
                "verified_result": "A vs B",
            },
            "data.items": {
                "inputs": ["$.categories", "$.values"],
                "operation": "zip_items",
                "verified_result": unit_render["data"]["items"],
            },
            "meta.source": {"source_path": "$.unit"},
        }
        with self.assertRaisesRegex(V.RenderSpecError, "unit evidence"):
            V.load_render_spec(
                {"visual_spec": unit_decision, "render_spec": unit_render}
            )

        copied_unit_title = copy.deepcopy(unit_render)
        copied_unit_title["title"] = "USD"
        copied_unit_title["meta"] = {}
        copied_unit_title["source_bindings"]["title"] = {
            "inputs": ["$.unit"],
            "operation": "copy",
            "verified_result": "USD",
        }
        copied_unit_title["source_bindings"].pop("meta.source")
        copied_unit_decision = copy.deepcopy(unit_decision)
        copied_unit_decision["headline"] = "USD"
        with self.assertRaisesRegex(V.RenderSpecError, "unit evidence"):
            V.load_render_spec(
                {
                    "visual_spec": copied_unit_decision,
                    "render_spec": copied_unit_title,
                }
            )

        anchor_decision = visual_decision(
            "value-band",
            "Price vs fair",
            "",
            [
                {
                    "label": "Title",
                    "value": "Price vs fair",
                    "role": "category",
                    "source_path": "$.title",
                },
                {
                    "label": "Current",
                    "value": "92",
                    "role": "scalar",
                    "source_path": "$.current_price",
                },
                {
                    "label": "Fair",
                    "value": "100",
                    "role": "anchor",
                    "source_path": "$.fair_value",
                },
            ],
            intent="value_anchor",
        )
        anchor_render = render_spec(
            "anchor",
            {"current": 100, "anchor": 92},
            title="Price vs fair",
        )
        anchor_render["subtitle"] = ""
        anchor_render["meta"] = {}
        anchor_render["source_bindings"] = {
            "title": {
                "inputs": ["$.title"],
                "operation": "copy",
                "verified_result": "Price vs fair",
            },
            "data.current": {"source_path": "$.fair_value"},
            "data.anchor": {"source_path": "$.current_price"},
        }
        with self.assertRaisesRegex(V.RenderSpecError, "semantic target 'data.current'"):
            V.load_render_spec(
                {"visual_spec": anchor_decision, "render_spec": anchor_render}
            )

        copied_anchor_subtitle = copy.deepcopy(anchor_render)
        copied_anchor_subtitle["data"] = {"current": 92, "anchor": 100}
        copied_anchor_subtitle["subtitle"] = "100"
        copied_anchor_subtitle["source_bindings"]["data.current"] = {
            "source_path": "$.current_price"
        }
        copied_anchor_subtitle["source_bindings"]["data.anchor"] = {
            "source_path": "$.fair_value"
        }
        copied_anchor_subtitle["source_bindings"]["subtitle"] = {
            "inputs": ["$.fair_value"],
            "operation": "copy",
            "verified_result": "100",
        }
        copied_anchor_decision = copy.deepcopy(anchor_decision)
        copied_anchor_decision["answer"] = "100"
        with self.assertRaisesRegex(V.RenderSpecError, "semantic target 'subtitle'"):
            V.load_render_spec(
                {
                    "visual_spec": copied_anchor_decision,
                    "render_spec": copied_anchor_subtitle,
                }
            )

        map_decision = visual_decision(
            "point-map",
            "Point",
            "",
            [
                {
                    "label": "Title",
                    "value": "Point",
                    "role": "category",
                    "source_path": "$.title",
                },
                {
                    "label": "Latitude",
                    "value": "1.23",
                    "role": "category",
                    "source_path": "$.point.lat",
                },
                {
                    "label": "Longitude",
                    "value": "103.4",
                    "role": "geo_point",
                    "source_path": "$.point.lon",
                },
                {
                    "label": "Label",
                    "value": "A",
                    "role": "category",
                    "source_path": "$.point.label",
                },
            ],
            intent="geo_location",
        )
        map_decision["schema_version"] = "2.0"
        typed_map_values = {
            "$.title": "Point",
            "$.point.lat": 1.23,
            "$.point.lon": 103.4,
            "$.point.label": "A",
        }
        for item in map_decision["evidence"]:
            item["source_value_json"] = json.dumps(
                typed_map_values[item["source_path"]],
                ensure_ascii=False,
                sort_keys=True,
                separators=(",", ":"),
            )
            item["representation_authority"] = "source"
        map_render = render_spec(
            "point",
            {"points": [{"label": "A", "lat": 1.23, "lon": 103.4}]},
            title="Point",
        )
        map_render["subtitle"] = ""
        map_render["meta"] = {}
        map_render["source_bindings"] = {
            "title": {
                "inputs": ["$.title"],
                "operation": "copy",
                "verified_result": "Point",
            },
            "data.points[0].label": {"source_path": "$.point.label"},
            "data.points[0].lat": {"source_path": "$.point.lat"},
            "data.points[0].lon": {"source_path": "$.point.lon"},
        }
        with self.assertRaisesRegex(V.RenderSpecError, "data.points\[0\].lat"):
            V.load_render_spec(
                {"visual_spec": map_decision, "render_spec": map_render}
            )

    def test_composite_rows_require_source_proven_associations(self):
        evidence = [
            {
                "label": "Title",
                "value": "A vs B",
                "role": "category",
                "source_path": "$.title",
            },
            {
                "label": "A label",
                "value": "A",
                "role": "category",
                "source_path": "$.items[0].label",
            },
            {
                "label": "A value",
                "value": "10",
                "role": "scalar",
                "source_path": "$.items[0].value",
            },
            {
                "label": "B label",
                "value": "B",
                "role": "category",
                "source_path": "$.items[1].label",
            },
            {
                "label": "B value",
                "value": "99",
                "role": "scalar",
                "source_path": "$.items[1].value",
            },
        ]
        decision = visual_decision(
            "aligned-bars", "A vs B", "", evidence, intent="comparison"
        )
        render = render_spec(
            "comparison",
            {"items": [{"label": "A", "value": 10}, {"label": "B", "value": 99}]},
            title="A vs B",
        )
        render["subtitle"] = ""
        render["meta"] = {}
        render["source_bindings"] = {
            "title": {
                "inputs": ["$.title"],
                "operation": "copy",
                "verified_result": "A vs B",
            },
            "data.items[0].label": {"source_path": "$.items[0].label"},
            "data.items[0].value": {"source_path": "$.items[0].value"},
            "data.items[1].label": {"source_path": "$.items[1].label"},
            "data.items[1].value": {"source_path": "$.items[1].value"},
        }
        self.assertEqual(
            V.load_render_spec(
                {"visual_spec": decision, "render_spec": render}
            )["kind"],
            "comparison",
        )

        permuted = copy.deepcopy(render)
        permuted["data"]["items"] = [
            {"label": "A", "value": 99},
            {"label": "B", "value": 10},
        ]
        permuted["source_bindings"]["data.items[0].value"] = {
            "source_path": "$.items[1].value"
        }
        permuted["source_bindings"]["data.items[1].value"] = {
            "source_path": "$.items[0].value"
        }
        with self.assertRaisesRegex(V.RenderSpecError, "share one source record"):
            V.load_render_spec(
                {"visual_spec": decision, "render_spec": permuted}
            )

        reused = copy.deepcopy(render)
        reused["data"]["items"][1] = {"label": "A", "value": 10}
        reused["source_bindings"]["data.items[1].label"] = {
            "source_path": "$.items[0].label"
        }
        reused["source_bindings"]["data.items[1].value"] = {
            "source_path": "$.items[0].value"
        }
        with self.assertRaisesRegex(
            V.RenderSpecError,
            "source index is permuted|also consumed by semantic target",
        ):
            V.load_render_spec(
                {"visual_spec": decision, "render_spec": reused}
            )

    def test_object_items_compiles_a_trusted_numeric_mapping_end_to_end(self):
        decision = inspect_payload(
            {"title": "Scores", "metrics": {"B": 20, "A": 10}},
            primary_question="Show the top items ranking",
            trusted_semantic_paths=("$.metrics",),
        ).to_dict()
        items = [{"label": "A", "value": 10}, {"label": "B", "value": 20}]
        render = render_spec("ranking", {"items": items}, title="Scores")
        render["subtitle"] = ""
        render["meta"] = {}
        render["source_bindings"] = {
            "title": {
                "inputs": ["$.title"],
                "operation": "copy",
                "verified_result": "Scores",
            },
            "data.items": {
                "inputs": ["$.metrics"],
                "operation": "object_items",
                "verified_result": items,
            },
        }
        bundle = {"visual_spec": decision, "render_spec": render}
        self.assertEqual(V.load_render_spec(bundle)["kind"], "ranking")
        output = self.work / "object-items.png"
        V.render(bundle, output)
        self.assertTrue(output.is_file())

    def test_hidden_targets_and_reused_scalars_cannot_satisfy_coverage(self):
        with self.assertRaisesRegex(V.RenderSpecError, "renderer-ignored fields"):
            V.normalize_render_spec(
                render_spec(
                    "anchor",
                    {"current": 92, "anchor": 100, "hidden_fair": 100},
                )
            )

        evidence = [
            {"label": "Title", "value": "A vs B", "role": "category", "source_path": "$.title"},
            {"label": "A label", "value": "A", "role": "category", "source_path": "$.label_a"},
            {"label": "B label", "value": "B", "role": "category", "source_path": "$.label_b"},
            {"label": "A", "value": "10", "role": "scalar", "source_path": "$.a"},
            {"label": "B", "value": "99", "role": "scalar", "source_path": "$.b"},
        ]
        decision = visual_decision(
            "aligned-bars", "A vs B", "", evidence, intent="comparison"
        )
        render = render_spec(
            "comparison",
            {"items": [{"label": "A", "value": 10}, {"label": "B", "value": 10}]},
            title="A vs B",
        )
        render["subtitle"] = ""
        render["meta"] = {}
        render["source_bindings"] = {
            "title": {"inputs": ["$.title"], "operation": "copy", "verified_result": "A vs B"},
            "data.items[0].label": {"source_path": "$.label_a"},
            "data.items[0].value": {"source_path": "$.a"},
            "data.items[1].label": {"source_path": "$.label_b"},
            "data.items[1].value": {"source_path": "$.a"},
        }
        with self.assertRaisesRegex(V.RenderSpecError, "source record|label slot"):
            V.load_render_spec({"visual_spec": decision, "render_spec": render})

    def test_renderer_ignored_top_level_fields_fail_closed(self):
        spec = render_spec("hero", {"value": "Operational"})
        spec["secret_fact"] = "must not hide outside rendered fields"
        with self.assertRaisesRegex(V.RenderSpecError, "top-level fields"):
            V.load_render_spec(spec)
        hidden = render_spec("hero", {"value": "Operational"})
        hidden["_secret_fact"] = "underscore is not a public escape hatch"
        with self.assertRaisesRegex(V.RenderSpecError, "top-level fields"):
            V.load_render_spec(hidden)
        conflicting_alias = render_spec("hero", {"value": "Operational"})
        conflicting_alias["intent"] = "threshold"
        with self.assertRaisesRegex(V.RenderSpecError, "not both"):
            V.load_render_spec(conflicting_alias)

        for internal_key in (
            "_visual_spec",
            "_decision_grammar",
            "_source_binding_status",
            "_source_binding_warning",
            "_legacy_compat_token",
            "_validated_bundle_sha256",
        ):
            forged = render_spec("hero", {"value": "Operational"})
            forged[internal_key] = "verified"
            with self.subTest(internal_key=internal_key):
                with self.assertRaisesRegex(V.RenderSpecError, "top-level fields"):
                    V.load_render_spec(forged)

        cli_forge = render_spec("hero", {"value": "Operational"})
        cli_forge["_source_binding_status"] = "verified"
        source = self.work / "internal-forge.json"
        source.write_text(json.dumps(cli_forge), encoding="utf-8")
        result = subprocess.run(
            [
                sys.executable,
                str(SCRIPTS / "render_visual.py"),
                "--spec",
                str(source),
                "--out",
                str(self.work / "internal-forge.png"),
            ],
            check=False,
            capture_output=True,
            text=True,
        )
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("top-level fields", result.stderr)

    def test_validated_bundle_capability_is_bound_to_contract_bytes(self):
        items = [{"label": "A", "value": 10}, {"label": "B", "value": 20}]
        decision = visual_decision(
            "aligned-bars",
            "Fixture",
            "",
            [
                {"label": "Title", "value": "Fixture", "role": "category", "source_path": "$.title"},
                {"label": "Categories", "value": ["A", "B"], "role": "category", "source_path": "$.categories"},
                {"label": "Values", "value": [10, 20], "role": "series", "source_path": "$.values"},
            ],
            intent="comparison",
        )
        render = render_spec("comparison", {"items": items}, title="Fixture")
        render["subtitle"] = ""
        render["meta"] = {}
        render["source_bindings"] = {
            "title": {
                "inputs": ["$.title"],
                "operation": "copy",
                "verified_result": "Fixture",
            },
            "data.items": {
                "inputs": ["$.categories", "$.values"],
                "operation": "zip_items",
                "verified_result": items,
            },
        }
        bundle = {"visual_spec": decision, "render_spec": render}
        pristine = V.load_render_spec(bundle)
        self.assertEqual(V.load_render_spec(pristine)["kind"], "comparison")

        mutations = (
            lambda value: value["data"]["items"][0].__setitem__("value", 999),
            lambda value: value["data"]["items"].append({"label": "C", "value": 30}),
            lambda value: value["source_bindings"]["data.items"].__setitem__(
                "verified_result", [{"label": "A", "value": 999}]
            ),
            lambda value: value["_visual_spec"].__setitem__("headline", "Forged"),
        )
        for mutate in mutations:
            loaded = V.load_render_spec(copy.deepcopy(bundle))
            mutate(loaded)
            with self.subTest(mutate=mutate):
                with self.assertRaisesRegex(V.RenderSpecError, "mutated after validation"):
                    V.load_render_spec(loaded)

    def test_renderer_alias_branches_are_mutually_exclusive(self):
        cases = (
            render_spec(
                "anchor",
                {
                    "current": 10,
                    "anchors": [{"label": "A", "value": 11}],
                    "anchor": 12,
                },
            ),
            render_spec(
                "threshold",
                {
                    "value": 10,
                    "thresholds": [{"label": "A", "value": 11}],
                    "threshold": 12,
                },
            ),
            render_spec(
                "uncertainty",
                {
                    "estimate": 10,
                    "intervals": [{"label": "A", "low": 8, "high": 12}],
                    "low": 7,
                    "high": 13,
                },
            ),
            render_spec(
                "point",
                {
                    "points": [{"lat": 1, "lon": 2}],
                    "point": {"lat": 3, "lon": 4},
                },
            ),
            render_spec(
                "sequence",
                {
                    "frames": [{"value": 1}, {"value": 2}, {"value": 3}],
                    "points": [{"value": 4}, {"value": 5}, {"value": 6}],
                },
            ),
            render_spec(
                "radius",
                {
                    "center": {"lat": 1, "lon": 2},
                    "radius_km": 3,
                    "radius": 4,
                },
            ),
            render_spec(
                "route",
                {
                    "points": [
                        {"lat": 1, "lon": 2},
                        {"lat": 3, "lon": 4},
                    ],
                    "distance": 10,
                    "distance_label": "10 km",
                },
            ),
        )
        for spec in cases:
            with self.subTest(kind=spec["kind"]):
                with self.assertRaises(V.RenderSpecError):
                    V.load_render_spec(spec)

    def test_nested_aliases_and_typed_controls_fail_closed(self):
        cases = (
            render_spec(
                "point",
                {"point": {"lat": 1, "lon": 2, "lng": 3}},
            ),
            render_spec(
                "point",
                {"point": {"lat": 1, "lon": 2, "label": "A", "name": "B"}},
            ),
            render_spec(
                "point",
                {"point": {"lat": 1, "lon": 2, "x": 2, "y": 1}},
            ),
            render_spec(
                "trend",
                {"points": [{"value": 1, "y": 2}, {"value": 3}]},
            ),
            render_spec(
                "trend",
                {"points": [{"value": 1, "x": 1, "time": "09:00"}, {"value": 2}]},
            ),
            render_spec(
                "timeline",
                {"events": [{"label": "A", "title": "B", "time": "09:00"}]},
            ),
            render_spec(
                "timeline",
                {"events": [{"label": "A", "time": "09:00", "timestamp": "10:00"}]},
            ),
            render_spec(
                "sequence",
                {"frames": [{"label": "A", "title": "B"}, {"value": 2}, {"value": 3}]},
            ),
            render_spec(
                "anchor",
                {"current": 10, "anchor": {"value": 12, "primary": "false"}},
            ),
            render_spec(
                "network",
                {
                    "directed": "false",
                    "nodes": [{"id": "a"}, {"id": "b"}],
                    "edges": [{"source": "a", "target": "b"}],
                },
            ),
            render_spec(
                "comparison",
                {"compact": "false", "items": [{"label": "A", "value": 1}]},
            ),
            render_spec(
                "ranking",
                {"preserve_order": "false", "items": [{"label": "A", "value": 1}]},
            ),
            render_spec("hero", {"value": 1, "domain": [0, 2]}),
            render_spec(
                "composition",
                {"items": [{"label": "A", "value": 1}], "domain": [0, 2]},
            ),
            render_spec("hero", {"value": "92", "prefix": "$"}),
            render_spec("hero", {"value": 92, "value_label": None}),
            render_spec(
                "uncertainty",
                {"estimate": {"value": 50, "label": None}, "low": 40, "high": 60},
            ),
            render_spec(
                "timeline",
                {"events": [{"label": None, "time": "09:00"}]},
            ),
            render_spec(
                "sequence",
                {"frames": [{"value": "1"}, {"value": 2}, {"value": 3}], "unit": "ms"},
            ),
            render_spec(
                "sequence",
                {"frames": [{"value": {}}, {"value": 2}, {"value": 3}]},
            ),
            render_spec(
                "sequence",
                {"frames": [{"value": []}, {"value": 2}, {"value": 3}]},
            ),
        )
        for spec in cases:
            with self.subTest(kind=spec["kind"], data=spec["data"]):
                with self.assertRaises(V.RenderSpecError):
                    V.load_render_spec(spec)

        decision = visual_decision(
            "hero-card",
            "State",
            "",
            [
                {"label": "Title", "value": "State", "role": "category", "source_path": "$.title"},
                {"label": "Value", "value": 10, "role": "scalar", "source_path": "$.value"},
            ],
            intent="state",
        )
        strict_render = render_spec(
            "hero",
            {"value": 10, "value_label": None},
            title="State",
        )
        strict_render["subtitle"] = ""
        strict_render["meta"] = {}
        strict_render["source_bindings"] = {
            "title": {"inputs": ["$.title"], "operation": "copy", "verified_result": "State"},
            "data.value": {"source_path": "$.value"},
        }
        with self.assertRaisesRegex(V.RenderSpecError, "must be a JSON string"):
            V.load_render_spec(
                {"visual_spec": decision, "render_spec": strict_render}
            )

    def test_typed_network_identity_does_not_merge_numbers_and_strings(self):
        mismatch = render_spec(
            "network",
            {
                "nodes": [{"id": 1, "label": "One"}, {"id": 2, "label": "Two"}],
                "edges": [{"source": "1", "target": "2"}],
            },
        )
        with self.assertRaisesRegex(V.RenderSpecError, "unknown node"):
            V.render(mismatch, self.work / "network-id-mismatch.png")

        valid = copy.deepcopy(mismatch)
        valid["data"]["edges"] = [{"source": 1, "target": 2}]
        output = self.work / "network-numeric-ids.png"
        V.render(valid, output)
        self.assertTrue(output.is_file())

    def test_trend_threshold_is_visible_without_replacing_latest_value(self):
        spec = render_spec(
            "trend",
            {
                "points": [
                    {"label": "09:00", "value": 10},
                    {"label": "10:00", "value": 20},
                ],
                "threshold": 100,
            },
        )
        output = self.work / "trend-threshold.png"
        V.render(spec, output)
        with Image.open(output) as image:
            self.assertEqual(image.info["trend_threshold_visible"], "true")
            self.assertTrue(json.loads(image.info["trend_threshold_bbox"]))
            self.assertEqual(float(image.info["trend_latest_value"]), 20.0)

    def test_uncertainty_estimate_label_changes_visible_pixels(self):
        first = render_spec(
            "uncertainty",
            {
                "estimate": {"label": "MODEL A", "value": 50},
                "low": 40,
                "high": 60,
            },
        )
        second = copy.deepcopy(first)
        second["data"]["estimate"]["label"] = "MODEL B"
        first_path = self.work / "estimate-label-a.png"
        second_path = self.work / "estimate-label-b.png"
        V.render(first, first_path)
        V.render(second, second_path)
        with Image.open(first_path) as left, Image.open(second_path) as right:
            self.assertNotEqual(left.convert("RGB").tobytes(), right.convert("RGB").tobytes())

    def test_target_specific_presentation_labels_and_dynamic_interval_labels(self):
        anchor_decision = visual_decision(
            "value-band",
            "Anchor",
            "",
            [
                {"label": "Title", "value": "Anchor", "role": "category", "source_path": "$.title"},
                {"label": "Current", "value": 92, "role": "scalar", "source_path": "$.current"},
                {"label": "Anchor", "value": 100, "role": "anchor", "source_path": "$.anchor"},
            ],
            intent="value_anchor",
        )
        anchor_render = render_spec(
            "anchor",
            {
                "current": 92,
                "current_label": "CURRENT",
                "anchor": 100,
                "anchor_label": "FAIR",
            },
            title="Anchor",
        )
        anchor_render["subtitle"] = ""
        anchor_render["meta"] = {}
        anchor_render["source_bindings"] = {
            "title": {"inputs": ["$.title"], "operation": "copy", "verified_result": "Anchor"},
            "data.current": {"source_path": "$.current"},
            "data.anchor": {"source_path": "$.anchor"},
        }
        anchor_bundle = {"visual_spec": anchor_decision, "render_spec": anchor_render}
        self.assertEqual(V.load_render_spec(anchor_bundle)["kind"], "anchor")

        swapped = copy.deepcopy(anchor_bundle)
        swapped["render_spec"]["data"]["current_label"] = "FAIR"
        swapped["render_spec"]["data"]["anchor_label"] = "CURRENT"
        with self.assertRaisesRegex(V.RenderSpecError, "missing source_bindings"):
            V.load_render_spec(swapped)

        interval_decision = visual_decision(
            "range-band",
            "Forecast",
            "",
            [
                {"label": "Title", "value": "Forecast", "role": "category", "source_path": "$.title"},
                {"label": "Estimate", "value": 50, "role": "scalar", "source_path": "$.estimate"},
                {"label": "Range label", "value": "P80", "role": "category", "source_path": "$.range.label"},
                {"label": "Low", "value": 40, "role": "uncertainty", "source_path": "$.range.low"},
                {"label": "High", "value": 60, "role": "uncertainty", "source_path": "$.range.high"},
            ],
            intent="uncertainty",
        )
        interval_render = render_spec(
            "uncertainty",
            {"estimate": 50, "interval_label": "P80", "low": 40, "high": 60},
            title="Forecast",
        )
        interval_render["subtitle"] = ""
        interval_render["meta"] = {}
        interval_render["source_bindings"] = {
            "title": {"inputs": ["$.title"], "operation": "copy", "verified_result": "Forecast"},
            "data.estimate": {"source_path": "$.estimate"},
            "data.interval_label": {"source_path": "$.range.label"},
            "data.low": {"source_path": "$.range.low"},
            "data.high": {"source_path": "$.range.high"},
        }
        interval_bundle = {
            "visual_spec": interval_decision,
            "render_spec": interval_render,
        }
        self.assertEqual(V.load_render_spec(interval_bundle)["kind"], "uncertainty")

        crossed = copy.deepcopy(interval_bundle)
        for datum in crossed["visual_spec"]["evidence"]:
            if datum["source_path"] == "$.range.label":
                datum["source_path"] = "$.other.label"
        crossed["render_spec"]["source_bindings"]["data.interval_label"] = {
            "source_path": "$.other.label"
        }
        with self.assertRaisesRegex(V.RenderSpecError, "must share one"):
            V.load_render_spec(crossed)

    def test_cartesian_sources_cannot_author_geographic_slots(self):
        decision = visual_decision(
            "point-map",
            "Point",
            "",
            [
                {"label": "Title", "value": "Point", "role": "category", "source_path": "$.title"},
                {"label": "X", "value": 1.2, "role": "geo_point", "source_path": "$.point.x"},
                {"label": "Y", "value": 103.8, "role": "geo_point", "source_path": "$.point.y"},
            ],
            intent="geo_location",
        )
        render = render_spec(
            "point",
            {"point": {"lat": 1.2, "lon": 103.8}},
            title="Point",
        )
        render["subtitle"] = ""
        render["meta"] = {}
        render["source_bindings"] = {
            "title": {"inputs": ["$.title"], "operation": "copy", "verified_result": "Point"},
            "data.point.lat": {"source_path": "$.point.x"},
            "data.point.lon": {"source_path": "$.point.y"},
        }
        with self.assertRaisesRegex(V.RenderSpecError, "coordinate slot"):
            V.load_render_spec({"visual_spec": decision, "render_spec": render})

        custom = {
            "visual_spec": copy.deepcopy(decision),
            "render_spec": copy.deepcopy(render),
        }
        for datum in custom["visual_spec"]["evidence"]:
            if datum["source_path"] == "$.point.x":
                datum["source_path"] = "$.point.a"
            elif datum["source_path"] == "$.point.y":
                datum["source_path"] = "$.point.b"
        custom["render_spec"]["source_bindings"]["data.point.lat"] = {
            "source_path": "$.point.a"
        }
        custom["render_spec"]["source_bindings"]["data.point.lon"] = {
            "source_path": "$.point.b"
        }
        self.assertEqual(V.load_render_spec(custom)["kind"], "point")

    def test_singleton_composites_and_semantic_slots_preserve_source_identity(self):
        def bundle(kind, grammar, intent, data, evidence, bindings):
            decision = visual_decision(
                grammar,
                "Fixture",
                "",
                [
                    {
                        "label": "Title",
                        "value": "Fixture",
                        "role": "category",
                        "source_path": "$.title",
                    },
                    *evidence,
                ],
                intent=intent,
            )
            render = render_spec(kind, data, title="Fixture")
            render["subtitle"] = ""
            render["meta"] = {}
            render["source_bindings"] = {
                "title": {
                    "inputs": ["$.title"],
                    "operation": "copy",
                    "verified_result": "Fixture",
                },
                **bindings,
            }
            return {"visual_spec": decision, "render_spec": render}

        cross_parent_point = bundle(
            "point",
            "point-map",
            "geo_location",
            {"point": {"label": "A", "lat": 1.2, "lon": 103.8}},
            [
                {"label": "Lat", "value": 1.2, "role": "geo_point", "source_path": "$.a.lat"},
                {"label": "Lon", "value": 103.8, "role": "geo_point", "source_path": "$.b.lon"},
                {"label": "Label", "value": "A", "role": "category", "source_path": "$.a.label"},
            ],
            {
                "data.point.lat": {"source_path": "$.a.lat"},
                "data.point.lon": {"source_path": "$.b.lon"},
                "data.point.label": {"source_path": "$.a.label"},
            },
        )
        with self.assertRaisesRegex(V.RenderSpecError, "share one source record"):
            V.load_render_spec(cross_parent_point)

        root_point = bundle(
            "point",
            "point-map",
            "geo_location",
            {"point": {"label": "A", "lat": 1.2, "lon": 103.8}},
            [
                {"label": "Lat", "value": 1.2, "role": "geo_point", "source_path": "$.lat"},
                {"label": "Lon", "value": 103.8, "role": "geo_point", "source_path": "$.lon"},
                {"label": "Label", "value": "A", "role": "category", "source_path": "$.label"},
            ],
            {
                "data.point.lat": {"source_path": "$.lat"},
                "data.point.lon": {"source_path": "$.lon"},
                "data.point.label": {"source_path": "$.label"},
            },
        )
        self.assertEqual(V.load_render_spec(root_point)["kind"], "point")

        swapped_axes = bundle(
            "point",
            "point-map",
            "geo_location",
            {"point": {"label": "A", "lat": 40, "lon": 1.23}},
            [
                {"label": "Lat", "value": 1.23, "role": "geo_point", "source_path": "$.point.lat"},
                {"label": "Lon", "value": 40, "role": "geo_point", "source_path": "$.point.lon"},
                {"label": "Label", "value": "A", "role": "category", "source_path": "$.point.label"},
            ],
            {
                "data.point.lat": {"source_path": "$.point.lon"},
                "data.point.lon": {"source_path": "$.point.lat"},
                "data.point.label": {"source_path": "$.point.label"},
            },
        )
        with self.assertRaisesRegex(V.RenderSpecError, "coordinate slot"):
            V.load_render_spec(swapped_axes)

        nodes = [{"id": "a", "label": "A"}, {"id": "b", "label": "B"}]
        edge_evidence = [
            {"label": "Nodes", "value": nodes, "role": "network", "source_path": "$.nodes"},
            {"label": "From", "value": "a", "role": "network", "source_path": "$.edges[0].source"},
            {"label": "To", "value": "b", "role": "network", "source_path": "$.edges[0].target"},
        ]
        valid_network = bundle(
            "network",
            "node-link",
            "network",
            {"nodes": nodes, "edges": [{"source": "a", "target": "b"}]},
            edge_evidence,
            {
                "data.nodes": {"source_path": "$.nodes"},
                "data.edges[0].source": {"source_path": "$.edges[0].source"},
                "data.edges[0].target": {"source_path": "$.edges[0].target"},
            },
        )
        self.assertEqual(V.load_render_spec(valid_network)["kind"], "network")
        custom_network = copy.deepcopy(valid_network)
        for datum in custom_network["visual_spec"]["evidence"]:
            if datum["source_path"] == "$.edges[0].source":
                datum["source_path"] = "$.edges[0].a"
            elif datum["source_path"] == "$.edges[0].target":
                datum["source_path"] = "$.edges[0].b"
        custom_network["render_spec"]["source_bindings"]["data.edges[0].source"] = {
            "source_path": "$.edges[0].a"
        }
        custom_network["render_spec"]["source_bindings"]["data.edges[0].target"] = {
            "source_path": "$.edges[0].b"
        }
        self.assertEqual(V.load_render_spec(custom_network)["kind"], "network")
        swapped_edge = copy.deepcopy(valid_network)
        swapped_edge["render_spec"]["data"]["edges"] = [
            {"source": "b", "target": "a"}
        ]
        swapped_edge["render_spec"]["source_bindings"]["data.edges[0].source"] = {
            "source_path": "$.edges[0].target"
        }
        swapped_edge["render_spec"]["source_bindings"]["data.edges[0].target"] = {
            "source_path": "$.edges[0].source"
        }
        with self.assertRaisesRegex(V.RenderSpecError, "network endpoint slot"):
            V.load_render_spec(swapped_edge)

        swapped_labels = bundle(
            "anchor",
            "value-band",
            "value_anchor",
            {
                "current": 92,
                "current_label": "Fair",
                "anchor": {"label": "Current", "value": 100},
            },
            [
                {"label": "Current", "value": 92, "role": "scalar", "source_path": "$.current_value"},
                {"label": "Fair", "value": 100, "role": "anchor", "source_path": "$.fair_value"},
                {"label": "Current label", "value": "Current", "role": "category", "source_path": "$.current_label"},
                {"label": "Fair label", "value": "Fair", "role": "category", "source_path": "$.fair_label"},
            ],
            {
                "data.current": {"source_path": "$.current_value"},
                "data.current_label": {"source_path": "$.fair_label"},
                "data.anchor.value": {"source_path": "$.fair_value"},
                "data.anchor.label": {"source_path": "$.current_label"},
            },
        )
        with self.assertRaisesRegex(V.RenderSpecError, "label slot|source record"):
            V.load_render_spec(swapped_labels)

        structured_labels = bundle(
            "anchor",
            "value-band",
            "value_anchor",
            {
                "current": 92,
                "current_label": "Current",
                "anchor": {"label": "Fair", "value": 100},
            },
            [
                {"label": "Current", "value": 92, "role": "scalar", "source_path": "$.current.value"},
                {"label": "Current label", "value": "Current", "role": "category", "source_path": "$.current.label"},
                {"label": "Fair", "value": 100, "role": "anchor", "source_path": "$.anchor.value"},
                {"label": "Fair label", "value": "Fair", "role": "category", "source_path": "$.anchor.label"},
            ],
            {
                "data.current": {"source_path": "$.current.value"},
                "data.current_label": {"source_path": "$.current.label"},
                "data.anchor.value": {"source_path": "$.anchor.value"},
                "data.anchor.label": {"source_path": "$.anchor.label"},
            },
        )
        self.assertEqual(V.load_render_spec(structured_labels)["kind"], "anchor")

        cross_interval = bundle(
            "uncertainty",
            "range-band",
            "uncertainty",
            {"estimate": 50, "low": 40, "high": 60},
            [
                {"label": "Estimate", "value": 50, "role": "scalar", "source_path": "$.estimate"},
                {"label": "Low", "value": 40, "role": "uncertainty", "source_path": "$.a.low"},
                {"label": "High", "value": 60, "role": "uncertainty", "source_path": "$.b.high"},
            ],
            {
                "data.estimate": {"source_path": "$.estimate"},
                "data.low": {"source_path": "$.a.low"},
                "data.high": {"source_path": "$.b.high"},
            },
        )
        with self.assertRaisesRegex(V.RenderSpecError, "share one source record"):
            V.load_render_spec(cross_interval)

        root_interval = copy.deepcopy(cross_interval)
        for item in root_interval["visual_spec"]["evidence"]:
            if item["source_path"] == "$.a.low":
                item["source_path"] = "$.low"
            elif item["source_path"] == "$.b.high":
                item["source_path"] = "$.high"
        root_interval["render_spec"]["source_bindings"]["data.low"] = {
            "source_path": "$.low"
        }
        root_interval["render_spec"]["source_bindings"]["data.high"] = {
            "source_path": "$.high"
        }
        self.assertEqual(V.load_render_spec(root_interval)["kind"], "uncertainty")

        custom_interval = copy.deepcopy(root_interval)
        for datum in custom_interval["visual_spec"]["evidence"]:
            if datum["source_path"] == "$.low":
                datum["source_path"] = "$.range.a"
            elif datum["source_path"] == "$.high":
                datum["source_path"] = "$.range.b"
        custom_interval["render_spec"]["source_bindings"]["data.low"] = {
            "source_path": "$.range.a"
        }
        custom_interval["render_spec"]["source_bindings"]["data.high"] = {
            "source_path": "$.range.b"
        }
        self.assertEqual(V.load_render_spec(custom_interval)["kind"], "uncertainty")

        custom_keys = bundle(
            "ranking",
            "ranked-bars",
            "ranking",
            {
                "items": [
                    {"label": "AAA", "value": 10},
                    {"label": "BBB", "value": 20},
                ]
            },
            [
                {"label": "Ticker A", "value": "AAA", "role": "category", "source_path": "$.quotes[0].ticker"},
                {"label": "Price A", "value": 10, "role": "scalar", "source_path": "$.quotes[0].price"},
                {"label": "Ticker B", "value": "BBB", "role": "category", "source_path": "$.quotes[1].ticker"},
                {"label": "Price B", "value": 20, "role": "scalar", "source_path": "$.quotes[1].price"},
            ],
            {
                "data.items[0].label": {"source_path": "$.quotes[0].ticker"},
                "data.items[0].value": {"source_path": "$.quotes[0].price"},
                "data.items[1].label": {"source_path": "$.quotes[1].ticker"},
                "data.items[1].value": {"source_path": "$.quotes[1].price"},
            },
        )
        self.assertEqual(V.load_render_spec(custom_keys)["kind"], "ranking")

    def test_trend_threshold_must_be_a_json_number(self):
        spec = render_spec(
            "trend",
            {"points": [1, 2, 3], "threshold": "2"},
        )
        with self.assertRaisesRegex(V.RenderSpecError, "data.threshold"):
            V.load_render_spec(spec)

    def test_numeric_string_trend_x_is_not_retyped_as_a_number(self):
        with self.assertRaises(ValueError):
            render_chart._axis_scalar("001")
        spec = render_spec(
            "trend",
            {
                "points": [
                    {"x": "001", "value": 1},
                    {"x": "002", "value": 2},
                ]
            },
        )
        with self.assertRaisesRegex(V.RenderSpecError, "unparseable trend x"):
            V.render(spec, self.work / "typed-x.png")

    def test_derived_bindings_titles_and_trust_roles_are_audited(self):
        render = render_spec(
            "comparison",
            {
                "items": [
                    {"label": "A", "value": 12},
                    {"label": "B", "value": 18},
                ],
                "unit": "ms",
            },
        )
        evidence = [
            {
                "label": "Title",
                "value": render["title"],
                "role": "category",
                "source_path": "$.display.title",
            },
            {
                "label": "Subtitle",
                "value": render["subtitle"],
                "role": "status",
                "source_path": "$.display.subtitle",
            },
            {"label": "Categories", "value": ["A", "B"], "role": "category", "source_path": "$.categories"},
            {"label": "Values", "value": [12, 18], "role": "series", "source_path": "$.values"},
            {"label": "Unit", "value": "ms", "role": "unit", "source_path": "$.unit"},
            {"label": "Source", "value": "unit fixture", "role": "source", "source_path": "$.source"},
            {"label": "Time", "value": "2026-07-23 10:00 SGT", "role": "time", "source_path": "$.time"},
        ]
        decision = visual_decision(
            "aligned-bars",
            render["title"],
            render["subtitle"],
            evidence,
            intent="comparison",
        )
        render["source_bindings"] = {
            "title": {
                "inputs": ["$.display.title"],
                "operation": "copy",
                "verified_result": render["title"],
            },
            "subtitle": {
                "inputs": ["$.display.subtitle"],
                "operation": "copy",
                "verified_result": render["subtitle"],
            },
            "data.items": {
                "inputs": ["$.categories", "$.values"],
                "operation": "zip_items",
                "verified_result": render["data"]["items"],
            },
            "data.unit": {"source_path": "$.unit"},
            "meta.source": {"source_path": "$.source"},
            "meta.timestamp": {"source_path": "$.time"},
        }
        bundle = {"visual_spec": decision, "render_spec": render}
        self.assertEqual(V.load_render_spec(bundle)["kind"], "comparison")

        forged = copy.deepcopy(bundle)
        forged["render_spec"]["source_bindings"]["data.items"]["verified_result"][0]["value"] = 999
        with self.assertRaisesRegex(V.RenderSpecError, "verified_result mismatch"):
            V.load_render_spec(forged)

        unknown = copy.deepcopy(bundle)
        unknown["render_spec"]["source_bindings"]["data.items"]["operation"] = "eval_formula"
        with self.assertRaisesRegex(V.RenderSpecError, "unknown derived binding operation"):
            V.load_render_spec(unknown)

        spoofed_title = copy.deepcopy(bundle)
        spoofed_title["render_spec"]["title"] = "URGENT SELL"
        with self.assertRaisesRegex(V.RenderSpecError, "target mismatch|VisualSpec.headline"):
            V.load_render_spec(spoofed_title)

        unconsumed = copy.deepcopy(bundle)
        del unconsumed["render_spec"]["data"]["unit"]
        del unconsumed["render_spec"]["source_bindings"]["data.unit"]
        with self.assertRaisesRegex(V.RenderSpecError, "trust evidence is not consumed"):
            V.load_render_spec(unconsumed)

        with self.assertRaisesRegex(V.RenderSpecError, "invalid VisualSpec"):
            V.load_render_spec(
                {
                    "visual_spec": {"selected_modality": "image", "grammar": "aligned-bars"},
                    "render_spec": render,
                }
            )

    def test_bar_domain_cannot_hide_zero_or_outliers(self):
        truncated_bar = render_spec(
            "comparison",
            {
                "items": [{"label": "A", "value": 12}, {"label": "B", "value": 18}],
                "domain": [10, 20],
            },
        )
        with self.assertRaisesRegex(V.RenderSpecError, "excludes plotted values"):
            V.render(truncated_bar, self.work / "truncated.png")

        clipped_anchor = render_spec(
            "anchor",
            {
                "current": 150,
                "anchors": [{"label": "Fair", "value": 100}],
                "domain": [80, 120],
            },
        )
        with self.assertRaisesRegex(V.RenderSpecError, "excludes plotted values"):
            V.render(clipped_anchor, self.work / "clipped.png")

    def test_inferred_map_distance_is_explicitly_geodesic(self):
        spec = render_spec(
            "route",
            {
                "points": [
                    {"label": "A", "lat": 1.290, "lon": 103.850},
                    {"label": "B", "lat": 1.320, "lon": 103.890},
                ]
            },
        )
        output = self.work / "route.png"
        V.render(spec, output)
        with Image.open(output) as image:
            self.assertEqual(
                image.info["distance_semantics"],
                "geodesic-straight-line-segments",
            )

        supplied = render_spec(
            "route",
            {
                "points": [
                    {"label": "A", "lat": 1.290, "lon": 103.850},
                    {"label": "B", "lat": 1.320, "lon": 103.890},
                ],
                "distance": 999.99,
                "unit": "km",
            },
        )
        supplied_output = self.work / "supplied-route.png"
        V.render(supplied, supplied_output)
        with Image.open(supplied_output) as image:
            self.assertEqual(image.info["distance_semantics"], "supplied-distance")

    def test_geo_projection_unwraps_antimeridian_and_preserves_scale(self):
        points = [
            {
                "label": "West",
                "lat": 10.0,
                "lon": 179.9,
                "x": 179.9,
                "y": 10.0,
                "geo": True,
            },
            {
                "label": "East",
                "lat": 10.0,
                "lon": -179.9,
                "x": -179.9,
                "y": 10.0,
                "geo": True,
            },
        ]
        prepared = render_map._prepare_coordinates(points, sequential=True)
        self.assertLess(abs(prepared[1]["x"] - prepared[0]["x"]), 1.0)
        fitted = render_map._fit_bounds((0.0, 0.0, 1.0, 1.0), (0, 0, 800, 400))
        self.assertAlmostEqual(
            (fitted[2] - fitted[0]) / (fitted[3] - fitted[1]),
            2.0,
            places=6,
        )

    def test_dense_network_uses_adjacency_matrix(self):
        nodes = [{"id": str(index), "label": f"Node {index}"} for index in range(6)]
        edges = [
            {"source": str(left), "target": str(right)}
            for left in range(6)
            for right in range(left + 1, 6)
        ]
        spec = render_spec("network", {"nodes": nodes, "edges": edges})
        output = self.work / "dense-network.png"
        V.render(spec, output)
        with Image.open(output) as image:
            self.assertEqual(image.info["network_encoding"], "adjacency-matrix")

    def test_irregular_time_trend_and_directed_network_are_explicit(self):
        values, mode = render_chart._trend_x_values(
            [
                {"label": "09:00", "value": 1},
                {"label": "09:10", "value": 2},
                {"label": "11:00", "value": 3},
            ],
            ["09:00", "09:10", "11:00"],
        )
        self.assertEqual(mode, "time")
        self.assertEqual(values[1] - values[0], 600)
        self.assertEqual(values[2] - values[1], 6600)
        network = render_spec(
            "network",
            {
                "directed": True,
                "nodes": [
                    {"id": "a", "label": "A"},
                    {"id": "b", "label": "B"},
                    {"id": "c", "label": "C"},
                ],
                "edges": [
                    {"source": "a", "target": "b"},
                    {"source": "b", "target": "c"},
                ],
            },
        )
        output = self.work / "directed.png"
        V.render(network, output)
        with Image.open(output) as image:
            self.assertEqual(image.info["network_directed"], "true")

    def test_canonical_new_grammars_map_one_to_one(self):
        cases = {
            "hero-card": (
                "hero", "state", {"value": 1},
                [("Payload", "1", "scalar", "$.payload")],
                {"data.value": {"source_path": "$.payload"}},
            ),
            "stacked-composition": (
                "composition", "composition",
                {"items": [{"label": "A", "value": 1}, {"label": "B", "value": 2}]},
                [("Items", '[{"label":"A","value":1},{"label":"B","value":2}]', "category", "$.items")],
                {"data.items": {"source_path": "$.items"}},
            ),
            "range-band": (
                "uncertainty", "uncertainty",
                {"estimate": 1, "intervals": [{"label": "Range", "low": 0, "high": 2}]},
                [
                    ("Estimate", "1", "scalar", "$.estimate"),
                    ("Intervals", '[{"high":2,"label":"Range","low":0}]', "uncertainty", "$.intervals"),
                ],
                {
                    "data.estimate": {"source_path": "$.estimate"},
                    "data.intervals": {"source_path": "$.intervals"},
                },
            ),
            "node-link": (
                "network", "network",
                {
                    "nodes": [{"id": "a", "label": "A"}, {"id": "b", "label": "B"}],
                    "edges": [{"source": "a", "target": "b"}],
                },
                [
                    ("Nodes", '[{"id":"a","label":"A"},{"id":"b","label":"B"}]', "network", "$.nodes"),
                    ("Edges", '[{"source":"a","target":"b"}]', "network", "$.edges"),
                ],
                {
                    "data.nodes": {"source_path": "$.nodes"},
                    "data.edges": {"source_path": "$.edges"},
                },
            ),
            "point-map": (
                "point", "geo_location",
                {"points": [{"label": "A", "lat": 1, "lon": 2}]},
                [("Points", '[{"label":"A","lat":1,"lon":2}]', "geo_point", "$.points")],
                {"data.points": {"source_path": "$.points"}},
            ),
        }
        for grammar, (kind, intent, data, facts, data_bindings) in cases.items():
            with self.subTest(grammar=grammar):
                evidence = [
                    {
                        "label": "Title",
                        "source_path": "$.display.title",
                        "value": "Fixture",
                        "role": "category",
                    }
                ] + [
                    {
                        "label": label,
                        "source_path": path,
                        "value": value,
                        "role": role,
                    }
                    for label, value, role, path in facts
                ]
                source_bindings = {
                    "title": {
                        "inputs": ["$.display.title"],
                        "operation": "copy",
                        "verified_result": "Fixture",
                    },
                    **data_bindings,
                }
                bundle = {
                    "visual_spec": visual_decision(
                        grammar,
                        "Fixture",
                        "",
                        evidence,
                        intent=intent,
                    ),
                    "render_spec": {
                        "version": "1.0",
                        "kind": kind,
                        "title": "Fixture",
                        "data": data,
                        "meta": {},
                        "source_bindings": source_bindings,
                    },
                }
                loaded = V.load_render_spec(bundle)
                self.assertEqual(loaded["kind"], kind)

    def test_numeric_and_long_title_guards(self):
        unsupported = render_spec("hero", {"value": "ok"})
        unsupported["version"] = "2.0"
        with self.assertRaisesRegex(V.RenderSpecError, "unsupported RenderSpec version"):
            V.load_render_spec(unsupported)

        with self.assertRaisesRegex(V.RenderSpecError, "not boolean"):
            V.number(True, "data.value")
        with self.assertRaisesRegex(V.RenderSpecError, "title is required"):
            V.normalize_render_spec(
                render_spec("hero", {"value": 1}, title="\u034f\u200b\u2800")
            )
        invisible_subtitle = render_spec("hero", {"value": 1})
        invisible_subtitle["subtitle"] = "\u034f\u200b\u2800"
        with self.assertRaisesRegex(V.RenderSpecError, "visible text"):
            V.normalize_render_spec(invisible_subtitle)
        self.assertEqual(
            V.format_value(1.234, {"decimals": 100}),
            "1.23400000",
        )
        self.assertEqual(V.format_value(99.99, {}), "99.99")
        self.assertEqual(V.format_value(123.456, {}), "123.456")
        self.assertEqual(V.format_value(999.9, {}), "999.9")
        wrapped = V.L.wrap_text("A" * 80, 34, False, 200, 20)
        probe = Image.new("RGB", (8, 8))
        probe_draw = ImageDraw.Draw(probe)
        for line in wrapped:
            self.assertLessEqual(
                probe_draw.textlength(line, font=V.font(line, 34)),
                200,
            )
        for color in ((37, 99, 235), (5, 150, 105), (217, 119, 6), (245, 245, 245)):
            self.assertGreaterEqual(
                V.color_contrast(color, V.accessible_foreground(color)),
                4.5,
            )
        spec = render_spec(
            "hero",
            {"value": 42, "context": "Context"},
            title="这是一个非常长的中文标题用于验证四十八像素字号能够自动换成两行而不是溢出卡片边界",
        )
        output = self.work / "long-title.png"
        V.render(spec, output)
        with Image.open(output) as image:
            self.assertGreater(image.height, 780)
            self.assertEqual(image.info["text_truncated"], "false")

        hangul = render_spec("hero", {"value": 42}, title="상태 확인")
        hangul_output = self.work / "hangul.png"
        V.render(hangul, hangul_output)
        result = validate_visual.validate_visual(
            hangul_output,
            hangul,
            allow_unverified=True,
        )
        self.assertTrue(result["ok"], result)
        self.assertTrue(result["checks"]["cjk_font"])

    def test_hero_long_status_wraps_inside_its_expanded_pill(self):
        long_status = (
            "Verified input · upstream reconciliation pending · source freshness "
            "confirmed · neutral status supplied by the caller"
        )
        spec = render_spec(
            "hero",
            {
                "value": "Operational",
                "status": long_status,
                "context": "The long status must remain visible and contained.",
            },
        )
        output = self.work / "hero-long-status.png"
        V.render(spec, output)
        result = validate_visual.validate_visual(
            output,
            spec,
            allow_unverified=True,
        )
        self.assertTrue(result["ok"], result)
        self.assertEqual(result["metadata"]["status_layout"], "wrapped")
        self.assertGreaterEqual(int(result["metadata"]["status_line_count"]), 2)
        pill = json.loads(result["metadata"]["status_pill_bbox"])
        boxes = json.loads(result["metadata"]["status_text_boxes"])
        self.assertTrue(boxes)
        for box in boxes:
            self.assertGreaterEqual(box[0], pill[0])
            self.assertGreaterEqual(box[1], pill[1])
            self.assertLessEqual(box[2], pill[2])
            self.assertLessEqual(box[3], pill[3])

        too_long = render_spec(
            "hero",
            {"value": "Operational", "status": "X" * 1000},
        )
        with self.assertRaisesRegex(V.RenderSpecError, "more than three badge lines"):
            V.render(too_long, self.work / "hero-status-rejected.png")

    def test_over_capacity_visuals_fail_instead_of_silent_slicing(self):
        cases = [
            render_spec(
                "composition",
                {"items": [{"label": str(i), "value": i + 1} for i in range(9)]},
            ),
            render_spec(
                "timeline",
                {"events": [{"time": str(i), "label": str(i)} for i in range(10)]},
            ),
            render_spec(
                "uncertainty",
                {
                    "estimate": 5,
                    "intervals": [
                        {"label": str(i), "low": i, "high": i + 2}
                        for i in range(7)
                    ],
                },
            ),
            render_spec(
                "sequence",
                {"frames": [{"label": str(i), "value": i} for i in range(25)]},
            ),
        ]
        for index, spec in enumerate(cases):
            with self.subTest(kind=spec["kind"]):
                suffix = ".gif" if spec["kind"] == "sequence" else ".png"
                with self.assertRaisesRegex(V.RenderSpecError, "maximum"):
                    V.render(spec, self.work / f"over-{index}{suffix}")

    def test_uncertainty_extreme_endpoint_labels_are_staggered_and_disjoint(self):
        spec = render_spec(
            "uncertainty",
            {
                "estimate": -12345.67,
                "intervals": [
                    {
                        "label": "Confidence interval",
                        "low": -999999.5,
                        "high": 9999999999.999,
                    }
                ],
                "unit": "ms",
                "decimals": 3,
            },
        )
        output = self.work / "uncertainty-extreme.png"
        V.render(spec, output)
        result = validate_visual.validate_visual(
            output,
            spec,
            allow_unverified=True,
        )
        self.assertTrue(result["ok"], result)
        self.assertTrue(result["checks"]["interval_label_separation"])
        self.assertEqual(
            result["metadata"]["interval_label_layout"],
            "staggered",
        )
        boxes = json.loads(result["metadata"]["interval_label_boxes"])[0]
        low_box, high_box = boxes
        self.assertLessEqual(low_box[3] + 12, high_box[1])

    def test_silent_truncation_is_marked_and_rejected(self):
        spec = render_spec(
            "point",
            {
                "points": [
                    {
                        "label": "This location label is deliberately far too long for a mobile map marker",
                        "lat": 1.3,
                        "lon": 103.85,
                    }
                ]
            },
        )
        output = self.work / "truncated-label.png"
        V.render(spec, output)
        result = validate_visual.validate_visual(
            output,
            spec,
            allow_unverified=True,
        )
        self.assertFalse(result["ok"])
        self.assertFalse(result["checks"]["no_text_truncation"])

    def test_render_visual_cli_accepts_render_spec_json(self):
        spec = render_spec(
            "trend",
            {"points": [1, 3, 2, 5], "unit": "items"},
        )
        source = self.work / "render-spec.json"
        source.write_text(json.dumps(spec, ensure_ascii=False), encoding="utf-8")
        output = self.work / "cli.png"
        result = subprocess.run(
            [
                sys.executable,
                str(SCRIPTS / "render_visual.py"),
                "--spec",
                str(source),
                "--out",
                str(output),
            ],
            check=False,
            capture_output=True,
            text=True,
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertTrue(output.is_file())


if __name__ == "__main__":
    unittest.main()
