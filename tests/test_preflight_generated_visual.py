from __future__ import annotations

import json
from pathlib import Path
import tempfile
import unittest


from scripts.generation_spec import GenerationPreflightReceipt
from scripts.preflight_generated_visual import preflight_generation
from tests.test_validate_generated_visual import (
    _attach_model_entity_audit,
    _generation_spec,
    _visual_spec,
    make_bundle,
)


class GeneratedVisualPreflightTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temp = tempfile.TemporaryDirectory()
        self.work = Path(self.temp.name)

    def tearDown(self) -> None:
        self.temp.cleanup()

    def test_preflight_binds_source_prompt_policy_and_contract(self) -> None:
        bundle = make_bundle(self.work)
        receipt = preflight_generation(
            visual_spec_raw=bundle["visual_spec"],
            generation_spec_raw=bundle["generation_spec"],
            source_payload_bytes=(self.work / "source.json").read_bytes(),
            runtime_policy_bytes=(self.work / "runtime-policy.json").read_bytes(),
            capability_snapshot_bytes=(
                self.work / "capability-snapshot.json"
            ).read_bytes(),
            reference_paths_by_id={},
            execution_mode="mock",
            run_id="fixture-independent-preflight-run",
        )
        self.assertEqual(receipt.status, "passed")

        self.assertEqual(receipt.version, "1.1")
        self.assertTrue(receipt.issued_at.endswith("Z"))
        self.assertEqual(receipt.digest(), receipt.to_dict()["receipt_sha256"])

    def test_preflight_replaces_later_external_entity_audit(self) -> None:
        bundle = make_bundle(self.work)
        spec = json.loads(json.dumps(bundle["generation_spec"]))
        spec["model_entity_audit"] = {"attacker": "stale external result"}

        receipt = preflight_generation(
            visual_spec_raw=bundle["visual_spec"],
            generation_spec_raw=spec,
            source_payload_bytes=(self.work / "source.json").read_bytes(),
            runtime_policy_bytes=(self.work / "runtime-policy.json").read_bytes(),
            capability_snapshot_bytes=(
                self.work / "capability-snapshot.json"
            ).read_bytes(),
            reference_paths_by_id={},
            execution_mode="mock",
            run_id="fixture-preflight-before-external-audit",
        )

        self.assertEqual(receipt.status, "passed")

    def test_v11_receipt_requires_timezone_aware_issued_at(self) -> None:
        bundle = make_bundle(self.work)
        receipt = preflight_generation(
            visual_spec_raw=bundle["visual_spec"],
            generation_spec_raw=bundle["generation_spec"],
            source_payload_bytes=(self.work / "source.json").read_bytes(),
            runtime_policy_bytes=(self.work / "runtime-policy.json").read_bytes(),
            capability_snapshot_bytes=(
                self.work / "capability-snapshot.json"
            ).read_bytes(),
            reference_paths_by_id={},
            execution_mode="mock",
            run_id="fixture-issued-at",
        )
        raw = receipt.to_dict()
        raw["issued_at"] = "2026-08-04T04:00:00"
        with self.assertRaisesRegex(ValueError, "include a timezone"):
            GenerationPreflightReceipt.from_dict(raw)

    def test_wrong_protected_source_path_fails_before_provider(self) -> None:
        spec_raw = _generation_spec(mode="mock")
        claim = spec_raw["truth_contract"]["claims"][0]
        claim.update(
            {
                "text": "Subject: Donald Trump",
                "source_paths": ["$.facts[0].label", "$.facts[0].text"],
                "source_template": "{0}: {1}",
                "risk": "identity",
                "role": "identity",
                "sensitivity": "sensitive",
                "allowed_entities": ["lighthouse", "barrier", "Donald Trump"],
            }
        )
        spec_raw["scene_beats"][0][
            "description"
        ] += " Donald Trump stands beside the lighthouse."
        spec_raw["sensitivity"] = "sensitive"
        spec_raw["model_entity_inventory"].append(
            {
                "surface": "Donald Trump",
                "metaphor_id": "m1",
                "source_claim_id": "c1",
                "entity_class": "person",
                "authorization_source_paths": ["$.facts[0].label"],
            }
        )
        _attach_model_entity_audit(spec_raw, "mock")
        visual_raw = _visual_spec()
        visual_raw["evidence"] = [
            {
                "label": "Field",
                "value": "Subject",
                "role": "source",
                "source_path": "$.facts[0].label",
                "source_value_json": '"Subject"',
                "representation_authority": "source",
            },
            {
                "label": "Subject",
                "value": "Donald Trump",
                "role": "status",
                "source_path": "$.facts[0].text",
                "source_value_json": '"Donald Trump"',
                "representation_authority": "source",
            },
        ]
        visual_raw["model_gate"]["external_payload_allowed"] = True
        source = json.dumps(
            {"facts": [{"label": "Subject", "text": "Donald Trump"}]},
            sort_keys=True,
            separators=(",", ":"),
        ).encode("utf-8")
        with self.assertRaisesRegex(ValueError, "not exactly authorized"):
            preflight_generation(
                visual_spec_raw=visual_raw,
                generation_spec_raw=spec_raw,
                source_payload_bytes=source,
                runtime_policy_bytes=b"{}",
                capability_snapshot_bytes=b"{}",
                reference_paths_by_id={},
                execution_mode="mock",
                run_id="fixture-wrong-source-preflight-run",
            )

    def test_runtime_policy_authority_fails_before_provider(self) -> None:
        attacks = ("gate_mismatch", "unauthorized_send", "missing_authority")
        for attack in attacks:
            with self.subTest(attack=attack):
                bundle = make_bundle(self.work)
                visual = json.loads(json.dumps(bundle["visual_spec"]))
                policy = json.loads(
                    (self.work / "runtime-policy.json").read_text(encoding="utf-8")
                )
                expected = ""
                if attack == "gate_mismatch":
                    policy["model_gate"]["external_payload_allowed"] = False
                    expected = "model_gate differs"
                elif attack == "unauthorized_send":
                    visual["model_gate"]["external_payload_allowed"] = False
                    policy["model_gate"]["external_payload_allowed"] = False
                    policy["source_payload_sent"] = True
                    expected = "without authorization"
                else:
                    policy.pop("authority_source")
                    expected = "authority_source is missing"

                with self.assertRaisesRegex(ValueError, expected):
                    preflight_generation(
                        visual_spec_raw=visual,
                        generation_spec_raw=bundle["generation_spec"],
                        source_payload_bytes=(self.work / "source.json").read_bytes(),
                        runtime_policy_bytes=json.dumps(
                            policy,
                            sort_keys=True,
                            separators=(",", ":"),
                        ).encode("utf-8"),
                        capability_snapshot_bytes=(
                            self.work / "capability-snapshot.json"
                        ).read_bytes(),
                        reference_paths_by_id={},
                        execution_mode="mock",
                        run_id="fixture-runtime-policy-%s" % attack,
                    )

    def test_sensitive_live_prompt_requires_explicit_external_authorization(self) -> None:
        bundle = make_bundle(self.work)
        visual = json.loads(json.dumps(bundle["visual_spec"]))
        visual["model_gate"]["external_payload_allowed"] = False
        generation = json.loads(json.dumps(bundle["generation_spec"]))
        generation["sensitivity"] = "sensitive"
        generation["truth_contract"]["claims"][0]["sensitivity"] = "sensitive"
        policy = json.loads(
            (self.work / "runtime-policy.json").read_text(encoding="utf-8")
        )
        policy["model_gate"]["external_payload_allowed"] = False
        policy_bytes = json.dumps(
            policy,
            sort_keys=True,
            separators=(",", ":"),
        ).encode("utf-8")

        with self.assertRaisesRegex(
            ValueError,
            "sensitive/high-risk live generation requires explicit",
        ):
            preflight_generation(
                visual_spec_raw=visual,
                generation_spec_raw=generation,
                source_payload_bytes=(self.work / "source.json").read_bytes(),
                runtime_policy_bytes=policy_bytes,
                capability_snapshot_bytes=(
                    self.work / "capability-snapshot.json"
                ).read_bytes(),
                reference_paths_by_id={},
                execution_mode="live",
                run_id="sensitive-live-preflight",
            )

        receipt = preflight_generation(
            visual_spec_raw=visual,
            generation_spec_raw=generation,
            source_payload_bytes=(self.work / "source.json").read_bytes(),
            runtime_policy_bytes=policy_bytes,
            capability_snapshot_bytes=(
                self.work / "capability-snapshot.json"
            ).read_bytes(),
            reference_paths_by_id={},
            execution_mode="mock",
            run_id="sensitive-local-mock-preflight",
        )
        self.assertEqual(receipt.status, "passed")

        visual["model_gate"]["external_payload_allowed"] = True
        policy["model_gate"]["external_payload_allowed"] = True
        authorized_policy_bytes = json.dumps(
            policy,
            sort_keys=True,
            separators=(",", ":"),
        ).encode("utf-8")
        authorized = preflight_generation(
            visual_spec_raw=visual,
            generation_spec_raw=generation,
            source_payload_bytes=(self.work / "source.json").read_bytes(),
            runtime_policy_bytes=authorized_policy_bytes,
            capability_snapshot_bytes=(
                self.work / "capability-snapshot.json"
            ).read_bytes(),
            reference_paths_by_id={},
            execution_mode="live",
            run_id="sensitive-authorized-live-preflight",
        )
        self.assertEqual(authorized.status, "passed")

    def test_unresolved_model_capability_fails_before_provider(self) -> None:
        bundle = make_bundle(self.work)
        spec = json.loads(json.dumps(bundle["generation_spec"]))
        spec["required_capabilities"].append("reference_images")
        snapshot = json.loads(
            (self.work / "capability-snapshot.json").read_text(encoding="utf-8")
        )
        snapshot["capability_resolution"]["reference_images"] = False

        with self.assertRaisesRegex(ValueError, "lacks required capabilities"):
            preflight_generation(
                visual_spec_raw=bundle["visual_spec"],
                generation_spec_raw=spec,
                source_payload_bytes=(self.work / "source.json").read_bytes(),
                runtime_policy_bytes=(self.work / "runtime-policy.json").read_bytes(),
                capability_snapshot_bytes=json.dumps(
                    snapshot,
                    sort_keys=True,
                    separators=(",", ":"),
                ).encode("utf-8"),
                reference_paths_by_id={},
                execution_mode="mock",
                run_id="fixture-unresolved-capability",
            )

    def test_unresolved_model_identity_fails_before_provider(self) -> None:
        bundle = make_bundle(self.work)
        snapshot = json.loads(
            (self.work / "capability-snapshot.json").read_text(encoding="utf-8")
        )
        snapshot["model"]["version"] = ""

        with self.assertRaisesRegex(ValueError, "model.version is missing"):
            preflight_generation(
                visual_spec_raw=bundle["visual_spec"],
                generation_spec_raw=bundle["generation_spec"],
                source_payload_bytes=(self.work / "source.json").read_bytes(),
                runtime_policy_bytes=(self.work / "runtime-policy.json").read_bytes(),
                capability_snapshot_bytes=json.dumps(
                    snapshot,
                    sort_keys=True,
                    separators=(",", ":"),
                ).encode("utf-8"),
                reference_paths_by_id={},
                execution_mode="mock",
                run_id="fixture-unresolved-model",
            )


if __name__ == "__main__":
    unittest.main()
