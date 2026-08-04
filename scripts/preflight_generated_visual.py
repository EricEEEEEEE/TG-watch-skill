#!/usr/bin/env python3
"""Fail-closed, pre-provider authorization for AI-generated visuals.

Run this before any external entity audit or generation request. The receipt
binds the source payload, compiled provider prompt, references, VisualSpec,
runtime policy, exact provider/model capability snapshot, and the generation
plan excluding the later independent text entity-audit result.
"""
from __future__ import annotations

import argparse
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import sys
from typing import Any, Dict, Mapping, Sequence

try:
    from generation_spec import (
        ContentPartition,
        GenerationPreflightReceipt,
        GenerationSpec,
        ModelEntityAudit,
        ModelEntityBinding,
        ModelEntityDetection,
        SceneBeat,
        StyleBible,
        TruthContract,
        compile_model_facing_fields,
        model_entity_occurrence_fields,
    )
    from validate_generated_visual import (
        _reference_image_errors,
        validate_capability_snapshot_values,
        validate_runtime_policy_values,
        validate_source_payload_values,
    )
    from visual_spec import VisualSpec
except ImportError:  # pragma: no cover - package import
    from .generation_spec import (  # type: ignore
        ContentPartition,
        GenerationPreflightReceipt,
        GenerationSpec,
        ModelEntityAudit,
        ModelEntityBinding,
        ModelEntityDetection,
        SceneBeat,
        StyleBible,
        TruthContract,
        compile_model_facing_fields,
        model_entity_occurrence_fields,
    )
    from .validate_generated_visual import (  # type: ignore
        _reference_image_errors,
        validate_capability_snapshot_values,
        validate_runtime_policy_values,
        validate_source_payload_values,
    )
    from .visual_spec import VisualSpec  # type: ignore


def _canonical(value: Any) -> str:
    return json.dumps(
        value,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
    )


def _sha256_bytes(value: bytes) -> str:
    return hashlib.sha256(value).hexdigest()


def _load_json(path: Path, label: str) -> Any:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise ValueError("%s is not valid UTF-8 JSON: %s" % (label, exc)) from exc


def _attach_local_declaration_audit(raw: Dict[str, Any]) -> None:
    """Replace any later audit with a local-only pre-provider declaration check."""
    truth = TruthContract.from_dict(raw["truth_contract"])
    partition = ContentPartition.from_dict(raw["content_partition"])
    beats = tuple(SceneBeat.from_dict(item) for item in raw["scene_beats"])
    style = StyleBible.from_dict(raw["style_bible"])
    fields = compile_model_facing_fields(
        prompt=raw["prompt"],
        negative_prompt=raw["negative_prompt"],
        truth_contract=truth,
        content_partition=partition,
        scene_beats=beats,
        style_bible=style,
    )
    bindings = tuple(
        ModelEntityBinding.from_dict(item)
        for item in raw.get("model_entity_inventory", ())
    )
    raw["model_entity_audit"] = ModelEntityAudit.from_fields(
        fields,
        tuple(
            ModelEntityDetection(
                binding.surface,
                binding.entity_class,
                model_entity_occurrence_fields(fields, binding.surface),
                tuple(
                    (label, binding.metaphor_id)
                    for label in model_entity_occurrence_fields(
                        fields,
                        binding.surface,
                    )
                    if label != "negative_prompt"
                ),
                binding.depiction_intent,
            )
            for binding in bindings
        ),
        execution_mode="mock",
        provider="local-preflight-declaration-check",
        model="deterministic-contract-check",
        run_id="local-preflight-declaration-run",
    ).to_dict()


def _reference_mapping(values: Sequence[str]) -> Dict[str, Path]:
    result: Dict[str, Path] = {}
    for value in values:
        if "=" not in value:
            raise ValueError("--reference must use ID=PATH")
        reference_id, raw_path = value.split("=", 1)
        if not reference_id or not raw_path or reference_id in result:
            raise ValueError("--reference ids and paths must be non-empty and unique")
        result[reference_id] = Path(raw_path).resolve()
    return result


def preflight_generation(
    *,
    visual_spec_raw: Mapping[str, Any],
    generation_spec_raw: Mapping[str, Any],
    source_payload_bytes: bytes,
    runtime_policy_bytes: bytes,
    capability_snapshot_bytes: bytes,
    reference_paths_by_id: Mapping[str, Path],
    execution_mode: str,
    run_id: str,
) -> GenerationPreflightReceipt:
    if execution_mode not in {"mock", "live"}:
        raise ValueError("execution_mode must be mock or live")
    visual_spec = VisualSpec.from_dict(dict(visual_spec_raw))
    normalized_generation = json.loads(_canonical(generation_spec_raw))
    if not isinstance(normalized_generation, dict):
        raise TypeError("generation spec must be an object")
    _attach_local_declaration_audit(normalized_generation)
    generation_spec = GenerationSpec.from_dict(normalized_generation)
    generation_spec.validate_against_visual_spec(visual_spec)

    try:
        source_payload = json.loads(source_payload_bytes.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise ValueError("source payload must be valid UTF-8 JSON") from exc
    source_errors = validate_source_payload_values(
        source_payload,
        visual_spec,
        generation_spec,
    )
    if source_errors:
        raise ValueError("; ".join(source_errors))

    expected_ids = {asset.id for asset in generation_spec.reference_assets}
    if set(reference_paths_by_id) != expected_ids:
        raise ValueError("reference paths must cover GenerationSpec assets exactly")
    for asset in generation_spec.reference_assets:
        path = reference_paths_by_id[asset.id]
        try:
            payload = path.read_bytes()
        except OSError as exc:
            raise ValueError("cannot read reference %s: %s" % (asset.id, exc)) from exc
        if _sha256_bytes(payload) != asset.sha256:
            raise ValueError("reference %s hash mismatch" % asset.id)
        image_errors = _reference_image_errors(path)
        if image_errors:
            raise ValueError(
                "reference %s failed image preflight: %s"
                % (asset.id, "; ".join(image_errors))
            )
        if execution_mode == "live" and asset.entity_audit.execution_mode != "live":
            raise ValueError("live preflight requires live reference entity audits")

    try:
        runtime_policy = json.loads(runtime_policy_bytes.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise ValueError("runtime policy must be valid UTF-8 JSON") from exc
    if not isinstance(runtime_policy, Mapping):
        raise TypeError("runtime policy must be a JSON object")
    policy_errors = validate_runtime_policy_values(
        runtime_policy,
        visual_spec,
        generation_spec=generation_spec,
        execution_mode=execution_mode,
    )
    if policy_errors:
        raise ValueError("; ".join(policy_errors))
    try:
        capability_snapshot = json.loads(capability_snapshot_bytes.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise ValueError("capability snapshot must be valid UTF-8 JSON") from exc
    capability_errors = validate_capability_snapshot_values(
        capability_snapshot,
        generation_spec,
    )
    if capability_errors:
        raise ValueError("; ".join(capability_errors))

    visual_sha = _sha256_bytes(_canonical(visual_spec.to_dict()).encode("utf-8"))
    return GenerationPreflightReceipt(
        generation_plan_sha256=generation_spec.preflight_plan_digest(),
        visual_spec_sha256=visual_sha,
        source_payload_sha256=_sha256_bytes(source_payload_bytes),
        compiled_prompt_sha256=generation_spec.prompt_digest(),
        reference_sha256_by_id={
            asset.id: asset.sha256 for asset in generation_spec.reference_assets
        },
        reference_audit_sha256_by_id={
            asset.id: asset.entity_audit.digest()
            for asset in generation_spec.reference_assets
        },
        runtime_policy_sha256=_sha256_bytes(runtime_policy_bytes),
        capability_snapshot_sha256=_sha256_bytes(capability_snapshot_bytes),
        execution_mode=execution_mode,
        run_id=run_id,
        issued_at=datetime.now(timezone.utc)
        .isoformat(timespec="microseconds")
        .replace("+00:00", "Z"),
    )


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--visual-spec", type=Path, required=True)
    parser.add_argument("--generation-spec", type=Path, required=True)
    parser.add_argument("--source-payload", type=Path, required=True)
    parser.add_argument("--runtime-policy", type=Path, required=True)
    parser.add_argument("--capability-snapshot", type=Path, required=True)
    parser.add_argument("--reference", action="append", default=[])
    parser.add_argument("--execution-mode", choices=("mock", "live"), required=True)
    parser.add_argument("--run-id", required=True)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    try:
        receipt = preflight_generation(
            visual_spec_raw=_load_json(args.visual_spec, "VisualSpec"),
            generation_spec_raw=_load_json(args.generation_spec, "GenerationSpec"),
            source_payload_bytes=args.source_payload.read_bytes(),
            runtime_policy_bytes=args.runtime_policy.read_bytes(),
            capability_snapshot_bytes=args.capability_snapshot.read_bytes(),
            reference_paths_by_id=_reference_mapping(args.reference),
            execution_mode=args.execution_mode,
            run_id=args.run_id,
        )
        args.out.parent.mkdir(parents=True, exist_ok=True)
        args.out.write_text(
            json.dumps(receipt.to_dict(), ensure_ascii=False, indent=2) + "\n",
            encoding="utf-8",
        )
    except (KeyError, OSError, TypeError, ValueError) as exc:
        print("preflight failed: %s" % exc, file=sys.stderr)
        return 1
    print(json.dumps({"ok": True, "receipt_sha256": receipt.digest()}))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
