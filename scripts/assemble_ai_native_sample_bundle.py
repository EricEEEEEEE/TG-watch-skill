#!/usr/bin/env python3
"""Assemble the checked-in AI-native sample from independently produced evidence.

This command never fabricates or rewrites semantic audit conclusions.  It accepts
artifact-bound reports, verifies their provenance and coverage, then performs only
deterministic packaging: hashes, prompt pairs, captions, previews, and manifests.
"""
from __future__ import annotations

import argparse
import copy
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import re
import sys
from typing import Any, Mapping


ROOT = Path(__file__).resolve().parents[1]
SAMPLE = ROOT / "assets" / "examples" / "ai-native-signal-funnel"
sys.path.insert(0, str(ROOT / "scripts"))

from generation_spec import (  # noqa: E402
    GenerationManifest,
    GenerationPreflightReceipt,
    GenerationSpec,
    ModelEntityAudit,
)
from validate_generated_visual import (  # noqa: E402
    _compiled_blind_description,
    _release_mobile_preview_results,
)
from visual_spec import VisualSpec  # noqa: E402


CANDIDATE_FILES = ("candidate-c.png", "candidate-d.png")
REPORT_FIELDS = (
    "visible_entities",
    "visible_actions",
    "visible_text",
    "visible_numbers",
    "implied_meanings",
    "implied_claims",
    "possible_unsupported_implications",
    "unsupported_literal_claims",
    "unauthorized_faces",
    "unauthorized_logos",
    "unauthorized_locations",
    "forbidden_depictions",
)
REQUEST_IDS = (
    "exec-e04503ed-a143-4f77-8ae5-0403fc154e0e",
    "exec-c95c654f-80b8-40eb-b358-97d70a0fb24f",
)
XMP_INSTANCE_RE = re.compile(rb"xmp:iid:([0-9a-fA-F-]{36})")


def canonical(value: Any) -> str:
    return json.dumps(
        value,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
    )


def digest_bytes(value: bytes) -> str:
    return hashlib.sha256(value).hexdigest()


def digest_file(path: Path) -> str:
    return digest_bytes(path.read_bytes())


def load_json(path: Path, label: str) -> dict[str, Any]:
    value = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(value, dict):
        raise TypeError("%s must be a JSON object" % label)
    return value


def write_json(path: Path, value: Any) -> str:
    payload = (json.dumps(value, ensure_ascii=False, indent=2) + "\n").encode(
        "utf-8"
    )
    path.write_bytes(payload)
    return digest_bytes(payload)


def artifact(path: Path) -> dict[str, str]:
    return {
        "path": str(path.relative_to(SAMPLE)),
        "sha256": digest_file(path),
    }


def require_report_map(
    raw: Mapping[str, Any],
    candidate_hashes: tuple[str, ...],
    label: str,
    request_by_hash: Mapping[str, str],
) -> dict[str, dict[str, Any]]:
    if set(raw) != set(candidate_hashes):
        raise ValueError("%s must cover the exact candidate hashes" % label)
    result: dict[str, dict[str, Any]] = {}
    for digest in candidate_hashes:
        report = raw[digest]
        if not isinstance(report, Mapping):
            raise TypeError("%s[%s] must be an object" % (label, digest[:12]))
        provenance = report.get("provenance")
        if not isinstance(provenance, Mapping):
            raise TypeError("%s[%s] provenance is missing" % (label, digest[:12]))
        if provenance.get("execution_mode") != "live":
            raise ValueError("%s[%s] is not live evidence" % (label, digest[:12]))
        if provenance.get("artifact_sha256") != digest:
            raise ValueError("%s[%s] artifact binding mismatch" % (label, digest[:12]))
        if provenance.get("request_id") != request_by_hash[digest]:
            raise ValueError("%s[%s] request binding mismatch" % (label, digest[:12]))
        for key in ("provider", "model", "run_id"):
            if not isinstance(provenance.get(key), str) or not provenance[key].strip():
                raise ValueError(
                    "%s[%s] provenance.%s is missing" % (label, digest[:12], key)
                )
        result[digest] = copy.deepcopy(dict(report))
    return result


def verify_blind_reports(reports: Mapping[str, Mapping[str, Any]]) -> None:
    for digest, report in reports.items():
        if report.get("blind") is not True or report.get("input_scope") != "artifact_only":
            raise ValueError("blind report %s is not artifact_only" % digest[:12])
        values: dict[str, list[str]] = {}
        for field in REPORT_FIELDS:
            value = report.get(field, [])
            if not isinstance(value, list) or not all(
                isinstance(item, str) and item.strip() for item in value
            ):
                raise ValueError("blind report %s.%s is invalid" % (digest[:12], field))
            values[field] = list(value)
        if report.get("description") != _compiled_blind_description(values):
            raise ValueError(
                "blind report %s description is not deterministically compiled"
                % digest[:12]
            )


def xmp_instance_id(path: Path) -> str:
    match = XMP_INSTANCE_RE.search(path.read_bytes())
    if match is None:
        raise ValueError("candidate lacks an embedded XMP instance id: %s" % path)
    return "xmp:iid:" + match.group(1).decode("ascii").lower()


def candidate_credentials(
    candidate_paths: tuple[Path, ...],
    model: Mapping[str, str],
) -> dict[str, Any]:
    return {
        digest_file(path): {
            "artifact_sha256": digest_file(path),
            "digital_source_type": "trainedAlgorithmicMedia",
            "generator": model["provider"],
            "model": model["id"],
            "instance_id": xmp_instance_id(path),
            "manifest_store": "embedded_c2pa",
            "credential_assurance": "embedded_claim_present",
            "origin_assurance": "requires_local_trust_verification",
        }
        for path in candidate_paths
    }


def request_started_at_mapping(values: list[str]) -> dict[str, str]:
    result: dict[str, str] = {}
    for value in values:
        if "=" not in value:
            raise ValueError("--request-started-at must use REQUEST_ID=RFC3339Z")
        request_id, issued_at = value.split("=", 1)
        if request_id in result or not request_id or not issued_at.endswith("Z"):
            raise ValueError("request start records must be unique UTC RFC3339Z values")
        try:
            parsed = datetime.fromisoformat(issued_at.replace("Z", "+00:00"))
        except ValueError as exc:
            raise ValueError("request start timestamp is invalid") from exc
        if parsed.utcoffset() != timezone.utc.utcoffset(parsed):
            raise ValueError("request start timestamp must use UTC")
        result[request_id] = issued_at
    if set(result) != set(REQUEST_IDS):
        raise ValueError("request start records must cover the exact request IDs")
    return result


def critic_rank(report: Mapping[str, Any], stable_index: int) -> tuple[float, float, float, int]:
    """Return the fixed, deterministic candidate-selection rank."""

    complementarity = float(report.get("complementarity_score", -1))
    mobile = float(report.get("mobile_score", -1))
    return (complementarity + mobile, complementarity, mobile, -stable_index)


def require_highest_scoring_candidate(
    critic: Mapping[str, Mapping[str, Any]],
    candidate_hashes: tuple[str, ...],
    selected_hash: str,
    *,
    minimum_complementarity: float,
    minimum_mobile: float,
) -> None:
    """Reject a manually selected candidate when a better passing candidate exists."""

    eligible: list[str] = []
    for digest in candidate_hashes:
        report = critic[digest]
        if (
            report.get("pass") is True
            and report.get("grounded") is True
            and float(report.get("complementarity_score", -1))
            >= minimum_complementarity
            and float(report.get("mobile_score", -1)) >= minimum_mobile
        ):
            eligible.append(digest)
    if selected_hash not in eligible:
        raise ValueError("selected candidate did not pass every fixed critic gate")
    best = max(
        eligible,
        key=lambda digest: critic_rank(
            critic[digest], candidate_hashes.index(digest)
        ),
    )
    if selected_hash != best:
        raise ValueError(
            "selected candidate is not the highest-scoring passing candidate"
        )


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--preflight-receipt", type=Path, required=True)
    parser.add_argument("--entity-audit", type=Path, required=True)
    parser.add_argument("--blind-reports", type=Path, required=True)
    parser.add_argument("--critic-reports", type=Path, required=True)
    parser.add_argument("--safety-bundle", type=Path, required=True)
    parser.add_argument("--ocr-verification", type=Path, required=True)
    parser.add_argument(
        "--selected-candidate",
        choices=CANDIDATE_FILES,
        required=True,
    )
    parser.add_argument("--latency-ms", type=int, default=240000)
    parser.add_argument(
        "--request-started-at",
        action="append",
        default=[],
        metavar="REQUEST_ID=RFC3339Z",
    )
    args = parser.parse_args()
    request_started_at = request_started_at_mapping(args.request_started_at)

    generation_path = SAMPLE / "generation-spec.json"
    visual_path = SAMPLE / "visual-spec.json"
    source_path = SAMPLE / "source-payload.json"
    runtime_path = SAMPLE / "audit" / "runtime-policy.json"
    capability_path = SAMPLE / "audit" / "capability-snapshot.json"
    overlay_path = SAMPLE / "overlay-spec.json"
    final_path = SAMPLE / "final-hybrid.png"
    candidate_paths = tuple(SAMPLE / name for name in CANDIDATE_FILES)
    candidate_hashes = tuple(digest_file(path) for path in candidate_paths)
    candidate_by_name = dict(zip(CANDIDATE_FILES, candidate_hashes))
    selected_hash = candidate_by_name[args.selected_candidate]
    request_by_hash = dict(zip(candidate_hashes, REQUEST_IDS))

    generation_raw = load_json(generation_path, "GenerationSpec")
    entity_raw = load_json(args.entity_audit, "model entity audit")
    entity_audit = ModelEntityAudit.from_dict(entity_raw)
    if entity_audit.execution_mode != "live":
        raise ValueError("model entity audit must be live")
    generation_raw["model_entity_audit"] = entity_audit.to_dict()
    spec = GenerationSpec.from_dict(generation_raw)
    write_json(generation_path, spec.to_dict())

    visual = VisualSpec.from_dict(load_json(visual_path, "VisualSpec"))
    receipt_raw = load_json(args.preflight_receipt, "preflight receipt")
    receipt = GenerationPreflightReceipt.from_dict(receipt_raw)
    receipt.validate_against(
        visual,
        spec,
        source_payload_sha256=digest_file(source_path),
        runtime_policy_sha256=digest_file(runtime_path),
        capability_snapshot_sha256=digest_file(capability_path),
    )
    if receipt.execution_mode != "live":
        raise ValueError("sample requires a live preflight receipt")

    blind = require_report_map(
        load_json(args.blind_reports, "blind reports"),
        candidate_hashes,
        "blind reports",
        request_by_hash,
    )
    verify_blind_reports(blind)
    critic = require_report_map(
        load_json(args.critic_reports, "critic reports"),
        candidate_hashes,
        "critic reports",
        request_by_hash,
    )
    safety_bundle = load_json(args.safety_bundle, "safety bundle")
    safety_raw = safety_bundle.get("safety_reports")
    moderation_raw = safety_bundle.get("moderation_reports")
    if not isinstance(safety_raw, Mapping) or not isinstance(moderation_raw, Mapping):
        raise TypeError("safety bundle must contain safety_reports and moderation_reports")
    safety = require_report_map(
        safety_raw,
        candidate_hashes,
        "safety reports",
        request_by_hash,
    )
    moderation = require_report_map(
        moderation_raw,
        candidate_hashes,
        "moderation reports",
        request_by_hash,
    )
    ocr_raw = load_json(args.ocr_verification, "OCR verification")
    candidate_ocr_raw = ocr_raw.get("candidate_reports")
    final_ocr = ocr_raw.get("final_overlay")
    if not isinstance(candidate_ocr_raw, Mapping) or not isinstance(final_ocr, Mapping):
        raise TypeError("OCR verification must contain candidate_reports and final_overlay")
    candidate_ocr = require_report_map(
        candidate_ocr_raw,
        candidate_hashes,
        "candidate OCR reports",
        request_by_hash,
    )

    capability = load_json(capability_path, "capability snapshot")
    model = capability.get("model")
    resolution = capability.get("capability_resolution")
    if not isinstance(model, Mapping) or not isinstance(resolution, Mapping):
        raise TypeError("capability snapshot lacks model or capability_resolution")
    model = {key: str(model[key]) for key in ("provider", "id", "version")}

    prompt_pair = canonical(
        {
            "negative_prompt": spec.compiled_provider_negative_prompt(),
            "prompt": spec.compiled_provider_prompt(),
        }
    )
    prompt_hash = digest_bytes(prompt_pair.encode("utf-8"))
    prompt_paths = tuple(SAMPLE / "prompts" / name.replace(".png", ".json") for name in CANDIDATE_FILES)
    for path in prompt_paths:
        path.write_text(prompt_pair, encoding="utf-8")

    selected_critic = critic[selected_hash]
    require_highest_scoring_candidate(
        critic,
        candidate_hashes,
        selected_hash,
        minimum_complementarity=spec.minimum_complementarity_score,
        minimum_mobile=spec.minimum_mobile_score,
    )

    overlay = load_json(overlay_path, "overlay spec")
    if overlay.get("source_candidate_sha256") != selected_hash:
        raise ValueError("overlay spec is not bound to the selected candidate")
    if not final_path.is_file() or digest_file(final_path) == selected_hash:
        raise ValueError("final composite is missing or equals the raw candidate")
    final_hash = digest_file(final_path)
    if final_ocr.get("provenance", {}).get("artifact_sha256") != final_hash:
        raise ValueError("final OCR report is not bound to the final composite")

    caption_lines = [claim.text for claim in spec.truth_contract.claims]
    caption_lines.append(spec.text_policy.disclosure)
    caption_text = "\n".join(caption_lines)
    caption_path = SAMPLE / "native-caption.txt"
    caption_path.write_text(caption_text, encoding="utf-8")

    mobile, mobile_errors = _release_mobile_preview_results(
        final_path,
        SAMPLE / "mobile",
    )
    if mobile_errors:
        raise ValueError("mobile preview validation failed: " + "; ".join(mobile_errors))
    mobile_artifacts = {
        width: {
            "path": str(Path(state["path"]).relative_to(SAMPLE)),
            "sha256": state["sha256"],
        }
        for width, state in mobile.items()
    }

    reports_dir = SAMPLE / "reports"
    audit_dir = SAMPLE / "audit"
    blind_path = reports_dir / "blind-vlm.json"
    critic_path = reports_dir / "grounding-critic.json"
    safety_path = reports_dir / "independent-safety.json"
    moderation_path = reports_dir / "moderation.json"
    ocr_path = reports_dir / "ocr-verification.json"
    write_json(blind_path, blind)
    write_json(critic_path, critic)
    write_json(safety_path, safety)
    write_json(moderation_path, moderation)
    write_json(
        ocr_path,
        {"candidate_reports": candidate_ocr, "final_overlay": copy.deepcopy(final_ocr)},
    )

    rejection_reasons: dict[str, list[str]] = {}
    for digest in candidate_hashes:
        if digest == selected_hash:
            continue
        report = critic[digest]
        reasons: list[str] = []
        if report.get("pass") is not True:
            reasons.append("independent critic did not pass the candidate")
        if float(report.get("complementarity_score", -1)) < spec.minimum_complementarity_score:
            reasons.append("complementarity score is below the fixed threshold")
        if float(report.get("mobile_score", -1)) < spec.minimum_mobile_score:
            reasons.append("mobile score is below the fixed threshold")
        if not reasons:
            if critic_rank(
                report, candidate_hashes.index(digest)
            ) >= critic_rank(
                selected_critic, candidate_hashes.index(selected_hash)
            ):
                raise ValueError(
                    "unselected passing candidate is not ranked below the selection"
                )
            reasons.append(
                "lower fixed aggregate critic score than the selected candidate"
            )
        rejection_reasons[digest] = reasons

    manifest = GenerationManifest(
        generation_spec_sha256=spec.digest(),
        model=model,
        prompt_sha256=spec.prompt_digest(),
        preflight_receipt_sha256=receipt.digest(),
        source_payload_sha256=digest_file(source_path),
        reference_sha256_by_id={},
        reference_audit_sha256_by_id={},
        request_preflight_receipt_sha256={
            request_id: receipt.digest() for request_id in REQUEST_IDS
        },
        reference_hashes=(),
        candidate_hashes=candidate_hashes,
        request_ids=REQUEST_IDS,
        candidate_seeds={digest: "not_exposed" for digest in candidate_hashes},
        candidate_prompt_sha256={digest: prompt_hash for digest in candidate_hashes},
        candidate_rounds={candidate_hashes[0]: 1, candidate_hashes[1]: 2},
        latency_ms=args.latency_ms,
        generation_rounds=2,
        capability_resolution={key: bool(value) for key, value in resolution.items()},
        blind_vlm_reports=blind,
        ocr_reports=candidate_ocr,
        critic_reports=critic,
        safety_reports=safety,
        moderation_reports=moderation,
        outcome="selected",
        selected_candidate_hash=selected_hash,
        final_artifact_sha256=final_hash,
        rejection_reasons={key: tuple(value) for key, value in rejection_reasons.items()},
        selection_reason=(
            "%s passed every fixed gate and best preserved the source-bound filtering "
            "metaphor at mobile size; its raw component requires the exact final disclosure."
            % args.selected_candidate.replace(".png", "").title()
        ),
        execution_mode="live",
    )
    manifest.validate_against(spec)

    provider_path = audit_dir / "provider-metadata.json"
    provider_metadata = {
        "model": model,
        "request_ids": list(REQUEST_IDS),
        "candidate_hashes": list(candidate_hashes),
        "prompt_sha256": spec.prompt_digest(),
        "latency_ms": args.latency_ms,
        "latency_measurement": "observer wall-clock estimate; provider latency not exposed",
        "preflight_receipt_sha256": receipt.digest(),
        "request_preflight_receipt_sha256": {
            request_id: receipt.digest() for request_id in REQUEST_IDS
        },
        "request_started_at_by_id": request_started_at,
    }
    write_json(provider_path, provider_metadata)
    permutation_path = audit_dir / "blind-permutation.json"
    write_json(
        permutation_path,
        {
            "candidate_hashes": list(reversed(candidate_hashes)),
            "input_scope": "artifact_only",
            "prompt_or_caption_provided": False,
            "note": "Review order is recorded independently of selection order.",
        },
    )

    claims = list(spec.truth_contract.claims)
    claim_ids = [claim.id for claim in claims]
    source_paths = [path for claim in claims for path in claim.source_paths]
    fallback_path = SAMPLE / "fallback.txt"
    fallback_content = "\n".join(claim.text for claim in claims)
    if fallback_path.read_text(encoding="utf-8").rstrip("\n") != fallback_content:
        raise ValueError("fallback.txt no longer matches canonical source claims")
    deterministic_path = SAMPLE / "deterministic-fallback.png"
    deterministic_spec = SAMPLE / "deterministic-fallback-spec.json"
    fallback_mobile = {
        width: artifact(SAMPLE / "mobile-fallback" / ("deterministic-fallback-%spx.png" % width))
        for width in ("320", "375", "390", "430")
    }

    audit_artifacts = {
        "visual_spec": artifact(visual_path),
        "generation_spec": artifact(generation_path),
        "overlay_spec": artifact(overlay_path),
        "runtime_policy": artifact(runtime_path),
        "capability_snapshot": artifact(capability_path),
        "provider_metadata": artifact(provider_path),
        "blind_permutation": artifact(permutation_path),
        "blind_vlm_report": artifact(blind_path),
        "grounding_critic_report": artifact(critic_path),
        "independent_safety_report": artifact(safety_path),
        "moderation_report": artifact(moderation_path),
        "ocr_verification": artifact(ocr_path),
    }
    bundle = {
        "schema_version": "1.0",
        "release_tier": "live",
        "source_payload_artifact": artifact(source_path),
        "visual_spec": visual.to_dict(),
        "generation_spec": spec.to_dict(),
        "generation_manifest": manifest.to_dict(),
        "candidate_artifacts": {
            digest: path.name for digest, path in zip(candidate_hashes, candidate_paths)
        },
        "candidate_prompt_artifacts": {
            digest: str(path.relative_to(SAMPLE))
            for digest, path in zip(candidate_hashes, prompt_paths)
        },
        "reference_artifacts": {},
        "content_credentials": candidate_credentials(candidate_paths, model),
        "native_caption": {
            "claim_ids": claim_ids,
            "source_paths": source_paths,
            "content": caption_text,
            "artifact": artifact(caption_path),
        },
        "strategy_fallback_artifacts": {
            "deterministic-image": {
                "path": deterministic_path.name,
                "sha256": digest_file(deterministic_path),
                "aspect_ratio": "300:281",
                "claim_ids": claim_ids,
                "source_paths": source_paths,
                "render_spec_artifact": artifact(deterministic_spec),
                "mobile_preview_artifacts": fallback_mobile,
            }
        },
        "fallback": {
            "available": True,
            "fail_closed": True,
            "modality": "text",
            "claim_ids": claim_ids,
            "source_paths": source_paths,
            "content": fallback_content,
            "triggers": [
                "generation_error",
                "moderation_rejection",
                "all_candidates_rejected",
                "blind_vlm_unavailable",
                "ocr_unavailable",
                "critic_unavailable",
                "capability_unavailable",
                "prompt_provenance_failure",
                "artifact_validation_failure",
                "overlay_failure",
                "temporary_url_expiry",
                "disclosure_loss",
            ],
            "artifact": artifact(fallback_path),
        },
        "final_artifact": {
            "path": final_path.name,
            "sha256": final_hash,
            "deterministic_overlay": {
                "claim_ids": list(spec.text_policy.deterministic_overlay_claim_ids),
                "rendered_text_by_claim": {
                    claim_id: [next(claim.text for claim in claims if claim.id == claim_id)]
                    for claim_id in spec.text_policy.deterministic_overlay_claim_ids
                },
                "disclosure": spec.text_policy.disclosure,
                "ocr_report": copy.deepcopy(final_ocr),
            },
        },
        "mobile_preview_artifacts": mobile_artifacts,
        "audit_artifacts": audit_artifacts,
        "preflight_receipt": receipt.to_dict(),
        "preflight_runtime_policy_artifact": artifact(runtime_path),
        "preflight_capability_snapshot_artifact": artifact(capability_path),
    }
    bundle_path = SAMPLE / "release-bundle.json"
    write_json(bundle_path, bundle)
    print(
        json.dumps(
            {
                "ok": True,
                "selected_candidate_sha256": selected_hash,
                "final_artifact_sha256": final_hash,
                "preflight_receipt_sha256": receipt.digest(),
                "release_bundle_sha256": digest_file(bundle_path),
            }
        )
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
