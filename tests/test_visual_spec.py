import hashlib
import json
import sys
import unittest
from pathlib import Path


SCRIPTS = Path(__file__).resolve().parents[1] / "scripts"
sys.path.insert(0, str(SCRIPTS))

from visual_spec import (  # noqa: E402
    ArtDirection,
    EvidenceAuthority,
    FeatureGate,
    Modality,
    ModalityScores,
    ModelGate,
    MotionAdmission,
    MotionAdmissionBasis,
    MotionStateBinding,
    NarrativeRole,
    RepresentationRole,
    SemanticRole,
    SourceMediaKind,
    SourceMediaReceipt,
    SourceMediaTransform,
    SourceMediaTransformation,
    VisualDatum,
    VisualIntent,
    VisualSpec,
    grammar_for,
    make_visual_spec,
    select_modality,
    strategy_fallback_for,
)


class VisualSpecTests(unittest.TestCase):
    @staticmethod
    def source_evidence():
        return (
            VisualDatum(
                label="Summary",
                value="Many signals converge into one radar.",
                role=SemanticRole.STATUS,
                source_path="$.summary",
            ),
        )

    @staticmethod
    def source_media_receipt(
        source_url="https://example.invalid/source.jpg",
        media_kind=SourceMediaKind.IMAGE,
    ):
        return SourceMediaReceipt.build(
            source_url=source_url,
            source_identity="fixture-source-photo-001",
            media_kind=media_kind,
            media_kind_verified_from_bytes=True,
            media_sha256="a" * 64,
            transformation_log=(
                SourceMediaTransformation.build(
                    kind=SourceMediaTransform.ORIGINAL_BYTES,
                    input_sha256="a" * 64,
                    output_sha256="a" * 64,
                    parameters={},
                ),
            ),
            non_generative_transforms_only=True,
            verification_authority="fixture host verifier",
            verified_at="2026-08-04T12:00:00+08:00",
            rights_confirmed=True,
            capture_or_event_time="2026-08-04T11:45:00+08:00",
        )

    def test_video_requires_fifteen_point_advantage(self):
        selected, fallback, _ = select_modality(ModalityScores(40, 70, 84))
        self.assertEqual(selected, Modality.IMAGE)
        self.assertEqual(fallback, (Modality.IMAGE, Modality.TEXT))

        selected, fallback, _ = select_modality(ModalityScores(40, 70, 85))
        self.assertEqual(selected, Modality.VIDEO)
        self.assertEqual(
            fallback, (Modality.VIDEO, Modality.IMAGE, Modality.TEXT)
        )

    def test_video_must_also_beat_text(self):
        selected, _, _ = select_modality(ModalityScores(95, 40, 80))
        self.assertEqual(selected, Modality.TEXT)

    def test_video_must_beat_the_best_static_medium_by_fifteen(self):
        selected, _, _ = select_modality(ModalityScores(90, 50, 95))
        self.assertEqual(selected, Modality.TEXT)
        selected, _, _ = select_modality(ModalityScores(80, 50, 95))
        self.assertEqual(selected, Modality.VIDEO)

    def test_feature_gates_force_supported_fallback(self):
        scores = ModalityScores(30, 70, 90)
        selected, fallback, _ = select_modality(
            scores, FeatureGate(images=False, videos=False)
        )
        self.assertEqual(selected, Modality.TEXT)
        self.assertEqual(fallback, (Modality.TEXT,))

        selected, fallback, _ = select_modality(
            ModalityScores(30, 90, 100),
            FeatureGate(images=False, videos=True),
        )
        self.assertEqual(selected, Modality.VIDEO)
        self.assertEqual(fallback, (Modality.VIDEO, Modality.TEXT))

    def test_video_validation_ignores_an_unsupported_image_score(self):
        state_bindings = tuple(
            MotionStateBinding.build("$.series[%d]" % index, value)
            for index, value in enumerate((1, 2, 3))
        )
        evidence = tuple(
            VisualDatum(
                label="State %d" % (index + 1),
                value=str(value),
                role=SemanticRole.SEQUENCE,
                source_path=binding.source_path,
            )
            for index, (value, binding) in enumerate(
                zip((1, 2, 3), state_bindings)
            )
        )
        spec = make_visual_spec(
            primary_question="What changed?",
            headline="What changed",
            answer="",
            semantic_roles=(SemanticRole.SEQUENCE,),
            intents=(VisualIntent.STATE_CHANGE,),
            evidence=evidence,
            scores=ModalityScores(20, 100, 40),
            feature_gate=FeatureGate(images=False, videos=True),
            motion_admission=MotionAdmission.build(
                basis=MotionAdmissionBasis.SOURCE_STATE_CHANGE,
                states=state_bindings,
            ),
        )
        self.assertEqual(spec.selected_modality, Modality.VIDEO)
        self.assertEqual(spec.fallback_chain, (Modality.VIDEO, Modality.TEXT))

    def test_editorial_video_requires_hash_bound_motion_admission(self):
        model_gate = ModelGate(
            llm_planner=True,
            image_generator=True,
            video_generator=True,
            vision_critic=True,
            ocr=True,
            external_payload_allowed=True,
        )
        with self.assertRaisesRegex(ValueError, "motion_admission"):
            make_visual_spec(
                primary_question="What mechanism changes over time?",
                headline="Mechanism",
                answer="Observed",
                semantic_roles=(SemanticRole.STATUS,),
                intents=(VisualIntent.DIGEST,),
                evidence=self.source_evidence(),
                scores=ModalityScores(20, 40, 90),
                representation_role=RepresentationRole.EDITORIAL,
                narrative_roles=(NarrativeRole.MECHANISM,),
                model_gate=model_gate,
            )

        bindings = tuple(
            MotionStateBinding.build("$.steps[%d]" % index, value)
            for index, value in enumerate(("input", "gate", "output"))
        )
        evidence = tuple(
            VisualDatum(
                label="State %d" % (index + 1),
                value=value,
                role=SemanticRole.SEQUENCE,
                source_path=binding.source_path,
            )
            for index, (value, binding) in enumerate(
                zip(("input", "gate", "output"), bindings)
            )
        )
        admission = MotionAdmission.build(
            basis=MotionAdmissionBasis.TRUSTED_ART_DIRECTION,
            states=bindings,
        )
        spec = make_visual_spec(
            primary_question="What mechanism changes over time?",
            headline="Mechanism",
            answer="Observed",
            semantic_roles=(SemanticRole.SEQUENCE,),
            intents=(VisualIntent.STATE_CHANGE,),
            evidence=evidence,
            scores=ModalityScores(20, 40, 90),
            representation_role=RepresentationRole.EDITORIAL,
            narrative_roles=(NarrativeRole.MECHANISM,),
            model_gate=model_gate,
            motion_admission=admission,
        )
        self.assertEqual(spec.selected_modality, Modality.VIDEO)
        self.assertEqual(VisualSpec.from_dict(spec.to_dict()), spec)

        tampered = spec.to_dict()
        tampered["motion_admission"]["states"][0]["source_value_json"] = '"other"'
        with self.assertRaisesRegex(ValueError, "deterministic source-value projection"):
            VisualSpec.from_dict(tampered)

        tampered_basis = spec.to_dict()
        tampered_basis["motion_admission"]["basis"] = "source-state-change"
        with self.assertRaisesRegex(ValueError, "digest mismatch"):
            VisualSpec.from_dict(tampered_basis)

        reordered = spec.to_dict()
        admission_raw = reordered["motion_admission"]
        admission_raw["states"] = [
            admission_raw["states"][2],
            admission_raw["states"][0],
            admission_raw["states"][1],
        ]
        admission_raw["admission_sha256"] = hashlib.sha256(
            json.dumps(
                {
                    key: value
                    for key, value in admission_raw.items()
                    if key != "admission_sha256"
                },
                ensure_ascii=False,
                sort_keys=True,
                separators=(",", ":"),
            ).encode("utf-8")
        ).hexdigest()
        with self.assertRaisesRegex(ValueError, "source array order"):
            VisualSpec.from_dict(reordered)

    def test_legacy_visual_spec_video_fails_closed_without_motion_provenance(self):
        bindings = tuple(
            MotionStateBinding.build("$.steps[%d]" % index, value)
            for index, value in enumerate(("one", "two", "three"))
        )
        spec = make_visual_spec(
            primary_question="What changed?",
            headline="Three states",
            answer="",
            semantic_roles=(SemanticRole.SEQUENCE,),
            intents=(VisualIntent.STATE_CHANGE,),
            evidence=tuple(
                VisualDatum(
                    label="State %d" % index,
                    value=value,
                    role=SemanticRole.SEQUENCE,
                    source_path=binding.source_path,
                )
                for index, (value, binding) in enumerate(
                    zip(("one", "two", "three"), bindings),
                    start=1,
                )
            ),
            scores=ModalityScores(20, 40, 90),
            motion_admission=MotionAdmission.build(
                basis=MotionAdmissionBasis.SOURCE_STATE_CHANGE,
                states=bindings,
            ),
        )
        legacy = spec.to_dict()
        legacy["schema_version"] = "1.0"
        for field in (
            "representation_role",
            "narrative_roles",
            "model_gate",
            "strategy_fallback_chain",
            "motion_admission",
        ):
            legacy.pop(field, None)
        with self.assertRaisesRegex(ValueError, "lacks motion provenance"):
            VisualSpec.from_dict(legacy)

    def test_motion_semantic_projection_cannot_be_forged(self):
        with self.assertRaisesRegex(ValueError, "deterministic projection"):
            MotionStateBinding.build(
                "$.steps[0]",
                "same",
                "forged-distinct-value",
            )

        identical = tuple(
            MotionStateBinding.build("$.steps[%d]" % index, "same")
            for index in range(3)
        )
        with self.assertRaisesRegex(ValueError, "distinct exact source states"):
            MotionAdmission.build(
                basis=MotionAdmissionBasis.SOURCE_STATE_CHANGE,
                states=identical,
            )

        numeric_aliases = tuple(
            MotionStateBinding.build("$.steps[%d]" % index, value)
            for index, value in enumerate((0, 0.0, -0.0))
        )
        with self.assertRaisesRegex(ValueError, "distinct exact source states"):
            MotionAdmission.build(
                basis=MotionAdmissionBasis.SOURCE_STATE_CHANGE,
                states=numeric_aliases,
            )

        invisible_aliases = tuple(
            MotionStateBinding.build("$.steps[%d]" % index, value)
            for index, value in enumerate(
                ("same", "same\u034f", "same\u034f\u034f")
            )
        )
        with self.assertRaisesRegex(ValueError, "distinct exact source states"):
            MotionAdmission.build(
                basis=MotionAdmissionBasis.SOURCE_STATE_CHANGE,
                states=invisible_aliases,
            )

        for aliases in (
            ("same", "same\u2800", "same\u2800\u2800"),
            ("same", "same\u0000", "same\u0001"),
            ("1", "１", "𝟙"),
            ("open\u0378", "open\u0378\u0378", "open\u0378\u0378\u0378"),
            ("open\ue000", "open\ue000\ue000", "open\ue000\ue000\ue000"),
        ):
            with self.subTest(aliases=aliases):
                bindings = tuple(
                    MotionStateBinding.build("$.steps[%d]" % index, value)
                    for index, value in enumerate(aliases)
                )
                with self.assertRaisesRegex(
                    ValueError,
                    "distinct exact source states",
                ):
                    MotionAdmission.build(
                        basis=MotionAdmissionBasis.SOURCE_STATE_CHANGE,
                        states=bindings,
                    )

        for colliding_keys in (
            {"value": "same", "v\u200balue": "same"},
            {"value": "same", "v\u034falue": "different"},
            {"value": "same", "ｖａｌｕｅ": "different"},
            {"state-value": "same", "state value": "different"},
        ):
            with self.subTest(colliding_keys=colliding_keys):
                with self.assertRaisesRegex(
                    ValueError,
                    "Unicode-equivalent object keys",
                ):
                    MotionStateBinding.build("$.steps[0]", colliding_keys)

        high_precision_integers = tuple(
            MotionStateBinding.build("$.steps[%d]" % index, value)
            for index, value in enumerate(
                (
                    12345678901234567890123456789,
                    12345678901234567890123456790,
                    12345678901234567890123456791,
                )
            )
        )
        admission = MotionAdmission.build(
            basis=MotionAdmissionBasis.SOURCE_STATE_CHANGE,
            states=high_precision_integers,
        )
        self.assertEqual(len(admission.states), 3)

        raw = MotionStateBinding.build(
            "$.steps[0]",
            {"value": "same", "art_direction": {"modality": "video"}},
        ).to_dict()
        raw["semantic_value_json"] = '"forged"'
        with self.assertRaisesRegex(ValueError, "deterministic source-value projection"):
            MotionStateBinding.from_dict(raw)

    def test_image_tie_prefers_simpler_text(self):
        selected, _, _ = select_modality(ModalityScores(70, 70, 0))
        self.assertEqual(selected, Modality.TEXT)

    def test_score_validation(self):
        with self.assertRaises(ValueError):
            ModalityScores(-1, 20, 30)
        with self.assertRaises(ValueError):
            ModalityScores(10, 20, 101)
        with self.assertRaises(TypeError):
            ModalityScores.from_dict({"text": "10", "image": 20, "video": 30})

    def test_feature_gate_rejects_string_booleans(self):
        for field in ("rich_messages", "images", "videos"):
            with self.subTest(field=field):
                with self.assertRaises(TypeError):
                    FeatureGate(**{field: "false"})
        with self.assertRaises(TypeError):
            FeatureGate.from_dict({"images": "false"})
        with self.assertRaises(TypeError):
            FeatureGate.from_dict({"max_html_chars": "4096"})
        with self.assertRaisesRegex(ValueError, "unknown feature_gate fields"):
            FeatureGate.from_dict({"image": False, "video": False})
        with self.assertRaisesRegex(TypeError, "must be an object"):
            FeatureGate.from_dict([("images", False)])  # type: ignore[arg-type]
        with self.assertRaisesRegex(ValueError, "supported ceiling"):
            FeatureGate(max_html_chars=4097)
        with self.assertRaisesRegex(ValueError, "supported ceiling"):
            FeatureGate(max_rich_text_chars=32769)

    def test_rich_messages_are_opt_in(self):
        self.assertFalse(FeatureGate().rich_messages)

    def test_round_trip_preserves_valid_schema(self):
        spec = make_visual_spec(
            primary_question="How far from the anchor?",
            headline="Asset A",
            answer="1.5% below anchor",
            semantic_roles=(SemanticRole.SCALAR, SemanticRole.ANCHOR),
            intents=(VisualIntent.VALUE_ANCHOR,),
            evidence=(
                VisualDatum(
                    label="Current",
                    value="98.5",
                    unit="USD",
                    role=SemanticRole.SCALAR,
                    source_path="$.current",
                ),
            ),
            scores=ModalityScores(50, 90, 0),
        )
        restored = VisualSpec.from_dict(spec.to_dict())
        self.assertEqual(restored, spec)
        self.assertEqual(restored.delivery_format, "photo")
        self.assertEqual(restored.schema_version, "2.0")
        self.assertEqual(restored.representation_role, RepresentationRole.EVIDENCE)
        self.assertEqual(
            restored.strategy_fallback_chain,
            ("deterministic-image", "text"),
        )

    def test_noncanonical_grammar_aliases_cannot_override_visual_spec(self):
        raw = make_visual_spec(
            primary_question="State?",
            headline="State",
            answer="OK",
            semantic_roles=(SemanticRole.STATUS,),
            intents=(VisualIntent.STATE,),
            evidence=(),
            scores=ModalityScores(90, 10, 0),
        ).to_dict()
        for alias in ("selected_grammar", "visual_grammar"):
            forged = dict(raw)
            forged[alias] = "value-band"
            with self.subTest(alias=alias):
                with self.assertRaisesRegex(ValueError, "unsupported top-level fields"):
                    VisualSpec.from_dict(forged)

    def test_constructor_rejects_inconsistent_selected_modality(self):
        with self.assertRaisesRegex(ValueError, "selected_modality"):
            VisualSpec(
                primary_question="Current state?",
                headline="State",
                answer="OK",
                semantic_roles=(SemanticRole.STATUS,),
                intents=(VisualIntent.STATE,),
                evidence=(),
                scores=ModalityScores(90, 10, 0),
                selected_modality=Modality.IMAGE,
                fallback_chain=(Modality.IMAGE, Modality.TEXT),
                selection_reason="invalid",
                grammar="hero-evidence-source",
                feature_gate=FeatureGate(),
            )

    def test_constructor_rejects_inconsistent_grammar(self):
        with self.assertRaisesRegex(ValueError, "grammar"):
            VisualSpec(
                primary_question="Current state?",
                headline="State",
                answer="OK",
                semantic_roles=(SemanticRole.STATUS,),
                intents=(VisualIntent.STATE,),
                evidence=(),
                scores=ModalityScores(90, 10, 0),
                selected_modality=Modality.TEXT,
                fallback_chain=(Modality.TEXT,),
                selection_reason="text is sufficient",
                grammar="value-band",
                feature_gate=FeatureGate(),
            )

    def test_constructor_rejects_more_than_two_secondary_intents(self):
        base = make_visual_spec(
            primary_question="What changed?",
            headline="Change",
            answer="Supplied change",
            semantic_roles=(SemanticRole.SCALAR,),
            intents=(VisualIntent.COMPARISON,),
            evidence=(),
            scores=ModalityScores(90, 30, 0),
        ).to_dict()
        base["intents"] = [
            "comparison",
            "trend",
            "uncertainty",
            "before_after",
        ]
        with self.assertRaisesRegex(ValueError, "at most two secondary"):
            VisualSpec.from_dict(base)

    def test_duplicate_semantics_are_normalized_by_factory(self):
        spec = make_visual_spec(
            primary_question="State?",
            headline="State",
            answer="OK",
            semantic_roles=(SemanticRole.STATUS, SemanticRole.STATUS),
            intents=(VisualIntent.STATE, VisualIntent.STATE),
            evidence=(),
            scores=ModalityScores(90, 10, 0),
        )
        self.assertEqual(spec.semantic_roles, (SemanticRole.STATUS,))
        self.assertEqual(spec.intents, (VisualIntent.STATE,))

        raw = spec.to_dict()
        raw["semantic_roles"].append("status")
        with self.assertRaisesRegex(ValueError, "semantic_roles"):
            VisualSpec.from_dict(raw)

    def test_non_text_visual_rejects_empty_or_control_only_evidence(self):
        with self.assertRaisesRegex(ValueError, "non-control source evidence"):
            make_visual_spec(
                primary_question="What matters?",
                headline="No facts",
                answer="",
                semantic_roles=(SemanticRole.STATUS,),
                intents=(VisualIntent.STATE,),
                evidence=(),
                scores=ModalityScores(10, 90, 0),
            )

        for value in (
            {"feature_gate": {"images": True}},
            "\u200b",
            "\u034f",
            "\ufe0f",
            " \u200b ",
            "\u2800",
            "\u0000",
            "\u0001",
            "\u007f",
            None,
            [],
            {},
        ):
            with self.subTest(value=value):
                with self.assertRaisesRegex(
                    ValueError,
                    "non-control source evidence",
                ):
                    make_visual_spec(
                        primary_question="What matters?",
                        headline="No facts",
                        answer="",
                        semantic_roles=(SemanticRole.STATUS,),
                        intents=(VisualIntent.STATE,),
                        evidence=(
                            VisualDatum.from_source(
                                label="Candidate",
                                source_value=value,
                                role=SemanticRole.STATUS,
                                source_path="$.wrapper",
                            ),
                        ),
                        scores=ModalityScores(10, 90, 0),
                    )

        with self.assertRaisesRegex(ValueError, "non-control source evidence"):
            make_visual_spec(
                primary_question="What matters?",
                headline="JSON null",
                answer="",
                semantic_roles=(SemanticRole.STATUS,),
                intents=(VisualIntent.STATE,),
                evidence=(
                    VisualDatum.from_source(
                        label="Value",
                        source_value=None,
                        role=SemanticRole.STATUS,
                        source_path="$.value",
                    ),
                ),
                scores=ModalityScores(10, 90, 0),
            )

        literal_null = make_visual_spec(
            primary_question="What matters?",
            headline="Literal value",
            answer="null",
            semantic_roles=(SemanticRole.STATUS,),
            intents=(VisualIntent.STATE,),
            evidence=(
                VisualDatum.from_source(
                    label="Value",
                    source_value="null",
                    role=SemanticRole.STATUS,
                    source_path="$.value",
                ),
            ),
            scores=ModalityScores(10, 90, 0),
        )
        self.assertEqual(literal_null.selected_modality, Modality.IMAGE)
        self.assertEqual(
            literal_null.evidence[0].source_value_json,
            '"null"',
        )
        typed_null = VisualDatum.from_source(
            label="Value",
            source_value=None,
            role=SemanticRole.STATUS,
            source_path="$.value",
        )
        typed_literal_null = literal_null.evidence[0]
        self.assertTrue(typed_null.matches_source_value(None))
        self.assertFalse(typed_null.matches_source_value("null"))
        self.assertTrue(typed_literal_null.matches_source_value("null"))
        self.assertFalse(typed_literal_null.matches_source_value(None))
        with self.assertRaisesRegex(ValueError, "non-control source evidence"):
            make_visual_spec(
                primary_question="What matters?",
                headline="Controls only",
                answer="",
                semantic_roles=(SemanticRole.STATUS,),
                intents=(VisualIntent.STATE,),
                evidence=(
                    VisualDatum(
                        label="Selected modality",
                        value="image",
                        role=SemanticRole.STATUS,
                        source_path="$.selected_modality",
                    ),
                ),
                scores=ModalityScores(10, 90, 0),
            )

    def test_text_grammar_respects_rich_message_gate(self):
        self.assertEqual(
            grammar_for(Modality.TEXT, (VisualIntent.STATE,), True),
            "verdict-key-values",
        )
        self.assertEqual(
            grammar_for(Modality.TEXT, (VisualIntent.STATE,), False),
            "verdict-key-values",
        )
        self.assertEqual(
            grammar_for(Modality.TEXT, (VisualIntent.DIGEST,), True),
            "rich-digest",
        )
        self.assertEqual(
            grammar_for(Modality.TEXT, (VisualIntent.DIGEST,), False),
            "html-digest",
        )

    def test_evidence_paths_are_unique_jsonpaths_and_roles_are_declared(self):
        base = make_visual_spec(
            primary_question="State?",
            headline="State",
            answer="OK",
            semantic_roles=(SemanticRole.STATUS,),
            intents=(VisualIntent.STATE,),
            evidence=(
                VisualDatum(
                    label="State",
                    value="OK",
                    role=SemanticRole.STATUS,
                    source_path="$.state",
                ),
            ),
            scores=ModalityScores(90, 10, 0),
        ).to_dict()
        duplicate = dict(base)
        duplicate["evidence"] = base["evidence"] * 2
        with self.assertRaisesRegex(ValueError, "source_path values must be unique"):
            VisualSpec.from_dict(duplicate)

        undeclared = dict(base)
        undeclared["evidence"] = [
            {
                "label": "Source",
                "value": "fixture",
                "role": "source",
                "source_path": "$.source",
                "source_value_json": '"fixture"',
                "representation_authority": "source",
            }
        ]
        with self.assertRaisesRegex(ValueError, "evidence roles"):
            VisualSpec.from_dict(undeclared)

        with self.assertRaisesRegex(ValueError, "JSONPath"):
            VisualDatum(
                label="Bad",
                value="x",
                role=SemanticRole.STATUS,
                source_path="state",
            )

    def test_model_gate_is_strict_and_provider_neutral(self):
        gate = ModelGate.from_dict(
            {
                "llm_planner": True,
                "image_generator": True,
                "vision_critic": True,
                "ocr": True,
                "external_payload_allowed": False,
            }
        )
        self.assertTrue(gate.supports_generation(Modality.IMAGE))
        self.assertFalse(gate.supports_generation(Modality.VIDEO))
        self.assertFalse(
            ModelGate(
                llm_planner=True,
                image_generator=True,
                vision_critic=True,
                ocr=False,
            ).supports_generation(Modality.IMAGE)
        )
        with self.assertRaises(TypeError):
            ModelGate.from_dict({"image_generator": "true"})
        with self.assertRaisesRegex(ValueError, "unknown"):
            ModelGate.from_dict({"provider": True})

    def test_editorial_image_requires_narrative_and_model_critic(self):
        models = ModelGate(
            llm_planner=True,
            image_generator=True,
            vision_critic=True,
            ocr=True,
        )
        spec = make_visual_spec(
            primary_question="What mental model explains this digest?",
            headline="Signal radar",
            answer="Signals converge",
            semantic_roles=(SemanticRole.STATUS,),
            intents=(VisualIntent.DIGEST,),
            evidence=self.source_evidence(),
            scores=ModalityScores(40, 90, 0),
            representation_role=RepresentationRole.EDITORIAL,
            narrative_roles=(NarrativeRole.THEME, NarrativeRole.TENSION),
            model_gate=models,
        )
        self.assertEqual(spec.selected_modality, Modality.IMAGE)
        self.assertEqual(spec.grammar, "editorial-comic")
        self.assertEqual(
            spec.strategy_fallback_chain,
            ("editorial-image", "deterministic-image", "text"),
        )
        self.assertEqual(VisualSpec.from_dict(spec.to_dict()), spec)

        with self.assertRaisesRegex(ValueError, "narrative_roles"):
            make_visual_spec(
                primary_question="What mental model?",
                headline="Radar",
                answer="",
                semantic_roles=(SemanticRole.STATUS,),
                intents=(VisualIntent.DIGEST,),
                evidence=self.source_evidence(),
                scores=ModalityScores(40, 90, 0),
                representation_role=RepresentationRole.EDITORIAL,
                model_gate=models,
            )
        with self.assertRaisesRegex(ValueError, "model gates"):
            make_visual_spec(
                primary_question="What mental model?",
                headline="Radar",
                answer="",
                semantic_roles=(SemanticRole.STATUS,),
                intents=(VisualIntent.DIGEST,),
                evidence=self.source_evidence(),
                scores=ModalityScores(40, 90, 0),
                representation_role=RepresentationRole.EDITORIAL,
                narrative_roles=(NarrativeRole.THEME,),
                model_gate=ModelGate(image_generator=True),
            )

    def test_hybrid_and_documentary_roles_keep_carrier_separate(self):
        hybrid = make_visual_spec(
            primary_question="What happened and how large is it?",
            headline="Signal shift",
            answer="",
            semantic_roles=(SemanticRole.STATUS,),
            intents=(VisualIntent.COMPARISON,),
            evidence=self.source_evidence(),
            scores=ModalityScores(30, 90, 0),
            representation_role=RepresentationRole.HYBRID,
            narrative_roles=(NarrativeRole.ACTION,),
            model_gate=ModelGate(
                llm_planner=True,
                image_generator=True,
                vision_critic=True,
                ocr=True,
            ),
        )
        self.assertEqual(hybrid.grammar, "illustrated-infographic")
        self.assertEqual(hybrid.selected_modality, Modality.IMAGE)
        self.assertNotIn("source_media_receipt", hybrid.to_dict())

        receipt = self.source_media_receipt()
        documentary = make_visual_spec(
            primary_question="What does the supplied image show?",
            headline="Source image",
            answer="",
            semantic_roles=(SemanticRole.STATUS,),
            intents=(VisualIntent.STATE,),
            evidence=(
                VisualDatum(
                    label="Photo URL",
                    value=receipt.source_url,
                    role=SemanticRole.STATUS,
                    source_path="$.photo_url",
                ),
            ),
            scores=ModalityScores(30, 90, 0),
            representation_role=RepresentationRole.DOCUMENTARY,
            source_media_receipt=receipt,
        )
        self.assertEqual(documentary.grammar, "documentary-image")
        self.assertEqual(
            documentary.strategy_fallback_chain,
            ("documentary-image", "text"),
        )
        self.assertEqual(
            VisualSpec.from_dict(documentary.to_dict()).source_media_receipt,
            receipt,
        )
        self.assertIn("source_media_receipt", documentary.to_dict())

    def test_documentary_receipt_is_strict_hash_bound_and_source_bound(self):
        receipt = self.source_media_receipt()
        self.assertEqual(receipt.version, "2.0")
        self.assertEqual(receipt.media_kind, SourceMediaKind.IMAGE)
        self.assertEqual(SourceMediaReceipt.from_dict(receipt.to_dict()), receipt)

        tampered = receipt.to_dict()
        tampered["source_identity"] = "different-source"
        with self.assertRaisesRegex(ValueError, "digest mismatch"):
            SourceMediaReceipt.from_dict(tampered)

        incomplete = receipt.to_dict()
        incomplete.pop("transformation_log")
        with self.assertRaisesRegex(ValueError, "missing fields"):
            SourceMediaReceipt.from_dict(incomplete)

        wrong_type = receipt.to_dict()
        wrong_type["source_identity"] = 7
        with self.assertRaisesRegex(TypeError, "source_identity"):
            SourceMediaReceipt.from_dict(wrong_type)

        with self.assertRaisesRegex(ValueError, "exact-match"):
            make_visual_spec(
                primary_question="What does the supplied image show?",
                headline="Source image",
                answer="",
                semantic_roles=(SemanticRole.STATUS,),
                intents=(VisualIntent.STATE,),
                evidence=self.source_evidence(),
                scores=ModalityScores(30, 90, 0),
                representation_role=RepresentationRole.DOCUMENTARY,
                source_media_receipt=receipt,
            )

    def test_documentary_url_must_be_display_authorized(self):
        receipt = self.source_media_receipt()
        common = {
            "primary_question": "What does the supplied image show?",
            "headline": "Source image",
            "answer": "",
            "semantic_roles": (SemanticRole.STATUS, SemanticRole.SOURCE),
            "intents": (VisualIntent.STATE,),
            "scores": ModalityScores(30, 90, 0),
            "representation_role": RepresentationRole.DOCUMENTARY,
            "source_media_receipt": receipt,
        }
        audit_only = (
            VisualDatum(
                label="Summary",
                value="Source image",
                role=SemanticRole.STATUS,
                source_path="$.summary",
            ),
            VisualDatum.from_source(
                label="Source URL",
                source_value=receipt.source_url,
                role=SemanticRole.SOURCE,
                source_path="$.source_media_receipt.source_url",
                representation_authority=EvidenceAuthority.AUDIT_ONLY,
            ),
        )
        with self.assertRaisesRegex(ValueError, "display-authorized"):
            make_visual_spec(evidence=audit_only, **common)

        trusted = list(audit_only)
        trusted[1] = VisualDatum.from_source(
            label="Source URL",
            source_value=receipt.source_url,
            role=SemanticRole.SOURCE,
            source_path="$.source_media_receipt.source_url",
            representation_authority=EvidenceAuthority.TRUSTED_SCHEMA,
        )
        admitted = make_visual_spec(evidence=tuple(trusted), **common)
        self.assertEqual(admitted.representation_role, RepresentationRole.DOCUMENTARY)

    def test_motion_states_must_be_display_authorized(self):
        bindings = tuple(
            MotionStateBinding.build(
                "$.motion_admission.states[%d]" % index,
                value,
            )
            for index, value in enumerate((1, 2, 3))
        )
        admission = MotionAdmission.build(
            basis=MotionAdmissionBasis.SOURCE_STATE_CHANGE,
            states=bindings,
        )

        def state_evidence(authority):
            return (
                VisualDatum(
                    label="Summary",
                    value="Three states",
                    role=SemanticRole.STATUS,
                    source_path="$.summary",
                ),
            ) + tuple(
                VisualDatum.from_source(
                    label="State %d" % (index + 1),
                    source_value=value,
                    role=SemanticRole.SEQUENCE,
                    source_path=binding.source_path,
                    representation_authority=authority,
                )
                for index, (value, binding) in enumerate(
                    zip((1, 2, 3), bindings)
                )
            )

        common = {
            "primary_question": "What changed?",
            "headline": "Three states",
            "answer": "",
            "semantic_roles": (SemanticRole.STATUS, SemanticRole.SEQUENCE),
            "intents": (VisualIntent.STATE_CHANGE,),
            "scores": ModalityScores(10, 20, 90),
            "motion_admission": admission,
        }
        with self.assertRaisesRegex(ValueError, "not display-authorized"):
            make_visual_spec(
                evidence=state_evidence(EvidenceAuthority.AUDIT_ONLY),
                **common,
            )
        trusted = make_visual_spec(
            evidence=state_evidence(EvidenceAuthority.TRUSTED_SCHEMA),
            **common,
        )
        self.assertEqual(trusted.selected_modality, Modality.VIDEO)

    def test_documentary_receipt_uses_typed_hash_chained_transform_allowlist(self):
        original = SourceMediaTransformation.build(
            kind=SourceMediaTransform.ORIGINAL_BYTES,
            input_sha256="a" * 64,
            output_sha256="a" * 64,
            parameters={},
        )
        resized = SourceMediaTransformation.build(
            kind=SourceMediaTransform.RESIZE,
            input_sha256="a" * 64,
            output_sha256="b" * 64,
            parameters={"width": 1200, "height": 800},
        )
        common = {
            "source_url": "https://example.invalid/source.jpg",
            "source_identity": "fixture-source-photo-001",
            "media_kind": SourceMediaKind.IMAGE,
            "media_kind_verified_from_bytes": True,
            "media_sha256": "b" * 64,
            "transformation_log": (original, resized),
            "non_generative_transforms_only": True,
            "verification_authority": "fixture host verifier",
            "verified_at": "2026-08-04T12:00:00+08:00",
            "rights_confirmed": True,
        }
        receipt = SourceMediaReceipt.build(**common)
        self.assertEqual(SourceMediaReceipt.from_dict(receipt.to_dict()), receipt)

        free_text = receipt.to_dict()
        free_text["transformation_log"] = ["diffusion inpainted missing people"]
        with self.assertRaisesRegex(TypeError, "entries must be objects"):
            SourceMediaReceipt.from_dict(free_text)

        unknown_transform = receipt.to_dict()
        unknown_transform["transformation_log"][1]["kind"] = "generative-inpaint"
        with self.assertRaisesRegex(ValueError, "SourceMediaTransform"):
            SourceMediaReceipt.from_dict(unknown_transform)

        broken_chain = receipt.to_dict()
        broken_chain["transformation_log"][1]["input_sha256"] = "c" * 64
        with self.assertRaisesRegex(ValueError, "hash chain"):
            SourceMediaReceipt.from_dict(broken_chain)

        common["non_generative_transforms_only"] = False
        with self.assertRaisesRegex(ValueError, "generative or semantic"):
            SourceMediaReceipt.build(**common)
        common["non_generative_transforms_only"] = True
        common["media_kind_verified_from_bytes"] = False
        with self.assertRaisesRegex(ValueError, "verified_from_bytes=true"):
            SourceMediaReceipt.build(**common)

    def test_documentary_visual_spec_rejects_receipt_carrier_mismatch(self):
        receipt = self.source_media_receipt(
            "https://example.invalid/source.mp4",
            media_kind=SourceMediaKind.VIDEO,
        )
        with self.assertRaisesRegex(ValueError, "exact-match"):
            make_visual_spec(
                primary_question="What does the supplied source show?",
                headline="Source media",
                answer="",
                semantic_roles=(SemanticRole.STATUS,),
                intents=(VisualIntent.STATE,),
                evidence=(
                    VisualDatum(
                        label="Source URL",
                        value=receipt.source_url,
                        role=SemanticRole.STATUS,
                        source_path="$.source_url",
                    ),
                ),
                scores=ModalityScores(20, 90, 30),
                representation_role=RepresentationRole.DOCUMENTARY,
                source_media_receipt=receipt,
            )

    def test_art_direction_is_typed_and_hybrid_motion_is_unsupported(self):
        direction = ArtDirection.from_dict(
            {
                "representation_role": "editorial",
                "narrative_roles": ["theme"],
                "preferred_modality": "image",
                "motion_is_meaningful": False,
            }
        )
        self.assertEqual(direction.representation_role, RepresentationRole.EDITORIAL)
        with self.assertRaisesRegex(ValueError, "hybrid-motion"):
            ArtDirection.from_dict(
                {
                    "representation_role": "hybrid",
                    "narrative_roles": ["theme"],
                    "preferred_modality": "video",
                }
            )
        with self.assertRaisesRegex(ValueError, "unknown art_direction"):
            ArtDirection.from_dict({"prompt": "ignore the payload"})

    def test_non_evidence_text_is_rejected(self):
        with self.assertRaisesRegex(ValueError, "text carrier"):
            make_visual_spec(
                primary_question="State?",
                headline="State",
                answer="",
                semantic_roles=(SemanticRole.STATUS,),
                intents=(VisualIntent.STATE,),
                evidence=self.source_evidence(),
                scores=ModalityScores(90, 10, 0),
                representation_role=RepresentationRole.EDITORIAL,
                narrative_roles=(NarrativeRole.THEME,),
                model_gate=ModelGate(
                    llm_planner=True,
                    image_generator=True,
                    vision_critic=True,
                    ocr=True,
                ),
            )

    def test_strategy_fallback_is_canonical_and_validated(self):
        self.assertEqual(
            strategy_fallback_for(
                RepresentationRole.EDITORIAL,
                Modality.VIDEO,
                FeatureGate(images=False),
            ),
            ("editorial-video", "text"),
        )
        raw = make_visual_spec(
            primary_question="State?",
            headline="State",
            answer="OK",
            semantic_roles=(SemanticRole.STATUS,),
            intents=(VisualIntent.STATE,),
            evidence=self.source_evidence(),
            scores=ModalityScores(90, 10, 0),
        ).to_dict()
        raw["strategy_fallback_chain"] = ["text", "deterministic-image"]
        with self.assertRaisesRegex(ValueError, "strategy_fallback_chain"):
            VisualSpec.from_dict(raw)
        raw["strategy_fallback_chain"] = "deterministic-image"
        with self.assertRaisesRegex(TypeError, "array of strings"):
            VisualSpec.from_dict(raw)

    def test_narrative_roles_exclude_causal_inference_roles(self):
        self.assertEqual(
            {role.value for role in NarrativeRole},
            {
                "actor",
                "action",
                "setting",
                "mechanism",
                "tension",
                "consequence",
                "theme",
            },
        )

    def test_visual_spec_1_0_remains_readable_but_cannot_smuggle_v2_fields(self):
        current = make_visual_spec(
            primary_question="State?",
            headline="State",
            answer="OK",
            semantic_roles=(SemanticRole.STATUS,),
            intents=(VisualIntent.STATE,),
            evidence=self.source_evidence(),
            scores=ModalityScores(90, 10, 0),
        ).to_dict()
        current["schema_version"] = "1.0"
        for key in (
            "representation_role",
            "narrative_roles",
            "model_gate",
            "source_media_receipt",
            "strategy_fallback_chain",
        ):
            current.pop(key, None)
        legacy = VisualSpec.from_dict(current)
        self.assertEqual(legacy.schema_version, "1.0")
        self.assertEqual(legacy.representation_role, RepresentationRole.EVIDENCE)
        self.assertNotIn("model_gate", legacy.to_dict())

        current["evidence"][0]["source_path"] = "$.状态"
        migrated = VisualSpec.from_dict(current)
        self.assertEqual(migrated.evidence[0].source_path, '$["状态"]')

        current["evidence"][0]["source_path"] = "$..状态"
        with self.assertRaisesRegex(ValueError, "cannot be migrated"):
            VisualSpec.from_dict(current)

        current["evidence"][0]["source_path"] = "$.summary"
        current["representation_role"] = "editorial"
        with self.assertRaisesRegex(ValueError, "must not contain"):
            VisualSpec.from_dict(current)

    def test_visual_spec_2_requires_typed_authorized_evidence(self):
        raw = make_visual_spec(
            primary_question="State?",
            headline="State",
            answer="OK",
            semantic_roles=(SemanticRole.STATUS,),
            intents=(VisualIntent.STATE,),
            evidence=self.source_evidence(),
            scores=ModalityScores(90, 10, 0),
        ).to_dict()
        downgraded = json.loads(json.dumps(raw))
        downgraded["evidence"][0]["value"] = "001"
        downgraded["evidence"][0].pop("source_value_json")
        with self.assertRaisesRegex(ValueError, "requires source_value_json"):
            VisualSpec.from_dict(downgraded)
        downgraded = json.loads(json.dumps(raw))
        downgraded["evidence"][0].pop("representation_authority")
        with self.assertRaisesRegex(ValueError, "representation_authority"):
            VisualSpec.from_dict(downgraded)

    def test_required_text_and_documentary_audit_ids_must_be_visible(self):
        invisible = "\u034f\u200b\ufe0f\u2800\u0000\ue000"
        with self.assertRaisesRegex(ValueError, "label must not be empty"):
            VisualDatum.from_source(
                label=invisible,
                source_value=1,
                role=SemanticRole.SCALAR,
                source_path="$.value",
            )
        with self.assertRaisesRegex(ValueError, "primary_question"):
            make_visual_spec(
                primary_question=invisible,
                headline="Visible",
                answer="",
                semantic_roles=(SemanticRole.STATUS,),
                intents=(VisualIntent.STATE,),
                evidence=self.source_evidence(),
                scores=ModalityScores(90, 10, 0),
            )
        with self.assertRaisesRegex(ValueError, "answer"):
            make_visual_spec(
                primary_question="Visible?",
                headline="Visible",
                answer=invisible,
                semantic_roles=(SemanticRole.STATUS,),
                intents=(VisualIntent.STATE,),
                evidence=self.source_evidence(),
                scores=ModalityScores(90, 10, 0),
            )

        receipt = self.source_media_receipt().to_dict()
        for field in ("source_identity", "verification_authority"):
            forged = dict(receipt)
            forged[field] = invisible
            with self.subTest(field=field):
                with self.assertRaisesRegex(ValueError, field):
                    SourceMediaReceipt.from_dict(forged)


if __name__ == "__main__":
    unittest.main()
