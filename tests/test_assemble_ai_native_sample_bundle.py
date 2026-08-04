from __future__ import annotations

import sys
from pathlib import Path
import unittest


ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

from assemble_ai_native_sample_bundle import (  # noqa: E402
    REQUEST_IDS,
    critic_rank,
    require_highest_scoring_candidate,
    request_started_at_mapping,
)


def report(complementarity: float, mobile: float, *, passed: bool = True) -> dict:
    return {
        "pass": passed,
        "grounded": passed,
        "complementarity_score": complementarity,
        "mobile_score": mobile,
    }


class CandidateSelectionTests(unittest.TestCase):
    def test_request_start_records_require_exact_utc_coverage(self) -> None:
        values = [
            "%s=2026-08-04T04:10:00Z" % REQUEST_IDS[0],
            "%s=2026-08-04T04:11:00Z" % REQUEST_IDS[1],
        ]
        self.assertEqual(set(request_started_at_mapping(values)), set(REQUEST_IDS))
        with self.assertRaisesRegex(ValueError, "exact request IDs"):
            request_started_at_mapping(values[:1])
        with self.assertRaisesRegex(ValueError, "UTC RFC3339Z"):
            request_started_at_mapping(
                [
                    "%s=2026-08-04T12:10:00+08:00" % REQUEST_IDS[0],
                    values[1],
                ]
            )

    def test_rank_uses_fixed_aggregate_then_component_scores(self) -> None:
        self.assertGreater(critic_rank(report(96, 92), 0), critic_rank(report(94, 90), 1))
        self.assertGreater(critic_rank(report(95, 91), 0), critic_rank(report(94, 92), 1))

    def test_highest_scoring_passing_candidate_is_required(self) -> None:
        candidates = ("candidate-c", "candidate-d")
        critics = {
            "candidate-c": report(96, 92),
            "candidate-d": report(94, 90),
        }
        require_highest_scoring_candidate(
            critics,
            candidates,
            "candidate-c",
            minimum_complementarity=70,
            minimum_mobile=75,
        )
        with self.assertRaisesRegex(ValueError, "not the highest-scoring"):
            require_highest_scoring_candidate(
                critics,
                candidates,
                "candidate-d",
                minimum_complementarity=70,
                minimum_mobile=75,
            )

    def test_tie_uses_stable_candidate_order(self) -> None:
        candidates = ("candidate-c", "candidate-d")
        critics = {
            "candidate-c": report(95, 90),
            "candidate-d": report(95, 90),
        }
        require_highest_scoring_candidate(
            critics,
            candidates,
            "candidate-c",
            minimum_complementarity=70,
            minimum_mobile=75,
        )
        with self.assertRaisesRegex(ValueError, "not the highest-scoring"):
            require_highest_scoring_candidate(
                critics,
                candidates,
                "candidate-d",
                minimum_complementarity=70,
                minimum_mobile=75,
            )

    def test_selected_candidate_must_clear_every_gate(self) -> None:
        candidates = ("candidate-c", "candidate-d")
        critics = {
            "candidate-c": report(96, 74),
            "candidate-d": report(80, 80, passed=False),
        }
        with self.assertRaisesRegex(ValueError, "did not pass every fixed"):
            require_highest_scoring_candidate(
                critics,
                candidates,
                "candidate-c",
                minimum_complementarity=70,
                minimum_mobile=75,
            )


if __name__ == "__main__":
    unittest.main()
