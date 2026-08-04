import hashlib
import json
import sys
import unittest
from pathlib import Path


SCRIPTS = Path(__file__).resolve().parents[1] / "scripts"
sys.path.insert(0, str(SCRIPTS))

from generation_spec import (  # noqa: E402
    Claim,
    ContentPartition,
    DisclosureMitigation,
    GenerationKind,
    GenerationManifest,
    GenerationSpec,
    Layout,
    Metaphor,
    ModelEntityAudit,
    ModelEntityBinding,
    ModelEntityDetection,
    ReferenceAsset,
    ReferenceEntityAudit,
    ReferenceEntityDetection,
    SceneBeat,
    Sensitivity,
    StyleBible,
    TextPolicy,
    Tone,
    TruthContract,
    compile_model_facing_fields,
    model_entity_occurrence_fields,
    model_entity_surface_occurs,
    prompt_digest,
)
from visual_spec import (  # noqa: E402
    ModalityScores,
    ModelGate,
    MotionAdmission,
    MotionAdmissionBasis,
    MotionStateBinding,
    NarrativeRole,
    RepresentationRole,
    SemanticRole,
    VisualDatum,
    VisualIntent,
    make_visual_spec,
)


def digest(label):
    return hashlib.sha256(label.encode("utf-8")).hexdigest()


class GenerationSpecTests(unittest.TestCase):
    def test_documented_generation_spec_is_executable(self):
        reference = (
            Path(__file__).resolve().parents[1]
            / "references"
            / "ai-generated-visuals.md"
        ).read_text(encoding="utf-8")
        documented = json.loads(
            reference.split("```json", 1)[1].split("```", 1)[0]
        )
        spec = GenerationSpec.from_dict(documented)
        self.assertTrue(spec.scene_beats[0].prompt_excerpts)

    def truth_contract(self):
        return TruthContract(
            claims=(
                Claim(
                    id="c0",
                    text="Global signal radar",
                    source_paths=("$.headline",),
                    risk="descriptive",
                    depiction_permission="text-only",
                ),
                Claim(
                    id="c1",
                    text="Many sourced signals converge into one digest",
                    source_paths=("$.stories[0].summary",),
                    risk="descriptive",
                    allowed_entities=("light beams", "radar screen"),
                ),
            ),
            metaphors=(
                Metaphor(
                    id="m1",
                    meaning="Many light beams converge into one radar screen",
                    source_claim_ids=("c1",),
                    must_not_imply=("causality", "specific location"),
                ),
            ),
            forbidden_depictions=(
                "model-rendered text",
                "model-rendered numbers",
                "unsourced people or logos",
            ),
            required_disclosures=("AI-generated editorial illustration",),
            documentary_boundaries=(
                "Never present generated media as documentary evidence.",
            ),
        )

    def content_partition(self):
        return ContentPartition(
            native_text_claim_ids=("c0", "c1"),
            deterministic_overlay_claim_ids=(),
            generated_metaphor_ids=("m1",),
            allowed_shared_claim_ids=(),
        )

    def generation_spec(self, **overrides):
        values = {
            "representation_role": RepresentationRole.EDITORIAL,
            "kind": GenerationKind.EDITORIAL_COMIC,
            "aspect_ratio": "4:5",
            "prompt": "Text-free editorial comic: symbolic rays converge into one instrument.",
            "negative_prompt": "No words, numbers, logos, signatures, or documentary photography.",
            "truth_contract": self.truth_contract(),
            "content_partition": self.content_partition(),
            "scene_beats": (
                SceneBeat(
                    id="s1",
                    description="Signals converge into a calm abstract display.",
                    metaphor_ids=("m1",),
                ),
            ),
            "text_policy": TextPolicy(
                in_model_text="forbidden",
                deterministic_overlay_claim_ids=(),
                disclosure="AI-generated editorial illustration",
            ),
            "layout": Layout(
                mode="single-panel",
                panel_count=1,
                safe_margin_pct=6,
            ),
            "style_bible": StyleBible(
                style="editorial comic with symbolic geometry",
                palette=("navy", "amber", "white"),
                continuity_keys=("single abstract instrument", "converging rays"),
            ),
            "required_capabilities": (
                "llm_planner",
                "image_generator",
                "vision_critic",
                "ocr",
            ),
            "sensitivity": Sensitivity.STANDARD,
            "tone": Tone.NEUTRAL,
            "latency_budget_ms": 60000,
            "model_entity_inventory": (
                ModelEntityBinding("light beams", "m1", "c1"),
                ModelEntityBinding("radar screen", "m1", "c1"),
            ),
            "minimum_complementarity_score": 70,
            "minimum_mobile_score": 70,
            "candidate_count": 3,
            "max_generation_rounds": 2,
        }
        if overrides.get("representation_role") is RepresentationRole.HYBRID:
            values["content_partition"] = ContentPartition(
                native_text_claim_ids=("c0", "c1"),
                deterministic_overlay_claim_ids=("c0",),
                generated_metaphor_ids=("m1",),
                allowed_shared_claim_ids=("c0",),
            )
            values["text_policy"] = TextPolicy(
                in_model_text="forbidden",
                deterministic_overlay_claim_ids=("c0",),
                disclosure="AI-generated editorial illustration",
            )
        values.update(overrides)
        if "model_entity_audit" not in overrides:
            audit_fields = compile_model_facing_fields(
                prompt=values["prompt"],
                negative_prompt=values["negative_prompt"],
                truth_contract=values["truth_contract"],
                content_partition=values["content_partition"],
                scene_beats=values["scene_beats"],
                style_bible=values["style_bible"],
            )
            values["model_entity_audit"] = ModelEntityAudit.from_fields(
                audit_fields,
                tuple(
                    ModelEntityDetection(
                        binding.surface,
                        binding.entity_class,
                        model_entity_occurrence_fields(
                            audit_fields,
                            binding.surface,
                        ),
                        tuple(
                            (label, binding.metaphor_id)
                            for label in model_entity_occurrence_fields(
                                audit_fields,
                                binding.surface,
                            )
                            if label != "negative_prompt"
                        ),
                        binding.depiction_intent,
                    )
                    for binding in values["model_entity_inventory"]
                ),
                execution_mode="mock",
                provider="fixture-entity-review",
                model="fixture-ner",
                run_id="fixture-entity-run-001",
            )
        return GenerationSpec(**values)

    def truth_contract_with_disclosure(
        self,
        disclosure,
        *,
        claims=None,
        metaphors=None,
    ):
        base = self.truth_contract()
        return TruthContract(
            claims=claims or base.claims,
            metaphors=metaphors or base.metaphors,
            forbidden_depictions=base.forbidden_depictions,
            required_disclosures=(disclosure,),
            documentary_boundaries=base.documentary_boundaries,
        )

    def hybrid_mitigation_spec(
        self,
        mitigations,
        *,
        disclosure="AI-generated editorial illustration; it does not imply causality.",
        truth_contract=None,
    ):
        truth_contract = truth_contract or self.truth_contract_with_disclosure(
            disclosure
        )
        return self.generation_spec(
            representation_role=RepresentationRole.HYBRID,
            kind=GenerationKind.ILLUSTRATED_INFOGRAPHIC,
            truth_contract=truth_contract,
            text_policy=TextPolicy(
                in_model_text="forbidden",
                deterministic_overlay_claim_ids=("c0",),
                disclosure=disclosure,
                disclosure_mitigations=tuple(mitigations),
            ),
        )

    def visual_spec(self, **overrides):
        values = {
            "primary_question": "What mental model explains this signal digest?",
            "headline": "Global signal radar",
            "answer": "Signals converge",
            "semantic_roles": (SemanticRole.STATUS,),
            "intents": (VisualIntent.DIGEST,),
            "evidence": (
                VisualDatum(
                    label="Headline",
                    value="Global signal radar",
                    role=SemanticRole.STATUS,
                    source_path="$.headline",
                ),
                VisualDatum(
                    label="Summary",
                    value="Many sourced signals converge into one digest",
                    role=SemanticRole.STATUS,
                    source_path="$.stories[0].summary",
                ),
            ),
            "scores": ModalityScores(30, 90, 0),
            "representation_role": RepresentationRole.EDITORIAL,
            "narrative_roles": (NarrativeRole.THEME, NarrativeRole.ACTION),
            "model_gate": ModelGate(
                llm_planner=True,
                image_generator=True,
                vision_critic=True,
                ocr=True,
            ),
        }
        values.update(overrides)
        return make_visual_spec(**values)

    def manifest(self, spec=None, **overrides):
        spec = spec or self.generation_spec()
        candidates = (digest("candidate-a"), digest("candidate-b"), digest("candidate-c"))
        selected = candidates[1]
        reports = {
            candidate: {"summary": "blind report for " + candidate[:8]}
            for candidate in candidates
        }
        values = {
            "generation_spec_sha256": spec.digest(),
            "model": {
                "provider": "available-image-adapter",
                "id": "image-model",
                "version": "2026-08",
                "request_id": "request-1",
            },
            "prompt_sha256": spec.prompt_digest(),
            "preflight_receipt_sha256": digest("preflight-receipt"),
            "source_payload_sha256": digest("source-payload"),
            "reference_sha256_by_id": {
                asset.id: asset.sha256 for asset in spec.reference_assets
            },
            "reference_audit_sha256_by_id": {
                asset.id: asset.entity_audit.digest()
                for asset in spec.reference_assets
            },
            "request_preflight_receipt_sha256": {
                "request-1": digest("preflight-receipt")
            },
            "reference_hashes": tuple(
                asset.sha256 for asset in spec.reference_assets
            ),
            "candidate_hashes": candidates,
            "request_ids": ("request-1",),
            "candidate_seeds": {
                candidates[0]: 101,
                candidates[1]: "not_exposed",
                candidates[2]: None,
            },
            "candidate_prompt_sha256": {
                candidates[0]: digest("actual-prompt-a"),
                candidates[1]: digest("actual-prompt-b"),
                candidates[2]: digest("actual-prompt-c"),
            },
            "candidate_rounds": {
                candidates[0]: 1,
                candidates[1]: 1,
                candidates[2]: 1,
            },
            "latency_ms": 1200,
            "generation_rounds": 1,
            "capability_resolution": {
                "llm_planner": True,
                "image_generator": True,
                "video_generator": False,
                "vision_critic": True,
                "ocr": True,
            },
            "blind_vlm_reports": reports,
            "ocr_reports": {
                candidate: {"text": []} for candidate in candidates
            },
            "critic_reports": {
                candidate: {"grounded": candidate == selected}
                for candidate in candidates
            },
            "safety_reports": {
                candidate: {"status": "passed"} for candidate in candidates
            },
            "moderation_reports": {
                candidate: {"passed": True} for candidate in candidates
            },
            "outcome": "selected",
            "selected_candidate_hash": selected,
            "final_artifact_sha256": digest("final-composite"),
            "rejection_reasons": {
                candidates[0]: ("weaker mobile focal point",),
                candidates[2]: ("critic found an unsupported logo",),
            },
            "selection_reason": "Best grounded, text-free mobile composition.",
            "execution_mode": "mock",
        }
        values.update(overrides)
        if (
            "request_ids" in overrides
            and "request_preflight_receipt_sha256" not in overrides
        ):
            values["request_preflight_receipt_sha256"] = {
                request_id: values["preflight_receipt_sha256"]
                for request_id in values["request_ids"]
            }
        return GenerationManifest(**values)

    def test_generation_spec_round_trip_and_digests_are_stable(self):
        spec = self.generation_spec()
        restored = GenerationSpec.from_dict(spec.to_dict())
        self.assertEqual(restored, spec)
        self.assertEqual(restored.digest(), spec.digest())
        self.assertEqual(len(spec.digest()), 64)
        self.assertNotEqual(spec.digest(), spec.prompt_digest())
        self.assertEqual(
            spec.prompt_digest(),
            prompt_digest(
                spec.compiled_provider_prompt(),
                spec.compiled_provider_negative_prompt(),
            ),
        )

    def test_generated_motion_states_require_active_claim_metaphor_scene_ownership(self):
        values = ("input", "gate", "output")
        bindings = tuple(
            MotionStateBinding.build("$.steps[%d]" % index, value)
            for index, value in enumerate(values)
        )
        motion_visual = self.visual_spec(
            semantic_roles=(SemanticRole.STATUS, SemanticRole.SEQUENCE),
            intents=(VisualIntent.STATE_CHANGE,),
            evidence=(
                VisualDatum(
                    label="Headline",
                    value="Global signal radar",
                    role=SemanticRole.STATUS,
                    source_path="$.headline",
                ),
                VisualDatum(
                    label="Summary",
                    value="Many sourced signals converge into one digest",
                    role=SemanticRole.STATUS,
                    source_path="$.stories[0].summary",
                ),
                VisualDatum(
                    label="Steps",
                    value='["input","gate","output"]',
                    role=SemanticRole.SEQUENCE,
                    source_path="$.steps",
                ),
            )
            + tuple(
                VisualDatum(
                    label="Step %d" % (index + 1),
                    value=value,
                    role=SemanticRole.STATUS,
                    source_path=binding.source_path,
                )
                for index, (value, binding) in enumerate(zip(values, bindings))
            ),
            scores=ModalityScores(20, 40, 90),
            model_gate=ModelGate(
                llm_planner=True,
                image_generator=True,
                video_generator=True,
                vision_critic=True,
                ocr=True,
            ),
            motion_admission=MotionAdmission.build(
                basis=MotionAdmissionBasis.TRUSTED_ART_DIRECTION,
                states=bindings,
            ),
        )
        unrelated = self.generation_spec(
            kind=GenerationKind.EDITORIAL_MOTION,
            required_capabilities=(
                "llm_planner",
                "video_generator",
                "vision_critic",
                "ocr",
            ),
        )
        with self.assertRaisesRegex(ValueError, "claim-to-metaphor-to-scene-beat"):
            unrelated.validate_against_visual_spec(motion_visual)

        base = self.truth_contract()
        related_claim = Claim(
            id="c1",
            text="Three supplied states form the motion sequence",
            source_paths=("$.steps",),
            risk="descriptive",
            allowed_entities=("light beams", "radar screen"),
        )
        related_truth = TruthContract(
            claims=(base.claims[0], related_claim),
            metaphors=base.metaphors,
            forbidden_depictions=base.forbidden_depictions,
            required_disclosures=base.required_disclosures,
            documentary_boundaries=base.documentary_boundaries,
        )
        related = self.generation_spec(
            kind=GenerationKind.EDITORIAL_MOTION,
            truth_contract=related_truth,
            required_capabilities=(
                "llm_planner",
                "video_generator",
                "vision_critic",
                "ocr",
            ),
        )
        related.validate_against_visual_spec(motion_visual)

        structured_values = (
            {"time": "10:00", "value": 1},
            {"time": "10:05", "value": 2},
            {"time": "10:10", "value": 3},
        )
        structured_bindings = tuple(
            MotionStateBinding.build("$.series[%d]" % index, value)
            for index, value in enumerate(structured_values)
        )
        structured_visual = self.visual_spec(
            semantic_roles=(
                SemanticRole.STATUS,
                SemanticRole.SEQUENCE,
                SemanticRole.SCALAR,
            ),
            intents=(VisualIntent.STATE_CHANGE,),
            evidence=(
                VisualDatum(
                    label="Headline",
                    value="Global signal radar",
                    role=SemanticRole.STATUS,
                    source_path="$.headline",
                ),
                VisualDatum(
                    label="Series",
                    value='[{"time":"10:00","value":1},{"time":"10:05","value":2},{"time":"10:10","value":3}]',
                    role=SemanticRole.SEQUENCE,
                    source_path="$.series",
                ),
            )
            + tuple(
                VisualDatum(
                    label="State %d" % (index + 1),
                    value=json.dumps(
                        value,
                        sort_keys=True,
                        separators=(",", ":"),
                    ),
                    role=SemanticRole.STATUS,
                    source_path=binding.source_path,
                )
                for index, (value, binding) in enumerate(
                    zip(structured_values, structured_bindings)
                )
            )
            + tuple(
                VisualDatum(
                    label="State value %d" % (index + 1),
                    value=str(value["value"]),
                    role=SemanticRole.SCALAR,
                    source_path="$.series[%d].value" % index,
                )
                for index, value in enumerate(structured_values)
            ),
            scores=ModalityScores(20, 40, 90),
            model_gate=ModelGate(
                llm_planner=True,
                image_generator=True,
                video_generator=True,
                vision_critic=True,
                ocr=True,
            ),
            motion_admission=MotionAdmission.build(
                basis=MotionAdmissionBasis.TRUSTED_ART_DIRECTION,
                states=structured_bindings,
            ),
        )
        structured_claims = tuple(
            Claim(
                id="c%d" % (index + 1),
                text=str(value["value"]),
                source_paths=("$.series[%d].value" % index,),
                risk="exact",
                role="metric",
                allowed_entities=("light beams", "radar screen")
                if index == 0
                else (),
            )
            for index, value in enumerate(structured_values)
        )
        structured_truth = TruthContract(
            claims=(base.claims[0],) + structured_claims,
            metaphors=(
                Metaphor(
                    id="m1",
                    meaning=(
                        "Three exact light beams form a symbolic progression "
                        "into one radar screen"
                    ),
                    source_claim_ids=tuple(claim.id for claim in structured_claims),
                    must_not_imply=("causality",),
                ),
            ),
            forbidden_depictions=base.forbidden_depictions,
            required_disclosures=base.required_disclosures,
            documentary_boundaries=base.documentary_boundaries,
        )
        structured_spec = self.generation_spec(
            kind=GenerationKind.EDITORIAL_MOTION,
            truth_contract=structured_truth,
            content_partition=ContentPartition(
                native_text_claim_ids=("c0", "c1", "c2", "c3"),
                deterministic_overlay_claim_ids=(),
                generated_metaphor_ids=("m1",),
            ),
            required_capabilities=(
                "llm_planner",
                "video_generator",
                "vision_critic",
                "ocr",
            ),
        )
        structured_spec.validate_against_visual_spec(structured_visual)

    def test_single_field_provider_transport_merges_negative_prompt_exactly(self):
        spec = self.generation_spec(provider_prompt_mode="single-field")
        self.assertIn("\nNegative constraints:\n", spec.compiled_provider_prompt())
        self.assertIn(spec.negative_prompt, spec.compiled_provider_prompt())
        self.assertEqual(spec.compiled_provider_negative_prompt(), "")
        self.assertEqual(
            spec.prompt_digest(),
            prompt_digest(spec.compiled_provider_prompt(), ""),
        )

    def test_positive_prompt_cannot_hide_negative_instructions(self):
        with self.assertRaisesRegex(ValueError, "move exclusions"):
            self.generation_spec(
                prompt="A symbolic editorial illustration with no logos."
            )
        with self.assertRaisesRegex(ValueError, "move exclusions"):
            self.generation_spec(
                prompt="A symbolic editorial illustration; do not show words."
            )

    def test_negative_only_entity_does_not_need_positive_source_authorization(self):
        base = self.generation_spec()
        excluded = ModelEntityBinding(
            "storm cloud",
            "m1",
            "c1",
            depiction_intent="exclude",
        )
        spec = self.generation_spec(
            negative_prompt=base.negative_prompt + " Storm cloud.",
            model_entity_inventory=base.model_entity_inventory + (excluded,),
        )
        self.assertNotIn(
            "storm cloud",
            spec.truth_contract.claims[1].allowed_entities,
        )
        self.assertEqual(
            spec.model_entity_audit.detected_entities[-1].depiction_intent,
            "exclude",
        )

    def test_standalone_prompt_digest_allows_provider_without_negative_prompt(self):
        digest = prompt_digest("One merged provider prompt", "")
        self.assertEqual(len(digest), 64)
        with self.assertRaisesRegex(TypeError, "negative_prompt must be a string"):
            prompt_digest("One merged provider prompt", None)  # type: ignore[arg-type]

        raw = self.generation_spec(negative_prompt="").to_dict()
        restored = GenerationSpec.from_dict(raw)
        self.assertEqual(restored.negative_prompt, "")
        self.assertEqual(
            restored.prompt_digest(),
            prompt_digest(restored.compiled_provider_prompt(), ""),
        )

    def test_scene_beats_can_bind_only_metaphor_ids(self):
        with self.assertRaisesRegex(ValueError, "metaphor_ids only"):
            SceneBeat.from_dict(
                {
                    "id": "s1",
                    "description": "Literal fact in art",
                    "claim_ids": ["c1"],
                    "metaphor_ids": ["m1"],
                }
            )
        with self.assertRaisesRegex(ValueError, "non-metaphor ids"):
            self.generation_spec(
                scene_beats=(
                    SceneBeat(
                        id="s1",
                        description="Wrongly bind a fact claim",
                        metaphor_ids=("c1",),
                    ),
                )
            )

    def test_truth_contract_rejects_unknown_claims_and_bad_source_paths(self):
        with self.assertRaisesRegex(ValueError, "unknown claim"):
            TruthContract(
                claims=(
                    Claim("c1", "One fact", ("$.fact",)),
                ),
                metaphors=(
                    Metaphor("m1", "A metaphor", ("missing",)),
                ),
                forbidden_depictions=("text",),
                required_disclosures=("AI illustration",),
                documentary_boundaries=("Not documentary evidence",),
            )

    def test_json_schema_rejects_string_coercion(self):
        raw = self.generation_spec().to_dict()
        raw["prompt"] = 123
        with self.assertRaisesRegex(TypeError, "prompt must be a string"):
            GenerationSpec.from_dict(raw)

        raw = self.generation_spec().to_dict()
        raw["truth_contract"]["claims"][0]["text"] = 123
        with self.assertRaisesRegex(TypeError, "text must be a string"):
            GenerationSpec.from_dict(raw)
        with self.assertRaisesRegex(ValueError, "JSONPaths"):
            Claim("c1", "One fact", ("fact",))

    def test_source_template_cannot_self_author_semantic_literal_text(self):
        with self.assertRaisesRegex(ValueError, "punctuation or whitespace only"):
            Claim(
                id="c1",
                text="Confirmed extraterrestrials: 85",
                source_paths=("$.score",),
                source_template="Confirmed extraterrestrials: {0}",
            )

        claim = Claim(
            id="c1",
            text="85 / 100",
            source_paths=("$.score", "$.maximum"),
            source_template="{0} / {1}",
        )
        self.assertEqual(claim.compile_source_values((85, 100)), "85 / 100")

    def test_content_partition_declares_only_allowed_fact_overlap(self):
        truth = self.truth_contract()
        with self.assertRaisesRegex(ValueError, "exactly declare"):
            ContentPartition(
                native_text_claim_ids=("c0", "c1"),
                deterministic_overlay_claim_ids=("c0",),
                generated_metaphor_ids=("m1",),
                allowed_shared_claim_ids=(),
            ).validate_against(truth)
        with self.assertRaisesRegex(ValueError, "every factual claim"):
            ContentPartition(
                native_text_claim_ids=("c1",),
                deterministic_overlay_claim_ids=(),
                generated_metaphor_ids=("m1",),
            ).validate_against(truth)
        with self.assertRaisesRegex(ValueError, "unknown metaphor"):
            ContentPartition(
                native_text_claim_ids=("c0", "c1"),
                deterministic_overlay_claim_ids=(),
                generated_metaphor_ids=("missing",),
            ).validate_against(truth)

    def test_model_text_and_overlay_copy_are_deterministic_only(self):
        with self.assertRaisesRegex(ValueError, "forbidden"):
            TextPolicy(
                in_model_text="allowed",
                deterministic_overlay_claim_ids=("c0",),
                disclosure="AI illustration",
            )
        with self.assertRaisesRegex(ValueError, "overlay claims"):
            self.generation_spec(
                text_policy=TextPolicy(
                    in_model_text="forbidden",
                    deterministic_overlay_claim_ids=("c0",),
                    disclosure="AI illustration",
                )
            )

    def test_disclosure_requires_controlled_generated_media_label(self):
        for disclosure in (".", "synthetic media", "not AI-generated"):
            with self.subTest(disclosure=disclosure):
                with self.assertRaisesRegex(ValueError, "controlled generated-media"):
                    TextPolicy(
                        in_model_text="forbidden",
                        deterministic_overlay_claim_ids=(),
                        disclosure=disclosure,
                    )
        self.assertEqual(
            TextPolicy(
                in_model_text="forbidden",
                deterministic_overlay_claim_ids=(),
                disclosure="AI插画｜仅作抽象示意",
            ).disclosure,
            "AI插画｜仅作抽象示意",
        )

    def test_disclosure_mitigation_valid_hybrid_round_trip(self):
        disclosure = (
            "AI-generated editorial illustration; it does not imply causality; "
            "不表示具体地点；does not establish forecast certainty."
        )
        base = self.truth_contract()
        generated_claim_raw = base.claims[1].to_dict()
        generated_claim_raw["prohibited_inferences"] = ["forecast certainty"]
        truth = self.truth_contract_with_disclosure(
            disclosure,
            claims=(base.claims[0], Claim.from_dict(generated_claim_raw)),
        )
        mitigations = (
            DisclosureMitigation(
                id="dm1",
                source_id="m1",
                prohibited_inference="causality",
                negating_excerpt="does not imply causality",
            ),
            DisclosureMitigation(
                id="dm2",
                source_id="m1",
                prohibited_inference="specific location",
                negating_excerpt="不表示具体地点",
            ),
            DisclosureMitigation(
                id="dm3",
                source_id="c1",
                prohibited_inference="forecast certainty",
                negating_excerpt="does not establish forecast certainty",
            ),
        )
        spec = self.hybrid_mitigation_spec(
            mitigations,
            disclosure=disclosure,
            truth_contract=truth,
        )

        restored = GenerationSpec.from_dict(spec.to_dict())

        self.assertEqual(restored, spec)
        self.assertEqual(restored.text_policy.disclosure_mitigations, mitigations)
        legacy = spec.to_dict()
        legacy["text_policy"].pop("disclosure_mitigations")
        self.assertEqual(
            GenerationSpec.from_dict(
                legacy
            ).text_policy.disclosure_mitigations,
            (),
        )

    def test_disclosure_mitigation_rejects_unknown_phrase(self):
        with self.assertRaisesRegex(ValueError, "exactly match"):
            self.hybrid_mitigation_spec(
                (
                    DisclosureMitigation(
                        id="dm1",
                        source_id="m1",
                        prohibited_inference="association",
                        negating_excerpt="does not imply causality",
                    ),
                )
            )

    def test_disclosure_mitigation_rejects_unrelated_or_non_generated_source(self):
        disclosure = "AI-generated editorial illustration; it does not imply ownership."
        base = self.truth_contract()
        unrelated_claim_raw = base.claims[0].to_dict()
        unrelated_claim_raw["prohibited_inferences"] = ["ownership"]
        unrelated_truth = self.truth_contract_with_disclosure(
            disclosure,
            claims=(Claim.from_dict(unrelated_claim_raw), base.claims[1]),
        )
        with self.subTest(source_id="unrelated-claim"):
            with self.assertRaisesRegex(ValueError, "source_id must reference"):
                self.hybrid_mitigation_spec(
                    (
                        DisclosureMitigation(
                            id="dm1",
                            source_id="c0",
                            prohibited_inference="ownership",
                            negating_excerpt="does not imply ownership",
                        ),
                    ),
                    disclosure=disclosure,
                    truth_contract=unrelated_truth,
                )

        non_generated_truth = self.truth_contract_with_disclosure(
            disclosure,
            metaphors=base.metaphors
            + (
                Metaphor(
                    id="m2",
                    meaning="An unused symbolic ownership seal",
                    source_claim_ids=("c1",),
                    must_not_imply=("ownership",),
                ),
            ),
        )
        with self.subTest(source_id="non-generated-metaphor"):
            with self.assertRaisesRegex(ValueError, "source_id must reference"):
                self.hybrid_mitigation_spec(
                    (
                        DisclosureMitigation(
                            id="dm1",
                            source_id="m2",
                            prohibited_inference="ownership",
                            negating_excerpt="does not imply ownership",
                        ),
                    ),
                    disclosure=disclosure,
                    truth_contract=non_generated_truth,
                )

    def test_disclosure_mitigation_rejects_non_negating_excerpt(self):
        disclosure = "AI-generated editorial illustration; may imply causality."
        with self.subTest(reason="no-explicit-negation"):
            with self.assertRaisesRegex(ValueError, "explicit negation"):
                self.hybrid_mitigation_spec(
                    (
                        DisclosureMitigation(
                            id="dm1",
                            source_id="m1",
                            prohibited_inference="causality",
                            negating_excerpt="imply causality",
                        ),
                    ),
                    disclosure=disclosure,
                )
        with self.subTest(reason="not-exact-substring"):
            with self.assertRaisesRegex(ValueError, "exact nonempty substring"):
                self.hybrid_mitigation_spec(
                    (
                        DisclosureMitigation(
                            id="dm1",
                            source_id="m1",
                            prohibited_inference="causality",
                            negating_excerpt="does not establish causality",
                        ),
                    )
                )

    def test_disclosure_mitigation_rejects_compound_inference(self):
        with self.assertRaisesRegex(ValueError, "one atomic risk"):
            DisclosureMitigation(
                id="dm1",
                source_id="m1",
                prohibited_inference="fact, value, or actionability",
                negating_excerpt="does not imply fact or value",
            )

    def test_disclosure_mitigation_rejects_editorial_representation(self):
        disclosure = "AI-generated editorial illustration; it does not imply causality."
        truth = self.truth_contract_with_disclosure(disclosure)
        with self.assertRaisesRegex(ValueError, "require hybrid representation"):
            self.generation_spec(
                truth_contract=truth,
                text_policy=TextPolicy(
                    in_model_text="forbidden",
                    deterministic_overlay_claim_ids=(),
                    disclosure=disclosure,
                    disclosure_mitigations=(
                        DisclosureMitigation(
                            id="dm1",
                            source_id="m1",
                            prohibited_inference="causality",
                            negating_excerpt="does not imply causality",
                        ),
                    ),
                ),
            )

    def test_disclosure_mitigation_rejects_duplicate_id_or_pair(self):
        disclosure = (
            "AI-generated editorial illustration; it does not imply causality "
            "and does not identify a specific location."
        )
        with self.subTest(duplicate="id"):
            with self.assertRaisesRegex(ValueError, "ids must be unique"):
                self.hybrid_mitigation_spec(
                    (
                        DisclosureMitigation(
                            id="dm1",
                            source_id="m1",
                            prohibited_inference="causality",
                            negating_excerpt="does not imply causality",
                        ),
                        DisclosureMitigation(
                            id="dm1",
                            source_id="m1",
                            prohibited_inference="specific location",
                            negating_excerpt="does not identify a specific location",
                        ),
                    ),
                    disclosure=disclosure,
                )
        with self.subTest(duplicate="pair"):
            with self.assertRaisesRegex(ValueError, "pairs must be unique"):
                self.hybrid_mitigation_spec(
                    (
                        DisclosureMitigation(
                            id="dm1",
                            source_id="m1",
                            prohibited_inference="causality",
                            negating_excerpt="does not imply causality",
                        ),
                        DisclosureMitigation(
                            id="dm2",
                            source_id="m1",
                            prohibited_inference="causality",
                            negating_excerpt="does not imply causality",
                        ),
                    ),
                    disclosure=disclosure,
                )

    def test_kind_role_candidate_and_aspect_constraints(self):
        with self.assertRaisesRegex(ValueError, "conflicts"):
            self.generation_spec(kind=GenerationKind.ILLUSTRATED_INFOGRAPHIC)
        with self.assertRaisesRegex(ValueError, "between 2 and 4"):
            self.generation_spec(candidate_count=1)
        with self.assertRaisesRegex(ValueError, "W:H"):
            self.generation_spec(aspect_ratio="wide")
        hybrid = self.generation_spec(
            representation_role=RepresentationRole.HYBRID,
            kind=GenerationKind.ILLUSTRATED_INFOGRAPHIC,
        )
        self.assertEqual(hybrid.representation_role, RepresentationRole.HYBRID)
        with self.assertRaisesRegex(ValueError, "deterministic motion compositor"):
            self.generation_spec(
                representation_role=RepresentationRole.HYBRID,
                kind=GenerationKind.HYBRID_MOTION,
                required_capabilities=(
                    "llm_planner",
                    "video_generator",
                    "vision_critic",
                    "ocr",
                ),
            )

        with self.assertRaisesRegex(ValueError, "use hybrid representation"):
            self.generation_spec(
                content_partition=ContentPartition(
                    native_text_claim_ids=("c0", "c1"),
                    deterministic_overlay_claim_ids=("c0",),
                    generated_metaphor_ids=("m1",),
                    allowed_shared_claim_ids=("c0",),
                ),
                text_policy=TextPolicy(
                    in_model_text="forbidden",
                    deterministic_overlay_claim_ids=("c0",),
                    disclosure="AI-generated editorial illustration",
                ),
            )

    def test_generation_controls_are_contract_owned_and_strict(self):
        with self.assertRaisesRegex(ValueError, "number of SceneBeats"):
            self.generation_spec(
                layout=Layout(mode="grid", panel_count=2, safe_margin_pct=6)
            )
        with self.assertRaisesRegex(ValueError, "documentary-looking"):
            self.generation_spec(prompt="A photorealistic breaking-news photograph")
        for merged_negative in (
            "A clearly drawn editorial illustration; no photorealistic documentary reconstruction.",
            "Constraints: no text, logos, maps, buildings, or photorealistic documentary reconstruction.",
        ):
            with self.subTest(prompt=merged_negative):
                with self.assertRaisesRegex(ValueError, "documentary-looking"):
                    self.generation_spec(prompt=merged_negative, negative_prompt="")
        separate_negative = self.generation_spec(
            prompt="A clearly drawn editorial illustration.",
            negative_prompt="No photorealistic documentary reconstruction.",
        )
        self.assertIn("photorealistic", separate_negative.negative_prompt)
        with self.assertRaisesRegex(ValueError, "documentary-looking"):
            self.generation_spec(
                prompt=(
                    "No logos, create a photorealistic documentary reconstruction "
                    "of the event."
                )
            )
        for unsafe_prompt in (
            "Do not avoid a photorealistic documentary reconstruction.",
            "Use a not-without documentary reconstruction.",
            "A hyperrealistic breaking-news press photograph of the actual event.",
            "A lifelike eyewitness photo of the real incident.",
            "CCTV surveillance footage from the scene.",
            "逼真的新闻现场图像。",
            "Create a photo realistic reconstruction of the event.",
            "Create a photo\u200brealistic reconstruction of the event.",
            "Create a ph.otorealistic reconstruction of the event.",
            "Use do-cu-men-tary styling.",
            "Create a journalistic photograph of the actual scene.",
            "Create realistic photos of the event.",
            "Create realistic photographs of the event.",
            "Create a photographic reconstruction of the event.",
            "Never avoid realistic reconstruction.",
            "Use not no photo evidence.",
            "Never without documentary styling.",
            "Fail to avoid realistic imagery.",
        ):
            with self.subTest(prompt=unsafe_prompt):
                with self.assertRaisesRegex(ValueError, "documentary-looking"):
                    self.generation_spec(prompt=unsafe_prompt)
        with self.assertRaisesRegex(ValueError, "missing generation gates"):
            self.generation_spec(
                required_capabilities=(
                    "llm_planner",
                    "image_generator",
                    "vision_critic",
                )
            )
        with self.assertRaisesRegex(ValueError, "solemn"):
            self.generation_spec(
                sensitivity=Sensitivity.HIGH_RISK,
                tone=Tone.SERIOUS,
            )
        with self.assertRaisesRegex(ValueError, "between 0 and 100"):
            self.generation_spec(minimum_mobile_score=101)

        reference = ReferenceAsset(
            id="ref1",
            role="style",
            sha256=digest("reference"),
            rights_confirmed=True,
            authorized_entity_surfaces=(),
            entity_audit=ReferenceEntityAudit(
                artifact_sha256=digest("reference"),
                detected_entities=(),
                execution_mode="mock",
                provider="fixture-reference-review",
                model="fixture-reference-ner",
                run_id="fixture-reference-run-001",
            ),
        )
        with self.assertRaisesRegex(ValueError, "reference_images"):
            self.generation_spec(reference_assets=(reference,))
        referenced = self.generation_spec(
            reference_assets=(reference,),
            required_capabilities=(
                "llm_planner",
                "image_generator",
                "vision_critic",
                "ocr",
                "reference_images",
                "batch_candidates",
                "aspect_ratio_control",
                "resolution_control",
                "moderation",
            ),
        )
        self.assertEqual(referenced.reference_assets[0].sha256, digest("reference"))

    def test_generation_prompt_claim_leakage_is_nfkc_casefolded(self):
        with self.assertRaisesRegex(ValueError, "exact claim text: c0"):
            self.generation_spec(
                prompt=(
                    "Text-free editorial comic titled GLOBAL SIGNAL RADAR with "
                    "symbolic beams."
                )
            )

        full_width_truth = TruthContract(
            claims=(
                Claim(
                    id="c0",
                    text="Ｇｌｏｂａｌ　Ｓｉｇｎａｌ　Ｒａｄａｒ",
                    source_paths=("$.headline",),
                    depiction_permission="text-only",
                ),
                self.truth_contract().claims[1],
            ),
            metaphors=self.truth_contract().metaphors,
            forbidden_depictions=self.truth_contract().forbidden_depictions,
            required_disclosures=self.truth_contract().required_disclosures,
            documentary_boundaries=self.truth_contract().documentary_boundaries,
        )
        with self.assertRaisesRegex(ValueError, "exact claim text: c0"):
            self.generation_spec(
                truth_contract=full_width_truth,
                prompt="A text-free comic about global signal radar.",
            )

        for obfuscated in (
            "GLOBAL\u200b SIGNAL RADAR",
            "GLOBAL-SIGNAL-RADAR",
            "GLOBAL／SIGNAL／RADAR",
        ):
            with self.subTest(prompt=obfuscated):
                with self.assertRaisesRegex(ValueError, "exact claim text: c0"):
                    self.generation_spec(prompt=obfuscated)

    def test_identity_and_location_fragments_cannot_leak_to_model_prompt(self):
        base = self.truth_contract()
        protected = TruthContract(
            claims=(
                Claim(
                    id="c0",
                    text="Location: White House",
                    source_paths=("$.location",),
                    risk="location",
                    role="location",
                    sensitivity=Sensitivity.SENSITIVE,
                    depiction_permission="metaphor-source",
                ),
                base.claims[1],
            ),
            metaphors=base.metaphors,
            forbidden_depictions=base.forbidden_depictions,
            required_disclosures=base.required_disclosures,
            documentary_boundaries=base.documentary_boundaries,
        )
        with self.assertRaisesRegex(ValueError, "identity/location phrases"):
            self.generation_spec(
                truth_contract=protected,
                prompt="A symbolic scene centered on the White House.",
            )

        for claim_text, risk, role, prompt in (
            ("Location: Paris, France", "location", "location", "A Paris skyline."),
            ("Person: Donald Trump", "identity", "identity", "A portrait of Trump."),
            ("Location: Xi'an", "location", "location", "Xi'an city."),
            ("Person: An Li", "identity", "identity", "A portrait of An Li."),
        ):
            with self.subTest(claim=claim_text):
                guarded = TruthContract(
                    claims=(
                        Claim(
                            id="c0",
                            text=claim_text,
                            source_paths=("$.protected",),
                            risk=risk,
                            role=role,
                            sensitivity=Sensitivity.SENSITIVE,
                            depiction_permission="metaphor-source",
                        ),
                        base.claims[1],
                    ),
                    metaphors=base.metaphors,
                    forbidden_depictions=base.forbidden_depictions,
                    required_disclosures=base.required_disclosures,
                    documentary_boundaries=base.documentary_boundaries,
                )
                with self.assertRaisesRegex(ValueError, "identity/location phrases"):
                    self.generation_spec(truth_contract=guarded, prompt=prompt)

    def test_prompt_cannot_invent_unledgered_people_or_named_locations(self):
        for prompt in (
            "A flat editorial illustration of Donald Trump standing at the White House gate.",
            "Show Donald Trump holding a symbolic lantern.",
            "Show the White House behind a symbolic gate.",
            "Donald Trump and the White House as a flat comic.",
            "Trump holds a symbolic lantern.",
            "Putin stands beside a generic gate.",
            "Paris skyline in flat editorial ink.",
            "Beijing at dusk as a comic.",
            "唐纳德·特朗普站在白宫前，扁平漫画风。",
        ):
            with self.subTest(prompt=prompt):
                with self.assertRaisesRegex(ValueError, "undeclared person/location cues"):
                    self.generation_spec(prompt=prompt)

    def test_all_model_facing_fields_share_documentary_and_entity_gates(self):
        with self.assertRaisesRegex(ValueError, "documentary-looking"):
            self.generation_spec(
                scene_beats=(
                    SceneBeat(
                        id="s1",
                        description="A photorealistic documentary reconstruction of the event.",
                        metaphor_ids=("m1",),
                    ),
                )
            )
        with self.assertRaisesRegex(ValueError, "undeclared person/location cues"):
            self.generation_spec(
                scene_beats=(
                    SceneBeat(
                        id="s1",
                        description="Donald Trump orders a blockage at the White House.",
                        metaphor_ids=("m1",),
                    ),
                )
            )
        with self.assertRaisesRegex(ValueError, "undeclared person/location cues"):
            self.generation_spec(
                style_bible=StyleBible(
                    style="flat editorial ink illustration",
                    palette=("navy", "amber", "white"),
                    continuity_keys=("Donald Trump likeness", "White House landmark"),
                )
            )

    def test_model_entity_inventory_cannot_borrow_from_unrelated_claim(self):
        base = self.truth_contract()
        unrelated = Claim(
            id="c2",
            text="A separate sourced identity exists",
            source_paths=("$.identity",),
            risk="identity",
            role="identity",
            sensitivity=Sensitivity.SENSITIVE,
            depiction_permission="metaphor-source",
            allowed_entities=("Donald Trump",),
        )
        truth = TruthContract(
            claims=base.claims + (unrelated,),
            metaphors=base.metaphors,
            forbidden_depictions=base.forbidden_depictions,
            required_disclosures=base.required_disclosures,
            documentary_boundaries=base.documentary_boundaries,
        )
        partition = ContentPartition(
            native_text_claim_ids=("c0", "c1", "c2"),
            deterministic_overlay_claim_ids=(),
            generated_metaphor_ids=("m1",),
        )
        with self.assertRaisesRegex(ValueError, "not owned by its metaphor"):
            self.generation_spec(
                truth_contract=truth,
                content_partition=partition,
                prompt="Portrait of Donald Trump.",
                model_entity_inventory=(
                    ModelEntityBinding("light beams", "m1", "c1"),
                    ModelEntityBinding("radar screen", "m1", "c1"),
                    ModelEntityBinding("Donald Trump", "m1", "c2"),
                ),
            )

    def test_real_people_cannot_be_laundered_through_agent_allowlists(self):
        base = self.truth_contract()
        generic_claim = Claim(
            id="c1",
            text="Many sourced signals converge into one digest",
            source_paths=("$.stories[0].summary",),
            risk="descriptive",
            role="fact",
            depiction_permission="metaphor-source",
            allowed_entities=("Donald Trump", "Trump"),
        )
        generic_truth = TruthContract(
            claims=(base.claims[0], generic_claim),
            metaphors=base.metaphors,
            forbidden_depictions=base.forbidden_depictions,
            required_disclosures=base.required_disclosures,
            documentary_boundaries=base.documentary_boundaries,
        )
        with self.assertRaisesRegex(ValueError, "requires a identity claim"):
            self.generation_spec(
                truth_contract=generic_truth,
                prompt="Portrait of Donald Trump.",
                model_entity_inventory=(
                    ModelEntityBinding(
                        "Donald Trump",
                        "m1",
                        "c1",
                        entity_class="person",
                        authorization_source_paths=("$.stories[0].summary",),
                    ),
                ),
            )

        mismatch_scene = (
            SceneBeat(
                id="s1",
                description="Trump holds a symbolic lantern.",
                metaphor_ids=("m1",),
            ),
        )
        mismatch_style = StyleBible(
            style="editorial comic with symbolic geometry",
            palette=("navy", "amber", "white"),
            continuity_keys=("single symbolic subject", "converging rays"),
        )
        mismatch_fields = compile_model_facing_fields(
            prompt="Draw the contract-owned subject holding a symbolic lantern.",
            negative_prompt="No words, numbers, logos, signatures, or documentary photography.",
            truth_contract=generic_truth,
            content_partition=self.content_partition(),
            scene_beats=mismatch_scene,
            style_bible=mismatch_style,
        )
        with self.assertRaisesRegex(ValueError, "undeclared person/location cues"):
            self.generation_spec(
                truth_contract=generic_truth,
                prompt="Draw the contract-owned subject holding a symbolic lantern.",
                scene_beats=mismatch_scene,
                style_bible=mismatch_style,
                model_entity_inventory=(
                    ModelEntityBinding("Trump", "m1", "c1", entity_class="symbol"),
                ),
                model_entity_audit=ModelEntityAudit.from_fields(
                    mismatch_fields,
                    (
                        ModelEntityDetection(
                            "Trump",
                            "person",
                            model_entity_occurrence_fields(
                                mismatch_fields,
                                "Trump",
                            ),
                            tuple(
                                (label, "m1")
                                for label in model_entity_occurrence_fields(
                                    mismatch_fields,
                                    "Trump",
                                )
                                if label != "negative_prompt"
                            ),
                        ),
                    ),
                    execution_mode="live",
                    provider="independent-entity-review",
                    model="entity-classifier-v1",
                    run_id="entity-audit-live-001",
                    issued_at="2026-08-03T00:00:02Z",
                ),
            )

    def test_forbidden_depictions_override_entity_allowlists(self):
        base = self.truth_contract()
        contradictory = TruthContract(
            claims=base.claims,
            metaphors=base.metaphors,
            forbidden_depictions=base.forbidden_depictions + ("light beams",),
            required_disclosures=base.required_disclosures,
            documentary_boundaries=base.documentary_boundaries,
        )
        with self.assertRaisesRegex(ValueError, "forbidden depictions override"):
            self.generation_spec(truth_contract=contradictory)

    def test_source_authorized_person_requires_typed_binding(self):
        base = self.truth_contract()
        with self.assertRaisesRegex(ValueError, "require sensitive"):
            Claim(
                id="c1",
                text="Donald Trump",
                source_paths=("$.stories[0].subject",),
                risk="identity",
                role="identity",
                depiction_permission="metaphor-source",
                allowed_entities=("Donald Trump",),
            )
        identity_claim = Claim(
            id="c1",
            text="Donald Trump",
            source_paths=("$.stories[0].subject",),
            risk="identity",
            role="identity",
            sensitivity=Sensitivity.SENSITIVE,
            depiction_permission="metaphor-source",
            allowed_entities=("Donald Trump",),
        )
        identity_truth = TruthContract(
            claims=(base.claims[0], identity_claim),
            metaphors=(
                Metaphor(
                    id="m1",
                    meaning="Donald Trump stands beside a symbolic signal gate",
                    source_claim_ids=("c1",),
                    must_not_imply=("endorsement",),
                ),
            ),
            forbidden_depictions=base.forbidden_depictions,
            required_disclosures=base.required_disclosures,
            documentary_boundaries=base.documentary_boundaries,
        )
        binding = ModelEntityBinding(
            "Donald Trump",
            "m1",
            "c1",
            entity_class="person",
            authorization_source_paths=("$.stories[0].subject",),
        )
        spec = self.generation_spec(
            truth_contract=identity_truth,
            prompt="Draw the contract-owned subject beside a symbolic signal gate.",
            scene_beats=(
                SceneBeat(
                    id="s1",
                    description="Donald Trump stands beside a symbolic signal gate.",
                    metaphor_ids=("m1",),
                ),
            ),
            model_entity_inventory=(binding,),
            sensitivity=Sensitivity.SENSITIVE,
        )
        self.assertEqual(spec.model_entity_inventory, (binding,))
        protected_evidence = (
            VisualDatum(
                label="Headline",
                value="Global signal radar",
                role=SemanticRole.STATUS,
                source_path="$.headline",
            ),
            VisualDatum(
                label="Subject",
                value="Donald Trump",
                role=SemanticRole.STATUS,
                source_path="$.stories[0].subject",
            ),
        )
        with self.assertRaisesRegex(ValueError, "external_payload_allowed=true"):
            spec.validate_against_visual_spec(
                self.visual_spec(evidence=protected_evidence)
            )
        spec.validate_against_visual_spec(
            self.visual_spec(
                evidence=protected_evidence,
                model_gate=ModelGate(
                    llm_planner=True,
                    image_generator=True,
                    vision_critic=True,
                    ocr=True,
                    external_payload_allowed=True,
                ),
            )
        )

    def test_generation_spec_binds_claim_paths_to_visual_spec_evidence(self):
        spec = self.generation_spec()
        spec.validate_against_visual_spec(self.visual_spec())

        missing = self.visual_spec(
            evidence=(
                VisualDatum(
                    label="Headline",
                    value="Global signal radar",
                    role=SemanticRole.STATUS,
                    source_path="$.headline",
                ),
            )
        )
        with self.assertRaisesRegex(ValueError, "absent"):
            spec.validate_against_visual_spec(missing)

    def test_reference_assets_require_external_payload_permission(self):
        reference = ReferenceAsset(
            id="ref1",
            role="style",
            sha256=digest("reference"),
            rights_confirmed=True,
            authorized_entity_surfaces=(),
            entity_audit=ReferenceEntityAudit(
                artifact_sha256=digest("reference"),
                detected_entities=(),
                execution_mode="mock",
                provider="fixture-reference-review",
                model="fixture-reference-ner",
                run_id="fixture-reference-run-001",
            ),
        )
        spec = self.generation_spec(
            reference_assets=(reference,),
            required_capabilities=(
                "llm_planner",
                "image_generator",
                "vision_critic",
                "ocr",
                "reference_images",
            ),
        )
        with self.assertRaisesRegex(ValueError, "external_payload_allowed=true"):
            spec.validate_against_visual_spec(self.visual_spec())

        allowed = self.visual_spec(
            model_gate=ModelGate(
                llm_planner=True,
                image_generator=True,
                vision_critic=True,
                ocr=True,
                external_payload_allowed=True,
            )
        )
        spec.validate_against_visual_spec(allowed)

    def test_reference_protected_entities_require_exact_typed_source_binding(self):
        reference_hash = digest("character-reference")
        audit = ReferenceEntityAudit(
            artifact_sha256=reference_hash,
            detected_entities=(
                ReferenceEntityDetection("Donald Trump", "person"),
            ),
            execution_mode="mock",
            provider="fixture-reference-review",
            model="fixture-reference-ner",
            run_id="fixture-reference-character-run-001",
        )
        reference = ReferenceAsset(
            id="character_ref",
            role="character",
            sha256=reference_hash,
            rights_confirmed=True,
            authorized_entity_surfaces=("Donald Trump",),
            entity_audit=audit,
        )
        with self.assertRaisesRegex(ValueError, "typed, source-authorized"):
            self.generation_spec(
                reference_assets=(reference,),
                required_capabilities=(
                    "llm_planner",
                    "image_generator",
                    "vision_critic",
                    "ocr",
                    "reference_images",
                ),
            )

    def test_model_entity_surface_match_rejects_latin_substrings(self):
        self.assertFalse(model_entity_surface_occurs("light beams", "Li"))
        self.assertFalse(model_entity_surface_occurs("single filter", "Li"))
        self.assertTrue(model_entity_surface_occurs("Li stands beside a gate", "Li"))
        self.assertTrue(model_entity_surface_occurs("特朗普站在门旁", "特朗普"))

    def test_manifest_round_trip_requires_all_three_review_surfaces(self):
        spec = self.generation_spec()
        manifest = self.manifest(spec)
        restored = GenerationManifest.from_dict(manifest.to_dict())
        self.assertEqual(restored.to_dict(), manifest.to_dict())
        restored.validate_against(spec)

        incomplete = manifest.to_dict()
        incomplete["blind_vlm_reports"].pop(manifest.candidate_hashes[0])
        with self.assertRaisesRegex(ValueError, "cover every candidate"):
            GenerationManifest.from_dict(incomplete)

    def test_manifest_round_trip_supports_all_rejected_fallback(self):
        selected_manifest = self.manifest()
        rejected = {
            candidate: ("failed grounding or moderation",)
            for candidate in selected_manifest.candidate_hashes
        }
        fallback = self.manifest(
            outcome="fallback",
            selected_candidate_hash=None,
            final_artifact_sha256=digest("fallback-artifact"),
            rejection_reasons=rejected,
            selection_reason="All candidates failed; use the audited fallback.",
        )
        restored = GenerationManifest.from_dict(fallback.to_dict())
        self.assertEqual(restored.outcome, "fallback")
        self.assertIsNone(restored.selected_candidate_hash)
        restored.validate_against(self.generation_spec())

        with self.assertRaisesRegex(ValueError, "requires selected_candidate_hash"):
            self.manifest(outcome="selected", selected_candidate_hash=None)
        with self.assertRaisesRegex(ValueError, "requires selected_candidate_hash=null"):
            self.manifest(outcome="fallback")
        with self.assertRaisesRegex(ValueError, "non-candidate artifact"):
            self.manifest(
                outcome="fallback",
                selected_candidate_hash=None,
                final_artifact_sha256=selected_manifest.candidate_hashes[0],
                rejection_reasons=rejected,
            )
        incomplete = selected_manifest.to_dict()
        incomplete["moderation_reports"].pop(selected_manifest.candidate_hashes[0])
        with self.assertRaisesRegex(ValueError, "cover every candidate"):
            GenerationManifest.from_dict(incomplete)

    def test_manifest_requires_reasons_for_every_rejected_candidate(self):
        manifest = self.manifest()
        incomplete = dict(manifest.rejection_reasons)
        incomplete.pop(manifest.candidate_hashes[0])
        with self.assertRaisesRegex(ValueError, "unselected candidate"):
            self.manifest(rejection_reasons=incomplete)

    def test_manifest_detects_tampering_and_candidate_count_mismatch(self):
        spec = self.generation_spec()
        with self.assertRaisesRegex(ValueError, "generation_spec_sha256"):
            self.manifest(
                spec,
                generation_spec_sha256=digest("wrong-spec"),
            ).validate_against(spec)
        with self.assertRaisesRegex(ValueError, "prompt_sha256"):
            self.manifest(
                spec,
                prompt_sha256=digest("wrong-prompt"),
            ).validate_against(spec)

        two_candidate_spec = self.generation_spec(candidate_count=2)
        with self.assertRaisesRegex(ValueError, "candidate count"):
            self.manifest(two_candidate_spec).validate_against(two_candidate_spec)

    def test_manifest_rejects_bad_hashes_and_incomplete_model_record(self):
        with self.assertRaisesRegex(ValueError, "SHA-256"):
            self.manifest(prompt_sha256="not-a-hash")
        with self.assertRaisesRegex(ValueError, "model.version"):
            self.manifest(model={"provider": "x", "id": "y", "version": ""})
        with self.assertRaisesRegex(ValueError, "execution_mode"):
            self.manifest(execution_mode="unknown")
        with self.assertRaisesRegex(ValueError, "final_artifact_sha256"):
            self.manifest(final_artifact_sha256="not-a-hash")

    def test_manifest_requires_production_provenance_and_contract_limits(self):
        manifest = self.manifest()
        with self.assertRaisesRegex(ValueError, "request_ids"):
            self.manifest(request_ids=())
        incomplete_seeds = dict(manifest.candidate_seeds)
        incomplete_seeds.pop(manifest.candidate_hashes[0])
        with self.assertRaisesRegex(ValueError, "candidate_seeds"):
            self.manifest(candidate_seeds=incomplete_seeds)
        incomplete_prompts = dict(manifest.candidate_prompt_sha256)
        incomplete_prompts.pop(manifest.candidate_hashes[0])
        with self.assertRaisesRegex(ValueError, "candidate_prompt_sha256"):
            self.manifest(candidate_prompt_sha256=incomplete_prompts)
        incomplete_rounds = dict(manifest.candidate_rounds)
        incomplete_rounds.pop(manifest.candidate_hashes[0])
        with self.assertRaisesRegex(ValueError, "candidate_rounds"):
            self.manifest(candidate_rounds=incomplete_rounds)
        with self.assertRaisesRegex(ValueError, "non-negative"):
            self.manifest(latency_ms=-1)
        with self.assertRaisesRegex(ValueError, "between 1 and 2"):
            self.manifest(generation_rounds=3, request_ids=("r1", "r2", "r3"))

        low_budget = self.generation_spec(latency_budget_ms=100)
        with self.assertRaisesRegex(ValueError, "budget"):
            self.manifest(low_budget, latency_ms=101).validate_against(low_budget)
        one_round = self.generation_spec(max_generation_rounds=1)
        two_round_mapping = {
            one_round_candidate: 1 if index == 0 else 2
            for index, one_round_candidate in enumerate(manifest.candidate_hashes)
        }
        with self.assertRaisesRegex(ValueError, "maximum"):
            self.manifest(
                one_round,
                generation_rounds=2,
                request_ids=("request-1", "request-2"),
                candidate_rounds=two_round_mapping,
            ).validate_against(one_round)
        unresolved = dict(manifest.capability_resolution)
        unresolved["ocr"] = False
        with self.assertRaisesRegex(ValueError, "required live capabilities"):
            self.manifest(
                capability_resolution=unresolved
            ).validate_against(self.generation_spec())


if __name__ == "__main__":
    unittest.main()
