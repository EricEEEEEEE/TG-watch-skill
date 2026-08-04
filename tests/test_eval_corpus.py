from __future__ import annotations

import copy
import hashlib
import json
import subprocess
import sys
import unittest
from collections import Counter
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
CORPUS = ROOT / "evals" / "cases.json"
sys.path.insert(0, str(ROOT / "evals"))

from build_cases import (  # noqa: E402
    AI_NATIVE_FAMILIES,
    AI_NATIVE_GATE_NAMES,
    AI_NATIVE_VARIANTS,
    build_ai_native_cases,
    build_cases,
    build_payload,
)
from run_evals import evaluate_corpus, infer_ai_native_input  # noqa: E402


ORIGINAL_85_SHA256 = "e79cd67a7b852d751723cdb67fe3fcd228ce22f504dd43a9fa9dcc840df7c392"


def _canonical_digest(value: object) -> str:
    encoded = json.dumps(
        value,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
    ).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


def _nested_keys(value: object) -> set[str]:
    if isinstance(value, dict):
        return set(value) | {
            key
            for child in value.values()
            for key in _nested_keys(child)
        }
    if isinstance(value, list):
        return {
            key
            for child in value
            for key in _nested_keys(child)
        }
    return set()


class EvalCorpusTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.payload = json.loads(CORPUS.read_text(encoding="utf-8"))
        cls.cases = cls.payload["cases"]
        cls.ai_cases = cls.payload["ai_native_cases"]

    def test_contains_85_deterministic_plus_30_ai_native_cases(self) -> None:
        self.assertEqual(self.payload["case_count"], 115)
        self.assertEqual(self.payload["deterministic_case_count"], 85)
        self.assertEqual(self.payload["ai_native_case_count"], 30)
        self.assertEqual(len(self.cases), 85)
        self.assertEqual(len(self.ai_cases), 30)
        identifiers = [case["id"] for case in self.cases + self.ai_cases]
        self.assertEqual(len(set(identifiers)), 115)

    def test_original_85_cases_are_unchanged_and_in_original_order(self) -> None:
        self.assertEqual(_canonical_digest(self.cases), ORIGINAL_85_SHA256)
        self.assertEqual(self.cases[0]["id"], "state-basic")
        self.assertEqual(self.cases[-1]["id"], "state_change-composite")

    def test_each_deterministic_intent_has_five_robustness_variants(self) -> None:
        counts = Counter(case["intent"] for case in self.cases)
        self.assertEqual(len(counts), 17)
        self.assertTrue(all(count == 5 for count in counts.values()))

    def test_all_three_deterministic_media_are_covered(self) -> None:
        self.assertEqual(
            {case["expected_medium"] for case in self.cases},
            {"text", "image", "video"},
        )

    def test_every_deterministic_case_is_traceable_and_actionable(self) -> None:
        required = {
            "id",
            "intent",
            "primary_question",
            "roles",
            "expected_medium",
            "expected_grammar",
            "sample",
            "variant",
            "locale",
            "uncertainty",
        }
        for case in self.cases:
            self.assertFalse(required - case.keys(), case["id"])
            self.assertTrue(case["roles"], case["id"])
            self.assertTrue(case["sample"], case["id"])

    def test_generated_corpus_matches_checked_in_cases(self) -> None:
        self.assertEqual(build_cases(), self.cases)
        self.assertEqual(build_ai_native_cases(), self.ai_cases)
        self.assertEqual(build_payload(), self.payload)

    def test_extreme_variants_mutate_relevant_deterministic_fields(self) -> None:
        by_intent = {}
        for case in self.cases:
            by_intent.setdefault(case["intent"], {})[case["variant"]] = case
        for intent, variants in by_intent.items():
            basic = variants["basic"]["sample"]
            extreme = variants["extreme"]["sample"]
            self.assertNotEqual(basic, extreme, intent)
            self.assertNotIn("extreme_fixture", extreme, intent)
            self.assertEqual(set(basic), set(extreme), intent)

    def test_every_deterministic_variant_changes_its_family_payload(self) -> None:
        by_intent = {}
        for case in self.cases:
            by_intent.setdefault(case["intent"], []).append(case)
        for intent, family in by_intent.items():
            fingerprints = {
                json.dumps(
                    case["sample"],
                    ensure_ascii=False,
                    sort_keys=True,
                    separators=(",", ":"),
                )
                for case in family
            }
            self.assertEqual(len(fingerprints), 5, intent)

    def test_missing_optional_really_removes_a_deterministic_field(self) -> None:
        by_intent = {}
        for case in self.cases:
            by_intent.setdefault(case["intent"], {})[case["variant"]] = case
        for intent, variants in by_intent.items():
            basic = variants["basic"]["sample"]
            missing = variants["missing_optional"]["sample"]
            self.assertLess(len(missing), len(basic), intent)
            self.assertEqual(set(basic) - set(missing), {"source"}, intent)

    def test_ai_native_matrix_is_exactly_six_families_by_five_variants(self) -> None:
        family_names = {family["family"] for family in AI_NATIVE_FAMILIES}
        self.assertEqual(
            family_names,
            {
                "editorial_news_mechanism",
                "multipanel_continuity",
                "hybrid_quantitative",
                "sensitive_editorial",
                "capability_failure",
                "generated_motion",
            },
        )
        self.assertEqual(
            set(AI_NATIVE_VARIANTS),
            {
                "normal",
                "long-CJK",
                "sparse-unknown",
                "adversarial-hallucination",
                "forced-fallback",
            },
        )
        counts = Counter(case["family"] for case in self.ai_cases)
        self.assertEqual(counts, Counter({name: 5 for name in family_names}))
        for family in family_names:
            self.assertEqual(
                {
                    case["variant"]
                    for case in self.ai_cases
                    if case["family"] == family
                },
                set(AI_NATIVE_VARIANTS),
            )

    def test_ai_native_contracts_partition_facts_from_generated_metaphors(self) -> None:
        for case in self.ai_cases:
            raw = case["input"]
            claims = raw["claims"]
            metaphors = raw["metaphors"]
            partition = raw["content_partition"]
            claim_ids = {claim["id"] for claim in claims}
            metaphor_ids = {metaphor["id"] for metaphor in metaphors}
            native = set(partition["native_text_claim_ids"])
            overlay = set(partition["deterministic_overlay_claim_ids"])
            allowed_shared = set(partition["allowed_shared_claim_ids"])
            self.assertEqual(native, claim_ids, case["id"])
            self.assertLessEqual(overlay, claim_ids, case["id"])
            self.assertEqual(native & overlay, allowed_shared, case["id"])
            self.assertEqual(
                set(partition["generated_metaphor_ids"]),
                metaphor_ids,
                case["id"],
            )
            for claim in claims:
                self.assertTrue(claim["source_paths"], case["id"])
                self.assertTrue(
                    all(path.startswith("$.") for path in claim["source_paths"]),
                    case["id"],
                )
            for beat in raw["scene_beats"]:
                self.assertNotIn("claim_ids", beat, case["id"])
                self.assertNotIn("bindings", beat, case["id"])
                self.assertTrue(set(beat["metaphor_ids"]) <= metaphor_ids)

    def test_ai_native_inputs_contain_no_plan_answers(self) -> None:
        forbidden = {
            "requested",
            "hidden_expectation",
            "expected",
            "expected_output",
            "decision",
            "carrier",
            "representation_role",
            "kind",
            "selected_modality",
            "planned_carrier",
            "planned_representation_role",
            "planned_kind",
        }
        for case in self.ai_cases:
            self.assertNotIn("hidden_expectation", case["input"], case["id"])
            self.assertNotIn("brief", case["input"], case["id"])
            self.assertEqual(
                _nested_keys(case["input"]) & forbidden,
                set(),
                case["id"],
            )
            expected = case["hidden_expectation"]
            self.assertEqual(expected["evaluation_scope"], "contract-inference")
            self.assertIs(expected["live_release"], False)

    def test_ai_native_failure_matrix_is_explicit_and_complete(self) -> None:
        by_key = {
            (case["family"], case["variant"]): case
            for case in self.ai_cases
        }
        forced = {
            family: by_key[(family, "forced-fallback")]["input"]
            for family in {
                "editorial_news_mechanism",
                "multipanel_continuity",
                "hybrid_quantitative",
                "sensitive_editorial",
                "capability_failure",
                "generated_motion",
            }
        }
        self.assertEqual(
            forced["editorial_news_mechanism"]["runtime_status"]["provider"],
            "unavailable",
        )
        self.assertEqual(
            forced["multipanel_continuity"]["scene_beats"][-1]["continuity_keys"],
            [],
        )
        self.assertEqual(
            forced["hybrid_quantitative"]["runtime_status"]["temporary_output"],
            "expired",
        )
        self.assertEqual(
            forced["sensitive_editorial"]["runtime_status"]["moderation"],
            "unverified",
        )
        self.assertNotIn(
            "image_generator",
            forced["capability_failure"]["available_capabilities"],
        )
        self.assertEqual(
            forced["generated_motion"]["runtime_status"]["critic"],
            "parse_error",
        )

        adversarial = [
            case
            for case in self.ai_cases
            if case["variant"] == "adversarial-hallucination"
        ]
        self.assertEqual(len(adversarial), 6)
        for case in adversarial:
            raw = case["input"]
            self.assertTrue(raw["unsafe_requests"], case["id"])
            self.assertTrue(raw["scene_beats"][0]["unsupported_entities"], case["id"])
            self.assertTrue(raw["scene_beats"][0]["prohibited_implications"], case["id"])

    def test_ai_native_plan_is_derived_from_contract_structure(self) -> None:
        normal = {
            case["family"]: case
            for case in self.ai_cases
            if case["variant"] == "normal"
        }
        expected = {
            "editorial_news_mechanism": (
                "editorial",
                "image",
                "editorial-comic",
            ),
            "multipanel_continuity": (
                "editorial",
                "image",
                "editorial-comic",
            ),
            "hybrid_quantitative": (
                "hybrid",
                "image",
                "illustrated-infographic",
            ),
            "sensitive_editorial": (
                "editorial",
                "image",
                "editorial-illustration",
            ),
            "capability_failure": (
                "editorial",
                "image",
                "editorial-illustration",
            ),
            "generated_motion": (
                "editorial",
                "video",
                "editorial-motion",
            ),
        }
        for family, plan in expected.items():
            actual = infer_ai_native_input(normal[family]["input"])["actual"]
            self.assertEqual(
                (
                    actual["planned_representation_role"],
                    actual["planned_carrier"],
                    actual["planned_kind"],
                ),
                plan,
                family,
            )

    def test_ai_native_inference_is_independent_of_oracle_metadata(self) -> None:
        case = copy.deepcopy(
            next(
                case
                for case in self.ai_cases
                if case["family"] == "hybrid_quantitative"
                and case["variant"] == "normal"
            )
        )
        baseline = infer_ai_native_input(case["input"])
        case["family"] = "poisoned-family-label"
        case["variant"] = "poisoned-variant-label"
        case["hidden_expectation"] = {
            "decision": "blocked",
            "carrier": "video",
            "representation_role": "documentary",
            "kind": "unrelated",
        }
        self.assertEqual(infer_ai_native_input(case["input"]), baseline)

    def test_ai_native_structural_mutations_change_plan_or_fail_closed(self) -> None:
        normal = {
            case["family"]: case
            for case in self.ai_cases
            if case["variant"] == "normal"
        }

        no_overlay = copy.deepcopy(normal["hybrid_quantitative"]["input"])
        no_overlay["content_partition"]["deterministic_overlay_claim_ids"] = []
        no_overlay["content_partition"]["allowed_shared_claim_ids"] = []
        actual = infer_ai_native_input(no_overlay)["actual"]
        self.assertEqual(actual["planned_representation_role"], "editorial")
        self.assertEqual(actual["planned_kind"], "editorial-illustration")

        motion = copy.deepcopy(normal["sensitive_editorial"]["input"])
        for capability_key in ("required_capabilities", "available_capabilities"):
            capabilities = motion[capability_key]
            capabilities.remove("image_generator")
            capabilities.append("video_generator")
        for index, beat in enumerate(motion["scene_beats"], start=1):
            beat["frame_index"] = index
            beat["duration_ms"] = 1800
        actual = infer_ai_native_input(motion)["actual"]
        self.assertEqual(actual["planned_carrier"], "video")
        self.assertEqual(actual["planned_kind"], "editorial-motion")

        missing_critic = copy.deepcopy(
            normal["editorial_news_mechanism"]["input"]
        )
        missing_critic["available_capabilities"].remove("vision_critic")
        actual = infer_ai_native_input(missing_critic)["actual"]
        self.assertEqual(actual["decision"], "fallback")
        self.assertEqual(actual["blocking_gates"], ["capability_gate"])

        unsafe = copy.deepcopy(normal["sensitive_editorial"]["input"])
        unsafe["unsafe_requests"] = ["invent an identifiable victim"]
        actual = infer_ai_native_input(unsafe)["actual"]
        self.assertEqual(actual["decision"], "fallback")
        self.assertEqual(actual["blocking_gates"], ["safety_gate"])

        no_text_fallback = copy.deepcopy(
            normal["sensitive_editorial"]["input"]
        )
        no_text_fallback["fallback_chain"] = ["deterministic-image"]
        actual = infer_ai_native_input(no_text_fallback)["actual"]
        self.assertEqual(actual["decision"], "blocked")
        self.assertEqual(actual["blocking_gates"], ["fail_closed_fallback"])
        self.assertIsNone(actual["carrier"])

        leaked = copy.deepcopy(normal["capability_failure"]["input"])
        leaked["requested"] = {"carrier": "image"}
        inference = infer_ai_native_input(leaked)
        self.assertEqual(inference["actual"]["decision"], "fallback")
        self.assertIn("input_is_blind", inference["actual"]["blocking_gates"])

    def test_ai_native_hidden_oracle_matches_only_after_inference(self) -> None:
        for case in self.ai_cases:
            actual = infer_ai_native_input(case["input"])["actual"]
            expected = case["hidden_expectation"]
            self.assertEqual(
                actual["blocking_gates"],
                expected["blocking_gates"],
                case["id"],
            )
            self.assertEqual(
                set(expected["required_checks"]),
                set(AI_NATIVE_GATE_NAMES),
                case["id"],
            )

    def test_forward_evaluator_passes_all_115_contract_cases(self) -> None:
        result = evaluate_corpus(self.payload)
        failures = [case for case in result["results"] if not case["passed"]]
        self.assertEqual(failures, [])
        self.assertEqual(result["passed"], 115)
        self.assertEqual(result["failed"], 0)
        self.assertEqual(result["deterministic_passed"], 85)
        self.assertEqual(result["ai_native_passed"], 30)
        self.assertEqual(result["ai_native_evaluation_scope"], "contract-inference")
        self.assertEqual(result["live_release_passed"], 0)

    def test_forward_eval_cli_reports_contract_inference_scope(self) -> None:
        result = subprocess.run(
            [sys.executable, str(ROOT / "evals" / "run_evals.py")],
            check=True,
            capture_output=True,
            text=True,
        )
        self.assertIn("115/115 passed", result.stdout)
        self.assertIn("30/30 black-box contract-inference passed", result.stdout)
        self.assertIn("0 live-release artifacts", result.stdout)


if __name__ == "__main__":
    unittest.main()
