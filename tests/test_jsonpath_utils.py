import sys
import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
SCRIPTS = ROOT / "scripts"
sys.path.insert(0, str(SCRIPTS))

from jsonpath_utils import (  # noqa: E402
    append_index,
    append_key,
    canonical_source_value,
    canonicalize_legacy_jsonpath,
    encode_jsonpath,
    is_canonical_jsonpath,
    jsonpath_ancestry_overlaps,
    parse_jsonpath,
    resolve_jsonpath,
)


class JsonPathUtilsTests(unittest.TestCase):
    def test_arbitrary_keys_have_one_unambiguous_round_trip(self):
        keys = (
            "safe_key",
            "with-hyphen",
            "fields.route",
            ".route",
            'quote"key',
            "back\\slash",
            "",
            "bracket]",
            "中文键",
            "0",
        )
        payload = {key: index for index, key in enumerate(keys)}
        paths = []
        for index, key in enumerate(keys):
            path = append_key("$", key)
            paths.append(path)
            self.assertEqual(parse_jsonpath(path), (key,))
            self.assertEqual(resolve_jsonpath(payload, path), index)
            self.assertTrue(is_canonical_jsonpath(path))
        self.assertEqual(len(paths), len(set(paths)))

    def test_nested_keys_and_indices_resolve_exactly(self):
        payload = {"stories": [{"summary.text": "one"}]}
        path = append_key(append_index(append_key("$", "stories"), 0), "summary.text")
        self.assertEqual(path, '$.stories[0]["summary.text"]')
        self.assertEqual(resolve_jsonpath(payload, path), "one")
        self.assertEqual(encode_jsonpath(parse_jsonpath(path)), path)

    def test_noncanonical_or_ambiguous_syntax_is_rejected(self):
        invalid = (
            "",
            "metadata.route",
            "$.metadata..route",
            "$.metadata.[route]",
            "$['route']",
            '$["safe_key"]',
            "$.stories[00]",
            "$.stories[-1]",
            '$["unterminated]",',
        )
        for path in invalid:
            with self.subTest(path=path):
                self.assertFalse(is_canonical_jsonpath(path))
                with self.assertRaises(ValueError):
                    parse_jsonpath(path)

    def test_visual_spec_legacy_paths_migrate_to_canonical_form(self):
        self.assertEqual(canonicalize_legacy_jsonpath("$.状态"), '$["状态"]')
        self.assertEqual(canonicalize_legacy_jsonpath("$['a.b']"), '$["a.b"]')
        self.assertEqual(
            canonicalize_legacy_jsonpath("$.items[00].状态"),
            '$.items[0]["状态"]',
        )
        with self.assertRaises(ValueError):
            canonicalize_legacy_jsonpath("$..状态")

    def test_missing_key_and_bad_index_fail_closed(self):
        with self.assertRaises(KeyError):
            resolve_jsonpath({"a": {}}, "$.a.missing")
        with self.assertRaises(KeyError):
            resolve_jsonpath({"a": []}, "$.a[0]")

    def test_source_value_serialization_is_canonical_and_strict(self):
        self.assertEqual(
            canonical_source_value([{"b": 2, "a": 1}, True, None]),
            '[{"a":1,"b":2},true,null]',
        )
        self.assertEqual(canonical_source_value(False), "false")
        self.assertEqual(canonical_source_value(None), "null")
        with self.assertRaises(ValueError):
            canonical_source_value(float("nan"))

    def test_ancestry_overlap_accepts_parent_or_child_but_not_siblings_or_root(self):
        self.assertTrue(
            jsonpath_ancestry_overlaps("$.frames", "$.frames[0].value")
        )
        self.assertTrue(
            jsonpath_ancestry_overlaps("$.frames[0].value", "$.frames[0]")
        )
        self.assertFalse(
            jsonpath_ancestry_overlaps("$.frames[0].value", "$.frames[1]")
        )
        self.assertFalse(jsonpath_ancestry_overlaps("$", "$.frames[0]"))


if __name__ == "__main__":
    unittest.main()
