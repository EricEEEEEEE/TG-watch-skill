#!/usr/bin/env python3
"""Detached, externally trusted attestations for TG Watch live bundles.

The release bundle remains self-contained evidence, but it is not its own trust
anchor.  This module signs the exact bundle bytes plus a fixed digest inventory
and verifies them with a public key supplied independently by the release
environment.
"""
from __future__ import annotations

import base64
import binascii
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime, timezone
import hashlib
import json
import math
import os
from pathlib import Path
import re
import stat
import subprocess
import tempfile
from typing import Any, Dict, Iterator, Mapping, Optional, Sequence


DOMAIN_SEPARATOR = b"TG-WATCH\x00RELEASE-ATTESTATION\x00V1\x00"
SCHEMA_VERSION = "1.0"
DOMAIN = "tg-watch.release-attestation.v1"
SIGNATURE_ALGORITHM = "rsa-pss-sha256"
HEX_SHA256_RE = re.compile(r"^[0-9a-f]{64}$")
NONCE_RE = re.compile(r"^[A-Za-z0-9_-]{43}$")
SIGNED_KEYS = {
    "schema_version",
    "domain",
    "signature_algorithm",
    "attestor_id",
    "signing_key_spki_sha256",
    "audience",
    "release_id",
    "nonce",
    "issued_at",
    "bundle_file_sha256",
    "evidence",
}
EVIDENCE_KEYS = {
    "entity_audit_sha256",
    "blind_reports_sha256",
    "grounding_critic_reports_sha256",
    "independent_safety_reports_sha256",
    "moderation_reports_sha256",
    "candidate_ocr_reports_sha256",
    "final_ocr_human_report_sha256",
    "preflight_receipt_sha256",
    "runtime_policy_artifact_sha256",
    "capability_snapshot_artifact_sha256",
    "provider_metadata_artifact_sha256",
    "provider_request_records_sha256",
    "artifact_request_bindings_sha256",
    "audit_artifact_inventory_sha256",
}


class AttestationError(ValueError):
    """Raised when trust evidence is malformed or fails verification."""


class DuplicateKeyError(AttestationError):
    """Raised when JSON contains ambiguous duplicate object keys."""


@dataclass(frozen=True)
class VerifiedAttestation:
    attestor_id: str
    audience: str
    release_id: str
    nonce: str
    issued_at: str
    signing_key_spki_sha256: str
    statement_sha256: str
    bundle_file_sha256: str


@dataclass(frozen=True)
class RegularFileSnapshot:
    """Exact bytes and descriptor metadata captured by one safe open."""

    payload: bytes
    device: int
    inode: int
    size: int
    mtime_ns: int
    ctime_ns: int
    mode: int
    uid: int


@dataclass(frozen=True)
class ReleaseEvidenceSnapshot:
    """Evidence derived from one bundle and one read of every artifact."""

    bundle_file_sha256: str
    evidence: Mapping[str, str]
    artifact_identities: frozenset[tuple[int, int]]


class ArtifactSnapshotStore:
    """Read each resolved release artifact once and reuse the exact bytes."""

    def __init__(self) -> None:
        self._snapshots: Dict[Path, RegularFileSnapshot] = {}

    def read(self, path: Path, label: str) -> bytes:
        resolved = path.resolve()
        if resolved not in self._snapshots:
            self._snapshots[resolved] = _read_regular_file_snapshot(resolved, label)
        return self._snapshots[resolved].payload

    @property
    def identities(self) -> frozenset[tuple[int, int]]:
        return frozenset(
            (snapshot.device, snapshot.inode)
            for snapshot in self._snapshots.values()
        )


def _strict_object(pairs: Sequence[tuple[str, Any]]) -> Dict[str, Any]:
    result: Dict[str, Any] = {}
    for key, value in pairs:
        if key in result:
            raise DuplicateKeyError("duplicate JSON key: %s" % key)
        result[key] = value
    return result


def load_json_bytes_strict(payload: bytes, label: str) -> Mapping[str, Any]:
    def strict_float(raw: str) -> float:
        parsed = float(raw)
        if not math.isfinite(parsed):
            raise AttestationError("non-finite JSON number: %s" % raw)
        return parsed

    try:
        text = payload.decode("utf-8")
        value = json.loads(
            text,
            object_pairs_hook=_strict_object,
            parse_float=strict_float,
            parse_constant=lambda value: (_ for _ in ()).throw(
                AttestationError("non-finite JSON number: %s" % value)
            ),
        )
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise AttestationError("invalid JSON %s: %s" % (label, exc)) from exc
    if not isinstance(value, Mapping):
        raise AttestationError("JSON root must be an object: %s" % label)
    return value


def _read_regular_file_snapshot(path: Path, label: str) -> RegularFileSnapshot:
    absolute = _absolute_lexical_path(path)
    if not hasattr(os, "O_DIRECTORY") or not hasattr(os, "O_NOFOLLOW"):
        raise AttestationError(
            "platform cannot safely snapshot %s without O_DIRECTORY/O_NOFOLLOW"
            % label
        )
    directory_flags = os.O_RDONLY | os.O_DIRECTORY
    if hasattr(os, "O_CLOEXEC"):
        directory_flags |= os.O_CLOEXEC
    directory_flags |= os.O_NOFOLLOW
    descriptor: Optional[int] = None
    directory_descriptor: Optional[int] = None
    try:
        directory_descriptor = os.open(absolute.anchor, directory_flags)
        for component in absolute.parts[1:-1]:
            next_descriptor = os.open(
                component,
                directory_flags,
                dir_fd=directory_descriptor,
            )
            os.close(directory_descriptor)
            directory_descriptor = next_descriptor
        flags = os.O_RDONLY
        if hasattr(os, "O_CLOEXEC"):
            flags |= os.O_CLOEXEC
        flags |= os.O_NOFOLLOW
        descriptor = os.open(
            absolute.name,
            flags,
            dir_fd=directory_descriptor,
        )
    except OSError as exc:
        raise AttestationError("cannot open %s %s: %s" % (label, absolute, exc)) from exc
    finally:
        if directory_descriptor is not None:
            os.close(directory_descriptor)
    try:
        if descriptor is None:  # pragma: no cover - guarded by os.open above
            raise AttestationError("cannot open %s" % label)
        before = os.fstat(descriptor)
        if not stat.S_ISREG(before.st_mode):
            raise AttestationError("%s must be a regular file" % label)
        chunks = []
        while True:
            chunk = os.read(descriptor, 1024 * 1024)
            if not chunk:
                break
            chunks.append(chunk)
        after = os.fstat(descriptor)
        if (
            before.st_dev,
            before.st_ino,
            before.st_size,
            before.st_mtime_ns,
            before.st_ctime_ns,
            before.st_mode,
            before.st_uid,
        ) != (
            after.st_dev,
            after.st_ino,
            after.st_size,
            after.st_mtime_ns,
            after.st_ctime_ns,
            after.st_mode,
            after.st_uid,
        ):
            raise AttestationError("%s changed while it was being read" % label)
        payload = b"".join(chunks)
        if len(payload) != after.st_size:
            raise AttestationError("%s size changed while it was being read" % label)
        return RegularFileSnapshot(
            payload=payload,
            device=after.st_dev,
            inode=after.st_ino,
            size=after.st_size,
            mtime_ns=after.st_mtime_ns,
            ctime_ns=after.st_ctime_ns,
            mode=after.st_mode,
            uid=after.st_uid,
        )
    finally:
        if descriptor is not None:
            os.close(descriptor)


def _read_regular_file_once(path: Path, label: str) -> bytes:
    return _read_regular_file_snapshot(path, label).payload


def read_json_snapshot(path: Path, label: str) -> tuple[Mapping[str, Any], bytes, str]:
    payload = _read_regular_file_once(path.resolve(), label)
    return load_json_bytes_strict(payload, label), payload, digest_bytes(payload)


def load_json_strict(path: Path) -> Mapping[str, Any]:
    value, _, _ = read_json_snapshot(path, str(path))
    return value


def canonical_json_bytes(value: Any) -> bytes:
    try:
        return json.dumps(
            value,
            ensure_ascii=False,
            sort_keys=True,
            separators=(",", ":"),
            allow_nan=False,
        ).encode("utf-8")
    except (TypeError, ValueError) as exc:
        raise AttestationError("value is not canonical JSON: %s" % exc) from exc


def digest_bytes(value: bytes) -> str:
    return hashlib.sha256(value).hexdigest()


def canonical_digest(value: Any) -> str:
    return digest_bytes(canonical_json_bytes(value))


def _require_mapping(value: Any, label: str) -> Mapping[str, Any]:
    if not isinstance(value, Mapping):
        raise AttestationError("%s must be an object" % label)
    return value


def _require_nonempty_string(value: Any, label: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise AttestationError("%s must be a non-empty string" % label)
    return value


def _require_digest(value: Any, label: str) -> str:
    if not isinstance(value, str) or HEX_SHA256_RE.fullmatch(value) is None:
        raise AttestationError("%s must be a lowercase SHA-256 hex digest" % label)
    return value


def _is_within(path: Path, directory: Path) -> bool:
    try:
        path.relative_to(directory)
        return True
    except ValueError:
        return False


def _absolute_lexical_path(path: Path) -> Path:
    return Path(os.path.abspath(os.fspath(path)))


def assert_no_symlink_components(path: Path, label: str) -> Path:
    """Return an absolute path only when no lexical component is a symlink."""

    lexical = _absolute_lexical_path(path)
    current = Path(lexical.anchor)
    for component in lexical.parts[1:]:
        current /= component
        try:
            metadata = os.lstat(current)
        except FileNotFoundError:
            continue
        except OSError as exc:
            raise AttestationError("cannot inspect %s path %s: %s" % (label, current, exc)) from exc
        if stat.S_ISLNK(metadata.st_mode):
            raise AttestationError("%s path must not contain symlinks: %s" % (label, current))
    return lexical


def _validated_repository_root(
    bundle_path: Path,
    base_dir: Path,
    repository_root: Path,
) -> Path:
    root = repository_root.resolve()
    bundle = bundle_path.resolve()
    base = base_dir.resolve()
    if not _is_within(bundle, root) or not _is_within(base, root):
        raise AttestationError("repository root must contain bundle and base directory")
    discovered: Optional[Path] = None
    for parent in (bundle.parent,) + tuple(bundle.parents):
        if (parent / ".git").exists():
            discovered = parent.resolve()
            break
    if discovered is not None and discovered != root:
        raise AttestationError("repository root differs from the bundle's Git root")
    return root


def _artifact_path(base_dir: Path, raw_path: Any, label: str) -> Path:
    path_text = _require_nonempty_string(raw_path, "%s.path" % label)
    relative = Path(path_text)
    if relative.is_absolute():
        raise AttestationError("%s path must be relative" % label)
    root = base_dir.resolve()
    resolved = (root / relative).resolve()
    if not _is_within(resolved, root):
        raise AttestationError("%s path escapes bundle directory" % label)
    if not resolved.is_file():
        raise AttestationError("%s artifact does not exist: %s" % (label, resolved))
    return resolved


def _verified_artifact(
    base_dir: Path,
    raw: Any,
    label: str,
    snapshots: ArtifactSnapshotStore,
) -> Dict[str, str]:
    record = _require_mapping(raw, label)
    declared = _require_digest(record.get("sha256"), "%s.sha256" % label)
    path = _artifact_path(base_dir, record.get("path"), label)
    actual = digest_bytes(snapshots.read(path, label))
    if actual != declared:
        raise AttestationError("%s declared hash differs from artifact bytes" % label)
    return {"path": str(record["path"]), "sha256": actual}


def _verified_json_artifact(
    base_dir: Path,
    raw: Any,
    label: str,
    snapshots: ArtifactSnapshotStore,
) -> tuple[Dict[str, str], Mapping[str, Any]]:
    raw_record = _require_mapping(raw, label)
    declared = _require_digest(raw_record.get("sha256"), "%s.sha256" % label)
    path = _artifact_path(base_dir, raw_record.get("path"), label)
    payload = snapshots.read(path, label)
    actual = digest_bytes(payload)
    if actual != declared:
        raise AttestationError("%s declared hash differs from artifact bytes" % label)
    document = load_json_bytes_strict(payload, label)
    return {"path": str(raw_record["path"]), "sha256": actual}, document


def _verified_path_with_expected_hash(
    base_dir: Path,
    raw_path: Any,
    expected_sha256: str,
    label: str,
    snapshots: ArtifactSnapshotStore,
) -> Dict[str, str]:
    path = _artifact_path(base_dir, raw_path, label)
    actual = digest_bytes(snapshots.read(path, label))
    if actual != expected_sha256:
        raise AttestationError("%s bytes differ from expected hash" % label)
    return {"path": str(raw_path), "sha256": actual}


def _audit_inventory(
    bundle: Mapping[str, Any],
    base_dir: Path,
    snapshots: ArtifactSnapshotStore,
) -> list[Dict[str, str]]:
    raw = _require_mapping(bundle.get("audit_artifacts"), "audit_artifacts")
    if not raw:
        raise AttestationError("audit_artifacts must not be empty")
    inventory = []
    for name in sorted(raw):
        record, _ = _verified_json_artifact(
            base_dir,
            raw[name],
            "audit_artifacts.%s" % name,
            snapshots,
        )
        inventory.append(dict({"name": name}, **record))
    return inventory


def derive_provider_request_records(
    bundle: Mapping[str, Any],
    provider_metadata: Mapping[str, Any],
) -> list[Dict[str, Any]]:
    manifest = _require_mapping(
        bundle.get("generation_manifest"), "generation_manifest"
    )
    model = _require_mapping(manifest.get("model"), "generation_manifest.model")
    request_ids = manifest.get("request_ids")
    candidate_hashes = manifest.get("candidate_hashes")
    if (
        not isinstance(request_ids, list)
        or not isinstance(candidate_hashes, list)
        or len(request_ids) != len(candidate_hashes)
        or not request_ids
    ):
        raise AttestationError(
            "request_ids and candidate_hashes must be equal non-empty arrays"
        )
    if not all(isinstance(item, str) and item for item in request_ids):
        raise AttestationError("request_ids must contain non-empty strings")
    if len(set(request_ids)) != len(request_ids):
        raise AttestationError("request_ids must be unique")
    for index, digest in enumerate(candidate_hashes):
        _require_digest(digest, "candidate_hashes[%d]" % index)
    if len(set(candidate_hashes)) != len(candidate_hashes):
        raise AttestationError("candidate_hashes must be unique")
    if provider_metadata.get("request_ids") != request_ids:
        raise AttestationError("provider metadata request_ids differ from manifest")
    if provider_metadata.get("candidate_hashes") != candidate_hashes:
        raise AttestationError("provider metadata candidate_hashes differ from manifest")
    if provider_metadata.get("model") != model:
        raise AttestationError("provider metadata model differs from manifest")

    prompt_by_candidate = _require_mapping(
        manifest.get("candidate_prompt_sha256"),
        "generation_manifest.candidate_prompt_sha256",
    )
    preflight_by_request = _require_mapping(
        manifest.get("request_preflight_receipt_sha256"),
        "generation_manifest.request_preflight_receipt_sha256",
    )
    seeds = _require_mapping(
        manifest.get("candidate_seeds"), "generation_manifest.candidate_seeds"
    )
    rounds = _require_mapping(
        manifest.get("candidate_rounds"), "generation_manifest.candidate_rounds"
    )
    expected_candidates = set(candidate_hashes)
    if set(prompt_by_candidate) != expected_candidates:
        raise AttestationError("candidate prompt hashes must exactly cover candidates")
    if set(seeds) != expected_candidates or set(rounds) != expected_candidates:
        raise AttestationError("candidate seed/round maps must exactly cover candidates")
    if set(preflight_by_request) != set(request_ids):
        raise AttestationError("request preflight map must exactly cover requests")

    provider = _require_nonempty_string(model.get("provider"), "model.provider")
    model_id = _require_nonempty_string(model.get("id"), "model.id")
    model_version = _require_nonempty_string(model.get("version"), "model.version")
    records: list[Dict[str, Any]] = []
    for request_id, candidate_sha256 in zip(request_ids, candidate_hashes):
        records.append(
            {
                "request_id": request_id,
                "candidate_sha256": candidate_sha256,
                "candidate_prompt_sha256": _require_digest(
                    prompt_by_candidate.get(candidate_sha256),
                    "candidate prompt sha256",
                ),
                "request_preflight_receipt_sha256": _require_digest(
                    preflight_by_request.get(request_id),
                    "request preflight receipt sha256",
                ),
                "candidate_seed": seeds[candidate_sha256],
                "candidate_round": rounds[candidate_sha256],
                "provider": provider,
                "model_id": model_id,
                "model_version": model_version,
                "provider_record_assurance": "attestor-asserted",
            }
        )
    return records


def derive_artifact_request_bindings(
    bundle: Mapping[str, Any],
    base_dir: Path,
    snapshots: ArtifactSnapshotStore,
) -> Mapping[str, Any]:
    manifest = _require_mapping(
        bundle.get("generation_manifest"), "generation_manifest"
    )
    request_ids = manifest.get("request_ids")
    candidate_hashes = manifest.get("candidate_hashes")
    if not isinstance(request_ids, list) or not isinstance(candidate_hashes, list):
        raise AttestationError("manifest request/candidate bindings are missing")
    if len(request_ids) != len(candidate_hashes):
        raise AttestationError("manifest request/candidate lengths differ")

    candidates_raw = _require_mapping(
        bundle.get("candidate_artifacts"), "candidate_artifacts"
    )
    if set(candidates_raw) != set(candidate_hashes):
        raise AttestationError("candidate_artifacts must exactly cover candidates")
    candidates = []
    for request_id, candidate_sha256 in zip(request_ids, candidate_hashes):
        _require_digest(candidate_sha256, "candidate sha256")
        artifact = _verified_path_with_expected_hash(
            base_dir,
            candidates_raw[candidate_sha256],
            candidate_sha256,
            "candidate %s" % candidate_sha256[:12],
            snapshots,
        )
        candidates.append(
            {
                "request_id": request_id,
                "candidate_sha256": candidate_sha256,
                "path": artifact["path"],
            }
        )

    prompts_raw = _require_mapping(
        bundle.get("candidate_prompt_artifacts"), "candidate_prompt_artifacts"
    )
    if set(prompts_raw) != set(candidate_hashes):
        raise AttestationError("candidate_prompt_artifacts must exactly cover candidates")
    prompt_artifacts = []
    for candidate_sha256 in candidate_hashes:
        path = _artifact_path(
            base_dir,
            prompts_raw[candidate_sha256],
            "candidate prompt %s" % candidate_sha256[:12],
        )
        prompt_payload = snapshots.read(
            path,
            "candidate prompt %s" % candidate_sha256[:12],
        )
        load_json_bytes_strict(
            prompt_payload,
            "candidate prompt %s" % candidate_sha256[:12],
        )
        prompt_artifacts.append(
            {
                "candidate_sha256": candidate_sha256,
                "path": str(prompts_raw[candidate_sha256]),
                "sha256": digest_bytes(prompt_payload),
            }
        )

    source, _ = _verified_json_artifact(
        base_dir,
        bundle.get("source_payload_artifact"),
        "source_payload_artifact",
        snapshots,
    )
    final = _verified_artifact(
        base_dir,
        bundle.get("final_artifact"),
        "final_artifact",
        snapshots,
    )
    selected = _require_digest(
        manifest.get("selected_candidate_hash"), "selected_candidate_hash"
    )
    if selected not in set(candidate_hashes):
        raise AttestationError("selected candidate is absent from candidates")
    if final["sha256"] != manifest.get("final_artifact_sha256"):
        raise AttestationError("final artifact hash differs from manifest")

    mobile_raw = _require_mapping(
        bundle.get("mobile_preview_artifacts"), "mobile_preview_artifacts"
    )
    mobile = [
        dict(
            {"width": width},
            **_verified_artifact(
                base_dir,
                mobile_raw[width],
                "mobile_preview_artifacts.%s" % width,
                snapshots,
            ),
        )
        for width in sorted(mobile_raw)
    ]
    return {
        "source_payload": source,
        "candidates": candidates,
        "candidate_prompts": prompt_artifacts,
        "selected_candidate_sha256": selected,
        "final_artifact": final,
        "mobile_previews": mobile,
    }


def derive_evidence(
    bundle: Mapping[str, Any],
    base_dir: Path,
    *,
    snapshots: Optional[ArtifactSnapshotStore] = None,
) -> Dict[str, str]:
    snapshot_store = snapshots or ArtifactSnapshotStore()
    generation_spec = _require_mapping(bundle.get("generation_spec"), "generation_spec")
    manifest = _require_mapping(
        bundle.get("generation_manifest"), "generation_manifest"
    )
    final = _require_mapping(bundle.get("final_artifact"), "final_artifact")
    overlay = _require_mapping(
        final.get("deterministic_overlay"), "final_artifact.deterministic_overlay"
    )
    audit_raw = _require_mapping(bundle.get("audit_artifacts"), "audit_artifacts")
    provider_entry = audit_raw.get("provider_metadata")
    provider_artifact, provider_metadata = _verified_json_artifact(
        base_dir,
        provider_entry,
        "audit_artifacts.provider_metadata",
        snapshot_store,
    )
    runtime, _ = _verified_json_artifact(
        base_dir,
        bundle.get("preflight_runtime_policy_artifact"),
        "preflight_runtime_policy_artifact",
        snapshot_store,
    )
    capability, _ = _verified_json_artifact(
        base_dir,
        bundle.get("preflight_capability_snapshot_artifact"),
        "preflight_capability_snapshot_artifact",
        snapshot_store,
    )
    provider_records = derive_provider_request_records(bundle, provider_metadata)
    bindings = derive_artifact_request_bindings(bundle, base_dir, snapshot_store)
    inventory = _audit_inventory(bundle, base_dir, snapshot_store)
    evidence = {
        "entity_audit_sha256": canonical_digest(
            _require_mapping(
                generation_spec.get("model_entity_audit"),
                "generation_spec.model_entity_audit",
            )
        ),
        "blind_reports_sha256": canonical_digest(
            _require_mapping(manifest.get("blind_vlm_reports"), "blind_vlm_reports")
        ),
        "grounding_critic_reports_sha256": canonical_digest(
            _require_mapping(manifest.get("critic_reports"), "critic_reports")
        ),
        "independent_safety_reports_sha256": canonical_digest(
            _require_mapping(manifest.get("safety_reports"), "safety_reports")
        ),
        "moderation_reports_sha256": canonical_digest(
            _require_mapping(manifest.get("moderation_reports"), "moderation_reports")
        ),
        "candidate_ocr_reports_sha256": canonical_digest(
            _require_mapping(manifest.get("ocr_reports"), "ocr_reports")
        ),
        "final_ocr_human_report_sha256": canonical_digest(
            _require_mapping(overlay.get("ocr_report"), "final overlay OCR report")
        ),
        "preflight_receipt_sha256": canonical_digest(
            _require_mapping(bundle.get("preflight_receipt"), "preflight_receipt")
        ),
        "runtime_policy_artifact_sha256": runtime["sha256"],
        "capability_snapshot_artifact_sha256": capability["sha256"],
        "provider_metadata_artifact_sha256": provider_artifact["sha256"],
        "provider_request_records_sha256": canonical_digest(provider_records),
        "artifact_request_bindings_sha256": canonical_digest(bindings),
        "audit_artifact_inventory_sha256": canonical_digest(inventory),
    }
    if set(evidence) != EVIDENCE_KEYS:
        raise AssertionError("internal evidence schema drift")
    return evidence


def snapshot_release_evidence(
    bundle_payload: bytes,
    base_dir: Path,
) -> ReleaseEvidenceSnapshot:
    """Bind evidence and artifact identities to exact release-bundle bytes."""

    bundle = load_json_bytes_strict(bundle_payload, "release bundle")
    snapshots = ArtifactSnapshotStore()
    evidence = derive_evidence(bundle, base_dir, snapshots=snapshots)
    return ReleaseEvidenceSnapshot(
        bundle_file_sha256=digest_bytes(bundle_payload),
        evidence=dict(evidence),
        artifact_identities=snapshots.identities,
    )


def validate_nonce(nonce: str) -> None:
    if not isinstance(nonce, str) or NONCE_RE.fullmatch(nonce) is None:
        raise AttestationError("nonce must be unpadded base64url for exactly 32 bytes")
    try:
        decoded = base64.b64decode(
            nonce + "=",
            altchars=b"-_",
            validate=True,
        )
    except (ValueError, binascii.Error) as exc:
        raise AttestationError("nonce is not valid base64url") from exc
    if len(decoded) != 32 or base64.urlsafe_b64encode(decoded).rstrip(b"=").decode() != nonce:
        raise AttestationError("nonce must canonically encode exactly 32 bytes")


def validate_issued_at(value: str) -> datetime:
    if not isinstance(value, str):
        raise AttestationError("issued_at must be an RFC3339 UTC string")
    try:
        parsed = datetime.strptime(value, "%Y-%m-%dT%H:%M:%SZ").replace(
            tzinfo=timezone.utc
        )
    except ValueError as exc:
        raise AttestationError("issued_at must use YYYY-MM-DDTHH:MM:SSZ") from exc
    return parsed


def _run_openssl(
    argv: Sequence[str],
    *,
    input_bytes: Optional[bytes] = None,
) -> bytes:
    try:
        completed = subprocess.run(
            list(argv),
            input=input_bytes,
            capture_output=True,
            check=False,
            timeout=30,
        )
    except (OSError, subprocess.SubprocessError) as exc:
        raise AttestationError("OpenSSL execution failed: %s" % exc) from exc
    if completed.returncode != 0:
        detail = completed.stderr.decode("utf-8", "replace").strip()
        raise AttestationError("OpenSSL rejected the operation: %s" % detail)
    return completed.stdout


def public_key_fingerprint(public_key: Path, openssl: str = "openssl") -> str:
    der = _run_openssl(
        [openssl, "pkey", "-pubin", "-in", str(public_key), "-outform", "DER"]
    )
    text = _run_openssl(
        [openssl, "pkey", "-pubin", "-in", str(public_key), "-text_pub", "-noout"]
    ).decode("utf-8", "replace")
    bit_match = re.search(r"Public-Key:\s*\((\d+) bit\)", text)
    if bit_match is None or "Modulus:" not in text:
        raise AttestationError("trusted public key must be RSA")
    if int(bit_match.group(1)) < 3072:
        raise AttestationError("trusted RSA public key must be at least 3072 bits")
    return digest_bytes(der)


def _external_key_snapshot(
    key_path: Path,
    repository_root: Path,
    *,
    label: str,
    require_private_permissions: bool,
) -> RegularFileSnapshot:
    """Open and validate an external key without a validation/use race."""

    lexical = assert_no_symlink_components(key_path, label)
    root_lexical = _absolute_lexical_path(repository_root)
    if _is_within(lexical, root_lexical):
        if require_private_permissions:
            raise AttestationError("private key must not be stored in the repository")
        raise AttestationError("trusted public key path must be external to the repository")

    # The openat/O_NOFOLLOW walk and all policy checks below apply to the same
    # descriptor metadata and bytes.  No path is returned for a later reopen.
    snapshot = _read_regular_file_snapshot(lexical, label)
    if require_private_permissions:
        if snapshot.mode & 0o077:
            raise AttestationError(
                "private key permissions must not grant group/other access"
            )
        if hasattr(os, "getuid") and snapshot.uid != os.getuid():
            raise AttestationError("private key must be owned by the current user")
    return snapshot


def assert_external_public_key(
    public_key: Path,
    repository_root: Path,
) -> RegularFileSnapshot:
    return _external_key_snapshot(
        public_key,
        repository_root,
        label="trusted public key",
        require_private_permissions=False,
    )


def assert_private_key_secure(
    private_key: Path,
    repository_root: Path,
) -> RegularFileSnapshot:
    return _external_key_snapshot(
        private_key,
        repository_root,
        label="private key",
        require_private_permissions=True,
    )


@contextmanager
def secure_file_snapshot(
    snapshot: RegularFileSnapshot,
    label: str,
) -> Iterator[Path]:
    """Expose already validated key bytes to OpenSSL through a 0600 temp file."""

    with tempfile.NamedTemporaryFile(prefix="tg-watch-key-", suffix=".pem") as handle:
        os.chmod(handle.name, 0o600)
        handle.write(snapshot.payload)
        handle.flush()
        os.fsync(handle.fileno())
        yield Path(handle.name)


def statement_bytes(signed: Mapping[str, Any]) -> bytes:
    return DOMAIN_SEPARATOR + canonical_json_bytes(signed)


def sign_statement(
    signed: Mapping[str, Any],
    private_key: Path,
    *,
    openssl: str = "openssl",
) -> bytes:
    return _run_openssl(
        [
            openssl,
            "dgst",
            "-sha256",
            "-sign",
            str(private_key),
            "-sigopt",
            "rsa_padding_mode:pss",
            "-sigopt",
            "rsa_pss_saltlen:-1",
        ],
        input_bytes=statement_bytes(signed),
    )


def _verify_signature(
    signed: Mapping[str, Any],
    signature: bytes,
    public_key: Path,
    *,
    openssl: str,
) -> None:
    with tempfile.NamedTemporaryFile(prefix="tg-watch-signature-", suffix=".bin") as handle:
        os.chmod(handle.name, 0o600)
        handle.write(signature)
        handle.flush()
        _run_openssl(
            [
                openssl,
                "dgst",
                "-sha256",
                "-verify",
                str(public_key),
                "-signature",
                handle.name,
                "-sigopt",
                "rsa_padding_mode:pss",
                "-sigopt",
                "rsa_pss_saltlen:-1",
            ],
            input_bytes=statement_bytes(signed),
        )


def build_signed_statement(
    bundle_path: Path,
    *,
    base_dir: Path,
    public_key: Path,
    attestor_id: str,
    audience: str,
    release_id: str,
    nonce: str,
    issued_at: str,
    openssl: str = "openssl",
    bundle_snapshot: Optional[bytes] = None,
    evidence_snapshot: Optional[ReleaseEvidenceSnapshot] = None,
) -> Dict[str, Any]:
    payload = (
        bundle_snapshot
        if bundle_snapshot is not None
        else _read_regular_file_once(bundle_path.resolve(), "release bundle")
    )
    bundle = load_json_bytes_strict(payload, "release bundle")
    if evidence_snapshot is None:
        evidence = derive_evidence(bundle, base_dir)
    else:
        if evidence_snapshot.bundle_file_sha256 != digest_bytes(payload):
            raise AttestationError("evidence snapshot belongs to different bundle bytes")
        evidence = dict(evidence_snapshot.evidence)
        if set(evidence) != EVIDENCE_KEYS:
            raise AttestationError("evidence snapshot has an invalid key set")
        for key, value in evidence.items():
            _require_digest(value, "evidence snapshot.%s" % key)
    validate_nonce(nonce)
    validate_issued_at(issued_at)
    signed = {
        "schema_version": SCHEMA_VERSION,
        "domain": DOMAIN,
        "signature_algorithm": SIGNATURE_ALGORITHM,
        "attestor_id": _require_nonempty_string(attestor_id, "attestor_id"),
        "signing_key_spki_sha256": public_key_fingerprint(public_key, openssl),
        "audience": _require_nonempty_string(audience, "audience"),
        "release_id": _require_nonempty_string(release_id, "release_id"),
        "nonce": nonce,
        "issued_at": issued_at,
        "bundle_file_sha256": digest_bytes(payload),
        "evidence": evidence,
    }
    if set(signed) != SIGNED_KEYS:
        raise AssertionError("internal signed statement schema drift")
    return signed


def create_attestation(
    bundle_path: Path,
    *,
    base_dir: Path,
    repository_root: Path,
    private_key: Path,
    public_key: Path,
    attestor_id: str,
    audience: str,
    release_id: str,
    nonce: str,
    issued_at: str,
    openssl: str = "openssl",
    bundle_snapshot: Optional[bytes] = None,
    evidence_snapshot: Optional[ReleaseEvidenceSnapshot] = None,
) -> Dict[str, Any]:
    trusted_root = _validated_repository_root(bundle_path, base_dir, repository_root)
    private_key_snapshot = assert_private_key_secure(private_key, trusted_root)
    public_key_snapshot = assert_external_public_key(public_key, trusted_root)
    bundle_payload = (
        bundle_snapshot
        if bundle_snapshot is not None
        else _read_regular_file_once(
            bundle_path.resolve(),
            "release bundle",
        )
    )
    with secure_file_snapshot(
        private_key_snapshot,
        "private key",
    ) as private_snapshot, secure_file_snapshot(
        public_key_snapshot,
        "trusted public key",
    ) as public_snapshot:
        signed = build_signed_statement(
            bundle_path,
            base_dir=base_dir,
            public_key=public_snapshot,
            attestor_id=attestor_id,
            audience=audience,
            release_id=release_id,
            nonce=nonce,
            issued_at=issued_at,
            openssl=openssl,
            bundle_snapshot=bundle_payload,
            evidence_snapshot=evidence_snapshot,
        )
        signature = sign_statement(signed, private_snapshot, openssl=openssl)
        _verify_signature(signed, signature, public_snapshot, openssl=openssl)
    return {
        "signed": signed,
        "signature_b64": base64.b64encode(signature).decode("ascii"),
    }


def _validate_signed_schema(signed: Mapping[str, Any]) -> None:
    if set(signed) != SIGNED_KEYS:
        raise AttestationError("signed statement must contain the exact v1 key set")
    if signed.get("schema_version") != SCHEMA_VERSION:
        raise AttestationError("unsupported attestation schema_version")
    if signed.get("domain") != DOMAIN:
        raise AttestationError("attestation domain mismatch")
    if signed.get("signature_algorithm") != SIGNATURE_ALGORITHM:
        raise AttestationError("unsupported signature algorithm")
    for key in (
        "attestor_id",
        "signing_key_spki_sha256",
        "audience",
        "release_id",
        "nonce",
        "issued_at",
        "bundle_file_sha256",
    ):
        _require_nonempty_string(signed.get(key), key)
    _require_digest(signed.get("signing_key_spki_sha256"), "signing key fingerprint")
    _require_digest(signed.get("bundle_file_sha256"), "bundle file sha256")
    validate_nonce(str(signed["nonce"]))
    validate_issued_at(str(signed["issued_at"]))
    evidence = _require_mapping(signed.get("evidence"), "evidence")
    if set(evidence) != EVIDENCE_KEYS:
        raise AttestationError("evidence must contain the exact v1 evidence key set")
    for key, value in evidence.items():
        _require_digest(value, "evidence.%s" % key)


def verify_attestation(
    bundle_path: Path,
    attestation_path: Path,
    *,
    base_dir: Path,
    repository_root: Path,
    trusted_public_key: Path,
    expected_attestor_id: str,
    expected_audience: str,
    expected_release_id: str,
    expected_nonce: str,
    openssl: str = "openssl",
    bundle_snapshot: Optional[bytes] = None,
    expected_signing_key_spki_sha256: Optional[str] = None,
) -> VerifiedAttestation:
    trusted_root = _validated_repository_root(bundle_path, base_dir, repository_root)
    trusted_key = assert_external_public_key(trusted_public_key, trusted_root)
    envelope = load_json_strict(attestation_path)
    if set(envelope) != {"signed", "signature_b64"}:
        raise AttestationError("attestation envelope must contain signed and signature_b64")
    signed = _require_mapping(envelope.get("signed"), "signed")
    _validate_signed_schema(signed)
    validate_nonce(expected_nonce)
    expected = {
        "attestor_id": expected_attestor_id,
        "audience": expected_audience,
        "release_id": expected_release_id,
        "nonce": expected_nonce,
    }
    for key, value in expected.items():
        if signed.get(key) != value:
            raise AttestationError("attestation %s differs from external expectation" % key)

    if expected_signing_key_spki_sha256 is not None:
        _require_digest(
            expected_signing_key_spki_sha256,
            "expected signing key fingerprint",
        )
    encoded_signature = envelope.get("signature_b64")
    if not isinstance(encoded_signature, str) or not encoded_signature:
        raise AttestationError("signature_b64 must be a non-empty string")
    try:
        signature = base64.b64decode(encoded_signature, validate=True)
    except (ValueError, binascii.Error) as exc:
        raise AttestationError("signature_b64 is not strict base64") from exc
    with secure_file_snapshot(
        trusted_key,
        "trusted public key",
    ) as trusted_snapshot:
        fingerprint = public_key_fingerprint(trusted_snapshot, openssl)
        if signed.get("signing_key_spki_sha256") != fingerprint:
            raise AttestationError("attestation was not issued by the trusted public key")
        if (
            expected_signing_key_spki_sha256 is not None
            and fingerprint != expected_signing_key_spki_sha256
        ):
            raise AttestationError(
                "trusted public key differs from the externally pinned fingerprint"
            )
        _verify_signature(signed, signature, trusted_snapshot, openssl=openssl)

    bundle_payload = (
        bundle_snapshot
        if bundle_snapshot is not None
        else _read_regular_file_once(bundle_path.resolve(), "release bundle")
    )
    actual_bundle_sha256 = digest_bytes(bundle_payload)
    if signed.get("bundle_file_sha256") != actual_bundle_sha256:
        raise AttestationError("attestation is bound to different bundle bytes")
    bundle = load_json_bytes_strict(bundle_payload, "release bundle")
    actual_evidence = derive_evidence(bundle, base_dir)
    if signed.get("evidence") != actual_evidence:
        raise AttestationError("attestation evidence differs from bundle evidence")
    statement_sha256 = digest_bytes(statement_bytes(signed))
    return VerifiedAttestation(
        attestor_id=str(signed["attestor_id"]),
        audience=str(signed["audience"]),
        release_id=str(signed["release_id"]),
        nonce=str(signed["nonce"]),
        issued_at=str(signed["issued_at"]),
        signing_key_spki_sha256=fingerprint,
        statement_sha256=statement_sha256,
        bundle_file_sha256=actual_bundle_sha256,
    )
