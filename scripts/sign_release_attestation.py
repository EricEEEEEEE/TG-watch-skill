#!/usr/bin/env python3
"""Create a detached TG Watch release attestation with an external RSA key."""
from __future__ import annotations

import argparse
from contextlib import contextmanager
from dataclasses import dataclass
import json
import os
from pathlib import Path
import secrets
import stat
from typing import Any, Iterator, Mapping, Optional, Sequence

from release_attestation import (
    AttestationError,
    ReleaseEvidenceSnapshot,
    assert_no_symlink_components,
    create_attestation,
    read_json_snapshot,
    snapshot_release_evidence,
)


def _release_input_paths(
    bundle_path: Path,
    base_dir: Path,
    private_key: Path,
    public_key: Path,
) -> tuple[set[Path], bytes, ReleaseEvidenceSnapshot]:
    bundle, bundle_payload, _ = read_json_snapshot(bundle_path, "release bundle")
    evidence_snapshot = snapshot_release_evidence(bundle_payload, base_dir)
    paths = {
        bundle_path.resolve(),
        private_key.resolve(),
        public_key.resolve(),
    }

    def add_relative(value: Any) -> None:
        if not isinstance(value, str) or not value.strip():
            return
        relative = Path(value)
        if relative.is_absolute():
            return
        resolved = (base_dir.resolve() / relative).resolve()
        if resolved.is_file():
            paths.add(resolved)

    def walk(value: Any) -> None:
        if isinstance(value, Mapping):
            for key, item in value.items():
                if key == "path":
                    add_relative(item)
                walk(item)
        elif isinstance(value, list):
            for item in value:
                walk(item)

    walk(bundle)
    for key in (
        "candidate_artifacts",
        "candidate_prompt_artifacts",
        "reference_artifacts",
    ):
        records = bundle.get(key)
        if isinstance(records, Mapping):
            for value in records.values():
                if isinstance(value, str):
                    add_relative(value)
                else:
                    walk(value)
    return paths, bundle_payload, evidence_snapshot


@dataclass(frozen=True)
class OutputTarget:
    path: Path
    name: str
    directory_fd: int
    directory_identity: tuple[int, int]
    protected_inputs: frozenset[Path]
    protected_identities: frozenset[tuple[int, int]]


def _open_directory_fd(path: Path) -> int:
    if not hasattr(os, "O_DIRECTORY") or not hasattr(os, "O_NOFOLLOW"):
        raise AttestationError(
            "platform cannot safely publish without O_DIRECTORY/O_NOFOLLOW"
        )
    directory_flags = os.O_RDONLY | os.O_DIRECTORY
    if hasattr(os, "O_CLOEXEC"):
        directory_flags |= os.O_CLOEXEC
    directory_flags |= os.O_NOFOLLOW
    directory_fd = os.open(path.anchor, directory_flags)
    try:
        for component in path.parts[1:]:
            next_descriptor = os.open(
                component,
                directory_flags,
                dir_fd=directory_fd,
            )
            os.close(directory_fd)
            directory_fd = next_descriptor
    except Exception:
        os.close(directory_fd)
        raise
    return directory_fd


def _file_identities(paths: set[Path] | frozenset[Path]) -> set[tuple[int, int]]:
    identities = set()
    for path in paths:
        try:
            metadata = os.stat(path, follow_symlinks=False)
        except FileNotFoundError:
            continue
        if stat.S_ISREG(metadata.st_mode):
            identities.add((metadata.st_dev, metadata.st_ino))
    return identities


def _destination_metadata(target: OutputTarget) -> Optional[os.stat_result]:
    try:
        return os.stat(
            target.name,
            dir_fd=target.directory_fd,
            follow_symlinks=False,
        )
    except FileNotFoundError:
        return None


@contextmanager
def _safe_output_target(
    output: Path,
    protected_inputs: set[Path],
    additional_protected_identities: frozenset[tuple[int, int]] = frozenset(),
) -> Iterator[OutputTarget]:
    lexical = assert_no_symlink_components(output, "attestation output")
    parent = lexical.parent
    try:
        expected_parent = os.stat(parent, follow_symlinks=False)
    except OSError as exc:
        raise AttestationError(
            "attestation output parent must already exist and contain no symlinks"
        ) from exc
    if not stat.S_ISDIR(expected_parent.st_mode):
        raise AttestationError("attestation output parent must be a directory")
    try:
        directory_fd = _open_directory_fd(parent)
    except OSError as exc:
        raise AttestationError(
            "attestation output parent must already exist and contain no symlinks"
        ) from exc
    try:
        directory_metadata = os.fstat(directory_fd)
        directory_identity = (directory_metadata.st_dev, directory_metadata.st_ino)
        if directory_identity != (expected_parent.st_dev, expected_parent.st_ino):
            raise AttestationError("attestation output parent changed during validation")
        protected = frozenset(protected_inputs)
        protected_identities = _file_identities(protected)
        protected_identities.update(additional_protected_identities)
        target = OutputTarget(
            path=lexical,
            name=lexical.name,
            directory_fd=directory_fd,
            directory_identity=directory_identity,
            protected_inputs=protected,
            protected_identities=frozenset(protected_identities),
        )
        if lexical in protected:
            raise AttestationError("attestation output collides with a release input")
        destination = _destination_metadata(target)
        if destination is not None:
            if (destination.st_dev, destination.st_ino) in target.protected_identities:
                raise AttestationError(
                    "attestation output collides with a release input"
                )
            raise AttestationError("attestation output must not already exist")
        yield target
    finally:
        os.close(directory_fd)


def _atomic_write_secure(target: OutputTarget, payload: bytes) -> None:
    temporary_name = ".%s.%s.tmp" % (target.name, secrets.token_hex(16))
    descriptor: Optional[int] = None
    temporary_exists = False
    try:
        flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL
        if hasattr(os, "O_CLOEXEC"):
            flags |= os.O_CLOEXEC
        flags |= os.O_NOFOLLOW
        descriptor = os.open(
            temporary_name,
            flags,
            0o600,
            dir_fd=target.directory_fd,
        )
        temporary_exists = True
        remaining = memoryview(payload)
        while remaining:
            written = os.write(descriptor, remaining)
            if written <= 0:
                raise OSError("short write while publishing attestation")
            remaining = remaining[written:]
        os.fsync(descriptor)
        os.close(descriptor)
        descriptor = None
        try:
            current_parent = os.stat(target.path.parent, follow_symlinks=False)
        except FileNotFoundError as exc:
            raise AttestationError("attestation output parent changed") from exc
        if (
            current_parent.st_dev,
            current_parent.st_ino,
        ) != target.directory_identity:
            raise AttestationError("attestation output parent changed")
        protected_identities = set(target.protected_identities)
        protected_identities.update(_file_identities(target.protected_inputs))
        destination = _destination_metadata(target)
        if destination is not None and (
            destination.st_dev,
            destination.st_ino,
        ) in protected_identities:
            raise AttestationError("attestation output collides with a release input")
        if destination is not None:
            raise AttestationError("attestation output must not already exist")
        try:
            os.link(
                temporary_name,
                target.name,
                src_dir_fd=target.directory_fd,
                dst_dir_fd=target.directory_fd,
                follow_symlinks=False,
            )
        except FileExistsError as exc:
            raise AttestationError(
                "attestation output appeared during atomic publish"
            ) from exc
        os.unlink(temporary_name, dir_fd=target.directory_fd)
        temporary_exists = False
        os.fsync(target.directory_fd)
    finally:
        if descriptor is not None:
            os.close(descriptor)
        if temporary_exists:
            try:
                os.unlink(temporary_name, dir_fd=target.directory_fd)
            except FileNotFoundError:
                pass


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Sign exact TG Watch release-bundle bytes and evidence digests."
    )
    parser.add_argument("bundle", type=Path)
    parser.add_argument("--base-dir", type=Path, required=True)
    parser.add_argument("--repository-root", type=Path, required=True)
    parser.add_argument("--private-key", type=Path, required=True)
    parser.add_argument("--public-key", type=Path, required=True)
    parser.add_argument("--attestor-id", required=True)
    parser.add_argument("--audience", required=True)
    parser.add_argument("--release-id", required=True)
    parser.add_argument("--nonce", required=True)
    parser.add_argument("--issued-at", required=True)
    parser.add_argument("--openssl", default="openssl")
    parser.add_argument("--out", type=Path, required=True)
    return parser


def main(argv: Optional[Sequence[str]] = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        protected_inputs, bundle_snapshot, evidence_snapshot = _release_input_paths(
            args.bundle,
            args.base_dir,
            args.private_key,
            args.public_key,
        )
        with _safe_output_target(
            args.out,
            protected_inputs,
            evidence_snapshot.artifact_identities,
        ) as output_target:
            output_path = output_target.path
            envelope = create_attestation(
                args.bundle,
                base_dir=args.base_dir,
                repository_root=args.repository_root,
                private_key=args.private_key,
                public_key=args.public_key,
                attestor_id=args.attestor_id,
                audience=args.audience,
                release_id=args.release_id,
                nonce=args.nonce,
                issued_at=args.issued_at,
                openssl=args.openssl,
                bundle_snapshot=bundle_snapshot,
                evidence_snapshot=evidence_snapshot,
            )
            payload = (
                json.dumps(envelope, ensure_ascii=False, indent=2) + "\n"
            ).encode("utf-8")
            _atomic_write_secure(output_target, payload)
    except (AttestationError, OSError) as exc:
        raise SystemExit("attestation signing failed: %s" % exc)
    print(
        json.dumps(
            {
                "ok": True,
                "attestation": str(output_path),
                "bundle_file_sha256": envelope["signed"]["bundle_file_sha256"],
                "signing_key_spki_sha256": envelope["signed"][
                    "signing_key_spki_sha256"
                ],
            },
            sort_keys=True,
        )
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
