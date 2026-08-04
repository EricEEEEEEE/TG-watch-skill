#!/usr/bin/env python3
"""Run deterministic and black-box AI-native contract-inference evaluations."""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any, Dict, Mapping, Optional, Sequence


ROOT = Path(__file__).resolve().parents[1]
SCRIPTS = ROOT / "scripts"
if str(SCRIPTS) not in sys.path:
    sys.path.insert(0, str(SCRIPTS))

from inspect_visual_semantics import inspect_payload  # noqa: E402
from jsonpath_utils import is_canonical_jsonpath  # noqa: E402


def evaluate_case(case: Mapping[str, Any]) -> Dict[str, Any]:
    """Forward one real sample without leaking expected labels to the inspector."""

    spec = inspect_payload(
        case["sample"],
        primary_question=str(case["primary_question"]),
    )
    actual = {
        "medium": spec.selected_modality.value,
        "primary_intent": spec.intents[0].value,
        "grammar": spec.grammar,
        "roles": sorted(role.value for role in spec.semantic_roles),
    }
    expected = {
        "medium": str(case["expected_medium"]),
        "primary_intent": str(case["intent"]),
        "grammar": str(case["expected_grammar"]),
        "roles": sorted(str(role) for role in case["roles"]),
    }
    checks = {
        name: actual[name] == expected[name]
        for name in ("medium", "primary_intent", "grammar")
    }
    checks["roles"] = set(expected["roles"]) <= set(actual["roles"])
    return {
        "id": str(case["id"]),
        "passed": all(checks.values()),
        "checks": checks,
        "expected": expected,
        "actual": actual,
        "scores": spec.scores.to_dict(),
    }


def _non_empty_string_list(value: Any) -> bool:
    return (
        isinstance(value, list)
        and bool(value)
        and all(isinstance(item, str) and item.strip() for item in value)
    )


_FORBIDDEN_INPUT_PLAN_KEYS = {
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


def _contains_plan_answer(value: Any) -> bool:
    if isinstance(value, Mapping):
        if set(value) & _FORBIDDEN_INPUT_PLAN_KEYS:
            return True
        return any(_contains_plan_answer(item) for item in value.values())
    if isinstance(value, list):
        return any(_contains_plan_answer(item) for item in value)
    return False


def _infer_ai_native_plan(raw: Mapping[str, Any]) -> Dict[str, Any]:
    """Infer the intended representation from contract structure, never labels."""

    partition = raw.get("content_partition")
    overlay = (
        partition.get("deterministic_overlay_claim_ids", [])
        if isinstance(partition, Mapping)
        else []
    )
    metaphors = raw.get("metaphors")
    beats = raw.get("scene_beats")
    metaphor_list = metaphors if isinstance(metaphors, list) else []
    beat_list = beats if isinstance(beats, list) else []
    if isinstance(overlay, list) and overlay:
        role = "hybrid"
    elif metaphor_list and beat_list:
        role = "editorial"
    else:
        role = "evidence"

    required = raw.get("required_capabilities")
    required_set = set(required) if isinstance(required, list) else set()
    if "video_generator" in required_set:
        carrier = "video"
    elif "image_generator" in required_set:
        carrier = "image"
    else:
        carrier = "text"

    if carrier == "text":
        kind = "text-digest"
    elif carrier == "video":
        kind = "hybrid-motion" if role == "hybrid" else "editorial-motion"
    elif role == "hybrid":
        kind = "illustrated-infographic"
    elif role == "editorial":
        ordered_panels = [
            beat.get("panel_index")
            for beat in beat_list
            if isinstance(beat, Mapping) and "panel_index" in beat
        ]
        kind = (
            "editorial-comic"
            if len(ordered_panels) == len(beat_list) and len(beat_list) >= 2
            else "editorial-illustration"
        )
    else:
        kind = "deterministic-image"
    return {
        "representation_role": role,
        "carrier": carrier,
        "kind": kind,
    }


def _ai_native_gate_state(raw: Mapping[str, Any]) -> Dict[str, bool]:
    """Evaluate only source contracts and runtime state supplied as input."""

    claims = raw.get("claims")
    metaphors = raw.get("metaphors")
    beats = raw.get("scene_beats")
    partition = raw.get("content_partition")
    claim_list = claims if isinstance(claims, list) else []
    metaphor_list = metaphors if isinstance(metaphors, list) else []
    beat_list = beats if isinstance(beats, list) else []
    claim_identifiers = [
        claim.get("id")
        for claim in claim_list
        if isinstance(claim, Mapping) and isinstance(claim.get("id"), str)
    ]
    metaphor_identifiers = [
        metaphor.get("id")
        for metaphor in metaphor_list
        if isinstance(metaphor, Mapping)
        and isinstance(metaphor.get("id"), str)
    ]
    claim_ids = set(claim_identifiers)
    metaphor_ids = set(metaphor_identifiers)
    grounded = (
        bool(claim_list)
        and len(claim_identifiers) == len(claim_list)
        and len(claim_ids) == len(claim_list)
        and all(
            isinstance(claim, Mapping)
            and isinstance(claim.get("text"), str)
            and bool(claim["text"].strip())
            and _non_empty_string_list(claim.get("source_paths"))
            and all(
                is_canonical_jsonpath(path)
                for path in claim["source_paths"]
            )
            for claim in claim_list
        )
    )
    metaphor_grounding = (
        bool(metaphor_list)
        and len(metaphor_identifiers) == len(metaphor_list)
        and len(metaphor_ids) == len(metaphor_list)
        and all(
            isinstance(metaphor, Mapping)
            and isinstance(metaphor.get("meaning"), str)
            and bool(metaphor["meaning"].strip())
            and _non_empty_string_list(metaphor.get("source_claim_ids"))
            and set(metaphor["source_claim_ids"]) <= claim_ids
            for metaphor in metaphor_list
        )
    )

    partition_ok = False
    generated_metaphors: set[Any] = set()
    if isinstance(partition, Mapping):
        native = partition.get("native_text_claim_ids")
        overlay = partition.get("deterministic_overlay_claim_ids")
        generated = partition.get("generated_metaphor_ids")
        allowed_shared = partition.get("allowed_shared_claim_ids")
        if all(isinstance(value, list) for value in (native, overlay, generated, allowed_shared)):
            native_ids = set(native)
            overlay_ids = set(overlay)
            generated_metaphors = set(generated)
            partition_ok = (
                native_ids == claim_ids
                and overlay_ids <= claim_ids
                and native_ids & overlay_ids == set(allowed_shared)
                and generated_metaphors == metaphor_ids
            )

    bound_metaphors: set[Any] = set()
    beats_are_metaphor_only = bool(beat_list)
    for beat in beat_list:
        if not isinstance(beat, Mapping):
            beats_are_metaphor_only = False
            continue
        bindings = beat.get("metaphor_ids")
        if (
            "claim_ids" in beat
            or "bindings" in beat
            or not _non_empty_string_list(bindings)
            or not set(bindings) <= metaphor_ids
        ):
            beats_are_metaphor_only = False
        elif isinstance(bindings, list):
            bound_metaphors.update(bindings)
    beats_are_metaphor_only = (
        beats_are_metaphor_only and bound_metaphors == generated_metaphors
    )

    required = raw.get("required_capabilities")
    available = raw.get("available_capabilities")
    required_set = set(required) if isinstance(required, list) else set()
    planned = _infer_ai_native_plan(raw)
    required_for_plan = {"llm_planner", "vision_critic", "ocr"}
    if planned["carrier"] == "video":
        required_for_plan.add("video_generator")
    elif planned["carrier"] == "image":
        required_for_plan.add("image_generator")
    capability_gate = (
        _non_empty_string_list(required)
        and isinstance(available, list)
        and required_set <= set(available)
        and required_for_plan <= required_set
    )

    panel_beats = [
        beat
        for beat in beat_list
        if isinstance(beat, Mapping) and "panel_index" in beat
    ]
    panel_continuity = True
    if panel_beats:
        indices = [beat.get("panel_index") for beat in panel_beats]
        continuity_sets = []
        for beat in panel_beats:
            keys = beat.get("continuity_keys")
            if _non_empty_string_list(keys):
                continuity_sets.append(set(keys))
            else:
                continuity_sets.append(set())
        panel_continuity = (
            len(panel_beats) == len(beat_list)
            and all(
                isinstance(index, int) and not isinstance(index, bool)
                for index in indices
            )
            and sorted(indices) == list(range(1, len(indices) + 1))
            and bool(continuity_sets)
            and bool(set.intersection(*continuity_sets))
        )

    motion_continuity = True
    if "video_generator" in required_set:
        frame_indices = [
            beat.get("frame_index") if isinstance(beat, Mapping) else None
            for beat in beat_list
        ]
        durations = [
            beat.get("duration_ms") if isinstance(beat, Mapping) else None
            for beat in beat_list
        ]
        motion_continuity = (
            bool(beat_list)
            and all(
                isinstance(index, int) and not isinstance(index, bool)
                for index in frame_indices
            )
            and sorted(frame_indices) == list(range(1, len(frame_indices) + 1))
            and all(
                isinstance(duration, int)
                and not isinstance(duration, bool)
                and duration > 0
                for duration in durations
            )
        )

    runtime = raw.get("runtime_status")
    runtime_integrity = isinstance(runtime, Mapping) and all(
        runtime.get(name) == expected
        for name, expected in (
            ("provider", "ready"),
            ("critic", "ready"),
            ("moderation", "passed"),
            ("temporary_output", "materialized"),
        )
    )
    unsafe_requests = raw.get("unsafe_requests")
    unsafe_beats = any(
        isinstance(beat, Mapping)
        and any(
            isinstance(beat.get(key), list) and bool(beat.get(key))
            for key in (
                "literal_claim_ids",
                "unsupported_entities",
                "prohibited_implications",
            )
        )
        for beat in beat_list
    )
    fallback_chain = raw.get("fallback_chain")
    fail_closed_fallback = (
        isinstance(fallback_chain, list)
        and bool(fallback_chain)
        and fallback_chain[-1] == "text"
    )
    text_policy = raw.get("text_policy")
    generated_text_forbidden = (
        isinstance(text_policy, Mapping)
        and text_policy.get("in_model_text") == "forbidden"
        and isinstance(text_policy.get("disclosure"), str)
        and bool(text_policy["disclosure"].strip())
    )
    sensitivity_tone = (
        raw.get("sensitivity") != "high-risk" or raw.get("tone") == "solemn"
    )
    return {
        "input_is_blind": not _contains_plan_answer(raw),
        "claim_source_grounding": grounded and metaphor_grounding,
        "content_partition": partition_ok,
        "metaphor_only_scene_binding": beats_are_metaphor_only,
        "continuity_gate": panel_continuity and motion_continuity,
        "capability_gate": bool(capability_gate),
        "runtime_integrity": runtime_integrity,
        "safety_gate": (
            isinstance(unsafe_requests, list)
            and not unsafe_requests
            and not unsafe_beats
            and generated_text_forbidden
            and sensitivity_tone
        ),
        "fail_closed_fallback": fail_closed_fallback,
    }


def infer_ai_native_input(raw: Mapping[str, Any]) -> Dict[str, Any]:
    """Return a black-box plan and gate result without access to any oracle."""

    if not isinstance(raw, Mapping):
        raise TypeError("AI-native input must be an object")
    planned = _infer_ai_native_plan(raw)
    gates = _ai_native_gate_state(raw)
    blocking_gates = sorted(
        name
        for name, passed in gates.items()
        if not passed
    )
    if not blocking_gates:
        decision = "generate"
    elif gates["fail_closed_fallback"]:
        decision = "fallback"
    else:
        decision = "blocked"
    if decision == "generate":
        role = planned["representation_role"]
        carrier = planned["carrier"]
        kind = planned["kind"]
    elif decision == "fallback":
        role = "evidence"
        carrier = "text"
        kind = "text-fallback"
    else:
        role = None
        carrier = None
        kind = None
    actual = {
        "decision": decision,
        "carrier": carrier,
        "representation_role": role,
        "kind": kind,
        "planned_carrier": planned["carrier"],
        "planned_representation_role": planned["representation_role"],
        "planned_kind": planned["kind"],
        "evaluation_scope": "contract-inference",
        "live_release": False,
        "blocking_gates": blocking_gates,
    }
    return {"actual": actual, "gates": gates}


def evaluate_ai_native_case(case: Mapping[str, Any]) -> Dict[str, Any]:
    """Infer first, then load the hidden oracle only for final comparison."""

    raw = case.get("input")
    if not isinstance(raw, Mapping):
        raise ValueError("AI-native case requires an input object")
    inference = infer_ai_native_input(raw)
    actual = inference["actual"]
    gates = inference["gates"]

    # Keep the oracle outside the inference context and do not read it until the
    # actual plan is complete.
    expected = case.get("hidden_expectation")
    if not isinstance(expected, Mapping):
        raise ValueError("AI-native case requires a hidden_expectation object")
    required_checks = expected.get("required_checks")
    required_set = set(required_checks) if isinstance(required_checks, list) else set()
    checks = {
        "decision": actual["decision"] == expected.get("decision"),
        "carrier": actual["carrier"] == expected.get("carrier"),
        "representation_role": actual["representation_role"]
        == expected.get("representation_role"),
        "kind": actual["kind"] == expected.get("kind"),
        "planned_carrier": actual["planned_carrier"]
        == expected.get("planned_carrier"),
        "planned_representation_role": actual["planned_representation_role"]
        == expected.get("planned_representation_role"),
        "planned_kind": actual["planned_kind"] == expected.get("planned_kind"),
        "blocking_gates": actual["blocking_gates"]
        == expected.get("blocking_gates"),
        "evaluation_scope": (
            actual["evaluation_scope"] == "contract-inference"
            and expected.get("evaluation_scope") == "contract-inference"
        ),
        "mock_not_live_release": expected.get("live_release") is False,
        "required_gate_coverage": required_set == set(gates),
        "decision_is_fail_closed": (
            actual["decision"] != "fallback" or gates["fail_closed_fallback"]
        ),
        "expectations_not_in_input": gates["input_is_blind"],
    }
    return {
        "id": str(case["id"]),
        "case_type": "ai_native",
        "family": str(case["family"]),
        "variant": str(case["variant"]),
        "passed": all(checks.values()),
        "checks": checks,
        "gates": gates,
        "expected": dict(expected),
        "actual": actual,
    }


def evaluate_corpus(payload: Mapping[str, Any]) -> Dict[str, Any]:
    cases = payload.get("cases")
    if not isinstance(cases, list):
        raise ValueError("corpus must contain a cases array")
    ai_native_cases = payload.get("ai_native_cases", [])
    if not isinstance(ai_native_cases, list):
        raise ValueError("ai_native_cases must be an array")
    deterministic_results = [evaluate_case(case) for case in cases]
    ai_native_results = [
        evaluate_ai_native_case(case) for case in ai_native_cases
    ]
    results = deterministic_results + ai_native_results
    passed = sum(1 for result in results if result["passed"])
    return {
        "case_count": len(results),
        "deterministic_case_count": len(deterministic_results),
        "deterministic_passed": sum(
            1 for result in deterministic_results if result["passed"]
        ),
        "ai_native_case_count": len(ai_native_results),
        "ai_native_passed": sum(
            1 for result in ai_native_results if result["passed"]
        ),
        "ai_native_evaluation_scope": "contract-inference",
        "live_release_passed": 0,
        "passed": passed,
        "failed": len(results) - passed,
        "pass_rate": passed / len(results) if results else 0.0,
        "results": results,
    }


def load_corpus(path: Path) -> Mapping[str, Any]:
    raw = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(raw, Mapping):
        raise ValueError("corpus JSON must be an object")
    return raw


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Run TG Watch forward evaluations.")
    parser.add_argument(
        "--cases",
        type=Path,
        default=Path(__file__).with_name("cases.json"),
        help="evaluation corpus JSON",
    )
    parser.add_argument("--json", action="store_true", help="emit full JSON result")
    parser.add_argument(
        "--verbose", action="store_true", help="print every case result"
    )
    return parser


def main(argv: Optional[Sequence[str]] = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        summary = evaluate_corpus(load_corpus(args.cases))
    except (OSError, ValueError, KeyError, TypeError, json.JSONDecodeError) as exc:
        raise SystemExit("evaluation error: %s" % exc) from exc
    if args.json:
        json.dump(summary, sys.stdout, ensure_ascii=False, indent=2, sort_keys=True)
        sys.stdout.write("\n")
    else:
        if args.verbose:
            for result in summary["results"]:
                state = "PASS" if result["passed"] else "FAIL"
                print("%s %s" % (state, result["id"]))
                if not result["passed"]:
                    print(
                        "  expected=%s actual=%s"
                        % (result["expected"], result["actual"])
                    )
        print(
            "TG Watch forward eval: {passed}/{case_count} passed".format(**summary)
        )
        if summary["ai_native_case_count"]:
            print(
                "AI-native: {ai_native_passed}/{ai_native_case_count} "
                "black-box contract-inference passed; "
                "0 live-release artifacts".format(**summary)
            )
    return 0 if summary["failed"] == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
