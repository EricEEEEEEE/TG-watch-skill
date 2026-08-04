from __future__ import annotations

import base64
from contextlib import contextmanager, redirect_stdout
import copy
import hashlib
import io
import json
import os
from pathlib import Path
import secrets
import stat
import subprocess
import sys
import tempfile
import unittest
from unittest import mock


ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

from release_attestation import (  # noqa: E402
    AttestationError,
    DuplicateKeyError,
    assert_external_public_key,
    assert_private_key_secure,
    create_attestation,
    load_json_strict,
    public_key_fingerprint,
    sign_statement,
    verify_attestation,
)
import sign_release_attestation as signer  # noqa: E402


def sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def write_json(path: Path, value: object) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        json.dumps(value, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )


class DetachedReleaseAttestationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.keys_temp = tempfile.TemporaryDirectory()
        cls.keys_dir = Path(cls.keys_temp.name).resolve()
        cls.private_key = cls.keys_dir / "attestor-private.pem"
        cls.public_key = cls.keys_dir / "attestor-public.pem"
        cls.other_private_key = cls.keys_dir / "other-private.pem"
        cls.other_public_key = cls.keys_dir / "other-public.pem"
        for private_key, public_key in (
            (cls.private_key, cls.public_key),
            (cls.other_private_key, cls.other_public_key),
        ):
            subprocess.run(
                [
                    "openssl",
                    "genpkey",
                    "-algorithm",
                    "RSA",
                    "-pkeyopt",
                    "rsa_keygen_bits:3072",
                    "-out",
                    str(private_key),
                ],
                check=True,
                capture_output=True,
            )
            os.chmod(private_key, 0o600)
            subprocess.run(
                [
                    "openssl",
                    "pkey",
                    "-in",
                    str(private_key),
                    "-pubout",
                    "-out",
                    str(public_key),
                ],
                check=True,
                capture_output=True,
            )

    @classmethod
    def tearDownClass(cls) -> None:
        cls.keys_temp.cleanup()

    def setUp(self) -> None:
        self.temp = tempfile.TemporaryDirectory()
        self.temp_root = Path(self.temp.name).resolve()
        self.repo = self.temp_root / "repo"
        self.sample = self.repo / "sample"
        self.sample.mkdir(parents=True)
        self.bundle_path = self.sample / "release-bundle.json"
        self.attestation_path = self.temp_root / "detached-attestation.json"
        self.nonce = base64.urlsafe_b64encode(secrets.token_bytes(32)).rstrip(b"=").decode()
        self.attestor_id = "independent-audit-prod"
        self.audience = "tg-watch/release"
        self.release_id = "release-test-001"
        self.issued_at = "2026-08-04T12:00:00Z"
        self._write_fixture_bundle()
        self._sign_current_bundle()

    def tearDown(self) -> None:
        self.temp.cleanup()

    def _artifact(self, relative: str, payload: bytes) -> dict[str, str]:
        path = self.sample / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(payload)
        return {"path": relative, "sha256": sha256(path)}

    def _json_artifact(self, relative: str, value: object) -> dict[str, str]:
        path = self.sample / relative
        write_json(path, value)
        return {"path": relative, "sha256": sha256(path)}

    def _write_fixture_bundle(self) -> None:
        candidate = self._artifact("candidate.png", b"candidate-v1")
        final = self._artifact("final.png", b"final-v1")
        source = self._json_artifact("source.json", {"input": 17})
        prompt_path = self.sample / "prompt.json"
        write_json(prompt_path, {"prompt": "paper collage"})
        runtime = self._json_artifact("audit/runtime.json", {"allowed": True})
        capability = self._json_artifact(
            "audit/capability.json", {"image_generator": True}
        )
        request_id = "request-live-001"
        model = {"provider": "image-provider", "id": "image-model", "version": "1"}
        prompt_digest = sha256(prompt_path)
        receipt_digest = "a" * 64
        provider_metadata_value = {
            "model": model,
            "request_ids": [request_id],
            "candidate_hashes": [candidate["sha256"]],
            "prompt_sha256": prompt_digest,
        }
        provider = self._json_artifact(
            "audit/provider.json", provider_metadata_value
        )
        blind_reports = {
            candidate["sha256"]: {
                "description": "paper fragments narrow to one path",
                "provenance": {"request_id": request_id},
            }
        }
        critic_reports = {
            candidate["sha256"]: {
                "pass": True,
                "mapping_confidence": 0.98,
                "provenance": {"request_id": request_id},
            }
        }
        safety_reports = {
            candidate["sha256"]: {
                "passed": True,
                "provenance": {"request_id": request_id},
            }
        }
        moderation_reports = {
            candidate["sha256"]: {
                "status": "not_exposed",
                "provenance": {"request_id": request_id},
            }
        }
        candidate_ocr = {
            candidate["sha256"]: {
                "verified_text": [],
                "provenance": {"request_id": request_id},
            }
        }
        final_ocr = {
            "verified_text": ["信号漏斗"],
            "human_verified_regions": [
                {
                    "artifact_sha256": final["sha256"],
                    "reviewer_id": "human-reviewer-1",
                }
            ],
        }
        audit_artifacts = {
            "runtime_policy": runtime,
            "capability_snapshot": capability,
            "provider_metadata": provider,
            "blind_vlm_report": self._json_artifact(
                "audit/blind.json", blind_reports
            ),
            "grounding_critic_report": self._json_artifact(
                "audit/critic.json", critic_reports
            ),
            "independent_safety_report": self._json_artifact(
                "audit/safety.json", safety_reports
            ),
            "ocr_verification": self._json_artifact(
                "audit/ocr.json",
                {"candidate_reports": candidate_ocr, "final_overlay": final_ocr},
            ),
        }
        mobile = self._artifact("mobile/320.png", b"mobile-v1")
        bundle = {
            "schema_version": "1.0",
            "source_payload_artifact": source,
            "generation_spec": {
                "model_entity_audit": {
                    "detected_entities": ["abstract fragments"],
                    "provenance": {"run_id": "entity-audit-1"},
                }
            },
            "generation_manifest": {
                "model": model,
                "request_ids": [request_id],
                "candidate_hashes": [candidate["sha256"]],
                "candidate_prompt_sha256": {candidate["sha256"]: prompt_digest},
                "request_preflight_receipt_sha256": {
                    request_id: receipt_digest
                },
                "candidate_seeds": {candidate["sha256"]: "provider-managed"},
                "candidate_rounds": {candidate["sha256"]: 1},
                "selected_candidate_hash": candidate["sha256"],
                "final_artifact_sha256": final["sha256"],
                "blind_vlm_reports": blind_reports,
                "critic_reports": critic_reports,
                "safety_reports": safety_reports,
                "moderation_reports": moderation_reports,
                "ocr_reports": candidate_ocr,
            },
            "candidate_artifacts": {candidate["sha256"]: candidate["path"]},
            "candidate_prompt_artifacts": {
                candidate["sha256"]: "prompt.json"
            },
            "final_artifact": {
                **final,
                "deterministic_overlay": {"ocr_report": final_ocr},
            },
            "mobile_preview_artifacts": {"320": mobile},
            "audit_artifacts": audit_artifacts,
            "preflight_receipt": {
                "status": "passed",
                "receipt_sha256": receipt_digest,
            },
            "preflight_runtime_policy_artifact": runtime,
            "preflight_capability_snapshot_artifact": capability,
        }
        write_json(self.bundle_path, bundle)

    def _sign_current_bundle(self) -> None:
        envelope = create_attestation(
            self.bundle_path,
            base_dir=self.sample,
            repository_root=self.repo,
            private_key=self.private_key,
            public_key=self.public_key,
            attestor_id=self.attestor_id,
            audience=self.audience,
            release_id=self.release_id,
            nonce=self.nonce,
            issued_at=self.issued_at,
        )
        write_json(self.attestation_path, envelope)

    @staticmethod
    def _inject_top_level_json(path: Path, fragment: bytes) -> None:
        payload = path.read_bytes().rstrip()
        if not payload.endswith(b"}"):
            raise AssertionError("fixture must be a top-level JSON object")
        path.write_bytes(payload[:-1] + b"," + fragment + b"}\n")

    def _verify(self, **overrides: object):
        arguments = {
            "base_dir": self.sample,
            "repository_root": self.repo,
            "trusted_public_key": self.public_key,
            "expected_attestor_id": self.attestor_id,
            "expected_audience": self.audience,
            "expected_release_id": self.release_id,
            "expected_nonce": self.nonce,
        }
        arguments.update(overrides)
        return verify_attestation(
            self.bundle_path,
            self.attestation_path,
            **arguments,
        )

    def _signer_command(self, output: Path) -> list[str]:
        return [
            sys.executable,
            str(ROOT / "scripts" / "sign_release_attestation.py"),
            str(self.bundle_path),
            "--base-dir",
            str(self.sample),
            "--repository-root",
            str(self.repo),
            "--private-key",
            str(self.private_key),
            "--public-key",
            str(self.public_key),
            "--attestor-id",
            self.attestor_id,
            "--audience",
            self.audience,
            "--release-id",
            self.release_id,
            "--nonce=" + self.nonce,
            "--issued-at",
            self.issued_at,
            "--out",
            str(output),
        ]

    def test_valid_attestation_verifies_with_external_key(self) -> None:
        result = self._verify()
        self.assertEqual(result.bundle_file_sha256, sha256(self.bundle_path))
        self.assertEqual(result.release_id, self.release_id)

    def test_synchronized_report_and_hash_tampering_fails(self) -> None:
        bundle = json.loads(self.bundle_path.read_text(encoding="utf-8"))
        candidate = bundle["generation_manifest"]["candidate_hashes"][0]
        bundle["generation_manifest"]["blind_vlm_reports"][candidate][
            "description"
        ] = "tampered but internally synchronized"
        blind_path = self.sample / "audit/blind.json"
        write_json(
            blind_path,
            bundle["generation_manifest"]["blind_vlm_reports"],
        )
        bundle["audit_artifacts"]["blind_vlm_report"]["sha256"] = sha256(blind_path)
        write_json(self.bundle_path, bundle)
        with self.assertRaisesRegex(AttestationError, "different bundle bytes"):
            self._verify()

    def test_old_attestation_cannot_be_replayed_on_changed_bundle(self) -> None:
        bundle = json.loads(self.bundle_path.read_text(encoding="utf-8"))
        bundle["release_note"] = "different bundle"
        write_json(self.bundle_path, bundle)
        with self.assertRaisesRegex(AttestationError, "different bundle bytes"):
            self._verify()

    def test_wrong_key_fails(self) -> None:
        with self.assertRaisesRegex(AttestationError, "trusted public key"):
            self._verify(trusted_public_key=self.other_public_key)

    def test_external_context_substitution_fails(self) -> None:
        wrong_nonce = base64.urlsafe_b64encode(secrets.token_bytes(32)).rstrip(b"=").decode()
        cases = {
            "expected_attestor_id": "different-attestor",
            "expected_audience": "different-audience",
            "expected_release_id": "different-release",
            "expected_nonce": wrong_nonce,
        }
        for name, value in cases.items():
            with self.subTest(name=name):
                with self.assertRaisesRegex(AttestationError, "external expectation"):
                    self._verify(**{name: value})

    def test_signed_statement_requires_exact_evidence_keys(self) -> None:
        envelope = copy.deepcopy(load_json_strict(self.attestation_path))
        signed = dict(envelope["signed"])
        evidence = dict(signed["evidence"])
        evidence.pop("moderation_reports_sha256")
        signed["evidence"] = evidence
        signature = sign_statement(signed, self.private_key)
        malformed = {
            "signed": signed,
            "signature_b64": base64.b64encode(signature).decode("ascii"),
        }
        write_json(self.attestation_path, malformed)
        with self.assertRaisesRegex(AttestationError, "exact v1 evidence key set"):
            self._verify()

    def test_strict_json_rejects_duplicate_keys(self) -> None:
        duplicate = self.temp_root / "duplicate.json"
        duplicate.write_text(
            '{"signed":{},"signed":{},"signature_b64":"x"}',
            encoding="utf-8",
        )
        with self.assertRaises(DuplicateKeyError):
            load_json_strict(duplicate)

    def test_strict_json_rejects_nonfinite_numbers(self) -> None:
        for index, raw in enumerate(("NaN", "Infinity", "1e999", "-1e999")):
            with self.subTest(raw=raw):
                nonfinite = self.temp_root / ("nonfinite-%d.json" % index)
                nonfinite.write_text('{"score":%s}' % raw, encoding="utf-8")
                with self.assertRaisesRegex(
                    AttestationError,
                    "non-finite JSON number",
                ):
                    load_json_strict(nonfinite)

    def test_overflow_number_in_bundle_is_rejected(self) -> None:
        self._inject_top_level_json(self.bundle_path, b'"overflow":1e999')

        with self.assertRaisesRegex(AttestationError, "non-finite JSON number"):
            self._sign_current_bundle()

    def test_overflow_number_in_attestation_is_rejected(self) -> None:
        self._inject_top_level_json(
            self.attestation_path,
            b'"overflow":-1e999',
        )

        with self.assertRaisesRegex(AttestationError, "non-finite JSON number"):
            self._verify()

    def test_overflow_number_in_audit_artifact_is_rejected(self) -> None:
        blind_path = self.sample / "audit/blind.json"
        self._inject_top_level_json(blind_path, b'"overflow":1e999')
        bundle = json.loads(self.bundle_path.read_text(encoding="utf-8"))
        bundle["audit_artifacts"]["blind_vlm_report"]["sha256"] = sha256(
            blind_path
        )
        write_json(self.bundle_path, bundle)

        with self.assertRaisesRegex(AttestationError, "non-finite JSON number"):
            self._sign_current_bundle()

    def test_duplicate_keys_in_signed_audit_evidence_are_rejected(self) -> None:
        bundle = json.loads(self.bundle_path.read_text(encoding="utf-8"))
        candidate = bundle["generation_manifest"]["candidate_hashes"][0]
        legitimate = json.dumps(
            bundle["generation_manifest"]["blind_vlm_reports"][candidate],
            ensure_ascii=False,
            separators=(",", ":"),
        )
        blind_path = self.sample / "audit/blind.json"
        blind_path.write_text(
            "{%s:{\"description\":\"malicious first value\"},%s:%s}\n"
            % (json.dumps(candidate), json.dumps(candidate), legitimate),
            encoding="utf-8",
        )
        bundle["audit_artifacts"]["blind_vlm_report"]["sha256"] = sha256(
            blind_path
        )
        write_json(self.bundle_path, bundle)

        with self.assertRaises(DuplicateKeyError):
            self._sign_current_bundle()

    def test_tampered_issued_at_fails_signature(self) -> None:
        envelope = json.loads(self.attestation_path.read_text(encoding="utf-8"))
        envelope["signed"]["issued_at"] = "2026-08-04T12:00:01Z"
        write_json(self.attestation_path, envelope)
        with self.assertRaisesRegex(AttestationError, "OpenSSL rejected"):
            self._verify()

    def test_private_key_inside_repository_is_rejected(self) -> None:
        in_repo = self.repo / "private.pem"
        in_repo.write_bytes(self.private_key.read_bytes())
        os.chmod(in_repo, 0o600)
        with self.assertRaisesRegex(AttestationError, "must not be stored"):
            assert_private_key_secure(in_repo, self.repo)

    def test_private_key_permissions_are_rejected(self) -> None:
        insecure = self.temp_root / "insecure-private.pem"
        insecure.write_bytes(self.private_key.read_bytes())
        os.chmod(insecure, 0o644)
        with self.assertRaisesRegex(AttestationError, "permissions"):
            assert_private_key_secure(insecure, self.repo)

    def test_public_key_path_rejects_repo_controlled_parent_symlink(self) -> None:
        linked_directory = self.repo / "external-key-directory"
        linked_directory.symlink_to(self.keys_dir, target_is_directory=True)
        deceptive_path = linked_directory / self.public_key.name

        with self.assertRaisesRegex(AttestationError, "symlink|external"):
            assert_external_public_key(deceptive_path, self.repo)

    def test_public_key_source_retarget_does_not_change_open_once_snapshot(self) -> None:
        original = self.public_key.read_bytes()

        def fingerprint_then_retarget(path: Path, openssl: str = "openssl") -> str:
            fingerprint = public_key_fingerprint(path, openssl)
            self.public_key.write_bytes(self.other_public_key.read_bytes())
            return fingerprint

        try:
            with mock.patch(
                "release_attestation.public_key_fingerprint",
                side_effect=fingerprint_then_retarget,
            ):
                result = self._verify()
            self.assertEqual(result.release_id, self.release_id)
        finally:
            self.public_key.write_bytes(original)

    def test_key_paths_retargeted_after_policy_check_cannot_swap_signing_pair(
        self,
    ) -> None:
        original_private = self.private_key.read_bytes()
        original_public = self.public_key.read_bytes()
        original_fingerprint = public_key_fingerprint(self.public_key)

        def private_snapshot_then_retarget(path: Path, root: Path):
            snapshot = assert_private_key_secure(path, root)
            self.private_key.write_bytes(self.other_private_key.read_bytes())
            os.chmod(self.private_key, 0o600)
            return snapshot

        def public_snapshot_then_retarget(path: Path, root: Path):
            snapshot = assert_external_public_key(path, root)
            self.public_key.write_bytes(self.other_public_key.read_bytes())
            return snapshot

        try:
            with mock.patch(
                "release_attestation.assert_private_key_secure",
                side_effect=private_snapshot_then_retarget,
            ), mock.patch(
                "release_attestation.assert_external_public_key",
                side_effect=public_snapshot_then_retarget,
            ):
                envelope = create_attestation(
                    self.bundle_path,
                    base_dir=self.sample,
                    repository_root=self.repo,
                    private_key=self.private_key,
                    public_key=self.public_key,
                    attestor_id=self.attestor_id,
                    audience=self.audience,
                    release_id=self.release_id,
                    nonce=self.nonce,
                    issued_at=self.issued_at,
                )
            self.assertEqual(
                envelope["signed"]["signing_key_spki_sha256"],
                original_fingerprint,
            )
        finally:
            self.private_key.write_bytes(original_private)
            os.chmod(self.private_key, 0o600)
            self.public_key.write_bytes(original_public)

    def test_validator_supplied_bundle_snapshot_cannot_be_swapped_for_signed_path(
        self,
    ) -> None:
        unsigned = json.loads(self.bundle_path.read_text(encoding="utf-8"))
        unsigned["release_note"] = "different unsigned validator snapshot"
        unsigned_payload = (
            json.dumps(unsigned, ensure_ascii=False, indent=2) + "\n"
        ).encode("utf-8")

        with self.assertRaisesRegex(AttestationError, "different bundle bytes"):
            self._verify(bundle_snapshot=unsigned_payload)

    def test_external_spki_fingerprint_pin_is_enforced(self) -> None:
        fingerprint = public_key_fingerprint(self.public_key)
        self.assertEqual(
            self._verify(
                expected_signing_key_spki_sha256=fingerprint
            ).signing_key_spki_sha256,
            fingerprint,
        )
        with self.assertRaisesRegex(AttestationError, "pinned fingerprint"):
            self._verify(expected_signing_key_spki_sha256="0" * 64)

    def test_repository_root_cannot_be_narrowed_to_hide_repo_key(self) -> None:
        in_repo = self.repo / "private.pem"
        in_repo.write_bytes(self.private_key.read_bytes())
        os.chmod(in_repo, 0o600)
        with self.assertRaisesRegex(AttestationError, "must contain bundle"):
            create_attestation(
                self.bundle_path,
                base_dir=self.sample,
                repository_root=self.sample / "audit",
                private_key=in_repo,
                public_key=self.public_key,
                attestor_id=self.attestor_id,
                audience=self.audience,
                release_id=self.release_id,
                nonce=self.nonce,
                issued_at=self.issued_at,
            )

    def test_signer_cli_writes_a_verifiable_detached_file(self) -> None:
        cli_output = self.temp_root / "cli-attestation.json"
        completed = subprocess.run(
            self._signer_command(cli_output),
            check=False,
            capture_output=True,
            text=True,
        )
        self.assertEqual(completed.returncode, 0, completed.stderr)
        result = verify_attestation(
            self.bundle_path,
            cli_output,
            base_dir=self.sample,
            repository_root=self.repo,
            trusted_public_key=self.public_key,
            expected_attestor_id=self.attestor_id,
            expected_audience=self.audience,
            expected_release_id=self.release_id,
            expected_nonce=self.nonce,
        )
        self.assertEqual(result.attestor_id, self.attestor_id)
        self.assertEqual(stat.S_IMODE(cli_output.stat().st_mode), 0o600)

    def test_signer_uses_one_bundle_snapshot_for_collision_scan_and_signature(
        self,
    ) -> None:
        cli_output = self.temp_root / "single-snapshot-attestation.json"
        initial_payload = self.bundle_path.read_bytes()
        real_output_target = signer._safe_output_target

        @contextmanager
        def mutate_after_scan(
            output: Path,
            protected_inputs: set[Path],
            protected_identities: frozenset[tuple[int, int]],
        ):
            with real_output_target(
                output,
                protected_inputs,
                protected_identities,
            ) as target:
                changed = json.loads(
                    self.bundle_path.read_text(encoding="utf-8")
                )
                changed["release_note"] = "swapped after collision inventory"
                write_json(self.bundle_path, changed)
                yield target

        with mock.patch.object(
            signer,
            "_safe_output_target",
            side_effect=mutate_after_scan,
        ), redirect_stdout(io.StringIO()):
            result = signer.main(self._signer_command(cli_output)[2:])

        self.assertEqual(result, 0)
        envelope = load_json_strict(cli_output)
        self.assertEqual(
            envelope["signed"]["bundle_file_sha256"],
            hashlib.sha256(initial_payload).hexdigest(),
        )

    def test_signer_artifact_retarget_cannot_overwrite_signed_evidence(self) -> None:
        output = self.temp_root / "artifact-retarget-attestation.json"
        blind_path = self.sample / "audit/blind.json"
        legitimate_evidence = blind_path.read_bytes()
        blind_metadata = blind_path.stat()
        blind_identity = (blind_metadata.st_dev, blind_metadata.st_ino)
        output.write_bytes(legitimate_evidence)
        real_output_target = signer._safe_output_target

        @contextmanager
        def retarget_after_evidence_snapshot(
            candidate: Path,
            protected_inputs: set[Path],
            protected_identities: frozenset[tuple[int, int]],
        ):
            self.assertIn(blind_identity, protected_identities)
            blind_path.unlink()
            blind_path.symlink_to(output)
            with real_output_target(
                candidate,
                protected_inputs,
                protected_identities,
            ) as target:
                yield target

        with mock.patch.object(
            signer,
            "_safe_output_target",
            side_effect=retarget_after_evidence_snapshot,
        ), redirect_stdout(io.StringIO()):
            with self.assertRaisesRegex(SystemExit, "must not already exist"):
                signer.main(self._signer_command(output)[2:])

        self.assertEqual(output.read_bytes(), legitimate_evidence)

    def test_signer_output_symlink_cannot_overwrite_target(self) -> None:
        victim = self.temp_root / "victim.txt"
        victim.write_text("do not overwrite", encoding="utf-8")
        output = self.temp_root / "release-attestation-link.json"
        output.symlink_to(victim)

        completed = subprocess.run(
            self._signer_command(output),
            check=False,
            capture_output=True,
            text=True,
        )

        self.assertNotEqual(completed.returncode, 0)
        self.assertEqual(victim.read_text(encoding="utf-8"), "do not overwrite")

    def test_signer_output_parent_symlink_is_rejected(self) -> None:
        external = self.temp_root / "external-output"
        external.mkdir()
        linked_parent = self.repo / "linked-output"
        linked_parent.symlink_to(external, target_is_directory=True)

        completed = subprocess.run(
            self._signer_command(linked_parent / "attestation.json"),
            check=False,
            capture_output=True,
            text=True,
        )

        self.assertNotEqual(completed.returncode, 0)
        self.assertFalse((external / "attestation.json").exists())

    def test_signer_output_cannot_collide_with_bundle_or_evidence(self) -> None:
        for protected in (self.bundle_path, self.sample / "audit/blind.json"):
            with self.subTest(protected=protected):
                before = protected.read_bytes()
                completed = subprocess.run(
                    self._signer_command(protected),
                    check=False,
                    capture_output=True,
                    text=True,
                )
                self.assertNotEqual(completed.returncode, 0)
                self.assertEqual(protected.read_bytes(), before)

    def test_signer_holds_output_parent_fd_across_publish(self) -> None:
        output_parent = self.temp_root / "output-parent"
        output_parent.mkdir()
        moved_output_parent = self.temp_root / "moved-output-parent"
        protected_parent = self.temp_root / "protected-parent"
        protected_parent.mkdir()
        protected = protected_parent / "attestation.json"
        protected.write_bytes(b"protected-input")
        output = output_parent / "attestation.json"

        with signer._safe_output_target(output, {protected}) as target:
            output_parent.rename(moved_output_parent)
            protected_parent.rename(output_parent)
            with self.assertRaisesRegex(AttestationError, "parent changed"):
                signer._atomic_write_secure(target, b"signed-attestation")

        self.assertEqual(
            (output_parent / "attestation.json").read_bytes(),
            b"protected-input",
        )
        self.assertFalse((moved_output_parent / "attestation.json").exists())

    def test_signer_rejects_output_parent_swap_during_initial_open(self) -> None:
        output_parent = self.temp_root / "initial-output-parent"
        output_parent.mkdir()
        moved_output_parent = self.temp_root / "initial-output-parent-old"
        replacement_parent = self.temp_root / "initial-output-parent-new"
        replacement_parent.mkdir()
        output = output_parent / "attestation.json"
        real_open = signer._open_directory_fd

        def swap_then_open(path: Path) -> int:
            output_parent.rename(moved_output_parent)
            replacement_parent.rename(output_parent)
            return real_open(path)

        with mock.patch.object(
            signer,
            "_open_directory_fd",
            side_effect=swap_then_open,
        ):
            with self.assertRaisesRegex(AttestationError, "changed"):
                with signer._safe_output_target(output, set()):
                    self.fail("retargeted parent must not be yielded")

    def test_signer_rechecks_protected_inode_before_atomic_publish(self) -> None:
        output_parent = self.temp_root / "hardlink-output-parent"
        output_parent.mkdir()
        protected = self.temp_root / "protected-input.json"
        protected.write_bytes(b"protected-input")
        output = output_parent / "attestation.json"

        with signer._safe_output_target(output, {protected}) as target:
            os.link(protected, output)
            with self.assertRaisesRegex(AttestationError, "collides"):
                signer._atomic_write_secure(target, b"signed-attestation")

        self.assertEqual(protected.read_bytes(), b"protected-input")
        self.assertEqual(output.read_bytes(), b"protected-input")

    def test_signer_atomic_no_clobber_blocks_postcheck_destination_swap(self) -> None:
        output_parent = self.temp_root / "atomic-race-output-parent"
        output_parent.mkdir()
        protected = self.temp_root / "atomic-race-protected.json"
        protected.write_bytes(b"protected-input")
        output = output_parent / "attestation.json"

        with signer._safe_output_target(output, {protected}) as target:
            real_destination_metadata = signer._destination_metadata

            def stale_check_then_move_protected(current_target):
                result = real_destination_metadata(current_target)
                self.assertIsNone(result)
                protected.rename(output)
                return result

            with mock.patch.object(
                signer,
                "_destination_metadata",
                side_effect=stale_check_then_move_protected,
            ):
                with self.assertRaisesRegex(
                    AttestationError,
                    "atomic publish",
                ):
                    signer._atomic_write_secure(target, b"signed-attestation")

        self.assertFalse(protected.exists())
        self.assertEqual(output.read_bytes(), b"protected-input")


if __name__ == "__main__":
    unittest.main()
