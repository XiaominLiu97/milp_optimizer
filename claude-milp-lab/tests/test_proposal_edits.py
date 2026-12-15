"""Exact edits are data, bound to the whole parent source and validated atomically."""
import copy
from pathlib import Path
import tempfile
import unittest

from milp_lab.proposal_edits import (FILE_PROPOSAL_SCHEMA, MAX_FILE_CHARS,
                                    materialize_file_proposal, source_sha256, validate_file_proposal)
from milp_lab.storage import apply_proposal, sources


class ExactProposalTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.parent = self.root / "parent"
        self.parent.mkdir()
        self.original = 'def build_model(params):\n    alpha = 1\n    beta = 2\n    return alpha + beta\n'
        (self.parent / "model.py").write_text(self.original, encoding="utf-8")
        (self.parent / "domain.json").write_text('{"type":"object"}', encoding="utf-8")
        self.destination = self.root / "candidate"

    def item(self, edits, name="model.py", text=None):
        return {"path": name, "base_sha256": source_sha256(self.original if text is None else text), "edits": edits}

    def apply(self, files, role="formulation", **kwargs):
        return apply_proposal(self.parent, self.destination, role, {"files": files}, **kwargs)

    def test_multiple_replacements_use_original_offsets_and_preserve_parent(self):
        edits = [{"old": "beta = 2", "new": "beta = 4"},
                 {"old": "alpha = 1", "new": "alpha = 3"}]
        item = self.item(edits)
        before = copy.deepcopy(item)
        self.apply([item])
        self.assertEqual(sources(self.destination)["model.py"], self.original.replace("beta = 2", "beta = 4").replace("alpha = 1", "alpha = 3"))
        self.assertEqual(sources(self.parent)["model.py"], self.original)
        self.assertEqual(item, before)

    def test_replacements_do_not_cascade_and_adjacent_ranges_are_legal(self):
        source = "abcXYZ"
        item = self.item([{"old": "abc", "new": "XYZ"}, {"old": "XYZ", "new": "end"}], text=source)
        self.assertEqual(materialize_file_proposal(item, source, role="formulation"), "XYZend")

    def test_exact_edit_can_delete_text_and_full_content_can_create_mapping(self):
        self.apply([self.item([{"old": "    beta = 2\n", "new": ""},
                               {"old": "return alpha + beta", "new": "return alpha"}]),
                    {"path": "mapping.py", "content": "def map_solution(params, values): return values\n"}])
        self.assertNotIn("beta", sources(self.destination)["model.py"])
        self.assertIn("mapping.py", sources(self.destination))

    def test_wrong_hash_rejected_before_destination_creation(self):
        item = self.item([{"old": "alpha = 1", "new": "alpha = 2"}])
        item["base_sha256"] = "0" * 64
        with self.assertRaisesRegex(ValueError, "does not match"):
            self.apply([item])
        self.assertFalse(self.destination.exists())

    def test_absent_or_ambiguous_old_text_and_overlapping_occurrences_are_rejected(self):
        for source, old in (("abc", "missing"), ("abc abc", "abc"), ("aaa", "aa")):
            with self.subTest(source=source), self.assertRaisesRegex(ValueError, "exactly once"):
                materialize_file_proposal(self.item([{"old": old, "new": ""}], text=source), source, role="formulation")

    def test_overlapping_edit_ranges_and_duplicate_replacements_are_rejected(self):
        for edits in ([{"old": "alpha = 1", "new": "alpha = 2"}, {"old": "alpha = 1", "new": "alpha = 3"}],
                      [{"old": "alpha = 1", "new": "alpha = 2"}, {"old": " = 1", "new": " = 3"}]):
            with self.subTest(edits=edits), self.assertRaisesRegex(ValueError, "overlap"):
                self.apply([self.item(edits)])
            self.assertFalse(self.destination.exists())

    def test_new_edit_file_is_not_invented_and_other_roles_cannot_use_edits(self):
        with self.assertRaisesRegex(ValueError, "existing parent"):
            self.apply([self.item([{"old": "anything", "new": "new"}], name="mapping.py")])
        for role in ("heuristic", "tuning", "diagnostic", "verifier", "reporter"):
            with self.subTest(role=role), self.assertRaises(ValueError):
                self.apply([self.item([{"old": "alpha = 1", "new": "alpha = 2"}])], role=role)
        with self.assertRaises(ValueError):
            self.apply([self.item([{"old": "alpha = 1", "new": "alpha = 2"}])], role="tuning", tuning_mode="milp_evo")
        self.assertFalse(self.destination.exists())

    def test_utf8_bom_and_crlf_use_the_exposed_normalized_source_hash(self):
        text = '# 汉字\ndef build_model(params):\n    return 1\n'
        (self.parent / "model.py").write_bytes(b"\xef\xbb\xbf" + text.replace("\n", "\r\n").encode("utf-8"))
        exposed = sources(self.parent)["model.py"]
        self.assertEqual(exposed, text)
        self.apply([self.item([{"old": "return 1", "new": "return 2"}], text=exposed)])
        self.assertEqual(sources(self.destination)["model.py"], text.replace("return 1", "return 2"))

    def test_all_files_are_checked_before_any_candidate_is_written(self):
        mapping = "def map_solution(params, values): return values\n"
        (self.parent / "mapping.py").write_text(mapping, encoding="utf-8")
        first = self.item([{"old": "alpha = 1", "new": "alpha = 2"}])
        invalid = self.item([{"old": "missing", "new": "pass"}], name="mapping.py", text=mapping)
        with self.assertRaises(ValueError):
            self.apply([first, invalid])
        self.assertFalse(self.destination.exists())
        with self.assertRaises(SyntaxError):
            self.apply([self.item([{"old": "return alpha + beta", "new": "def ???"}])])
        self.assertFalse(self.destination.exists())
        self.assertEqual(sources(self.parent)["model.py"], self.original)

    def test_paths_duplicate_files_and_mixed_formats_cannot_escape_boundary(self):
        for name in ("../model.py", "solver.py", "settings.json", "domain.json", "C:/evil.py"):
            with self.subTest(name=name), self.assertRaises(ValueError):
                self.apply([self.item([{"old": "alpha = 1", "new": "alpha = 2"}], name=name)])
        with self.assertRaises(ValueError):
            self.apply([{"path": "model.py", "content": self.original},
                        self.item([{"old": "alpha = 1", "new": "alpha = 2"}])])
        self.assertFalse(self.destination.exists())

    def test_shape_and_payload_bounds(self):
        valid = self.item([{"old": "alpha = 1", "new": "alpha = 2"}])
        invalids = [None, {}, {**valid, "content": "pass"}, {**valid, "extra": True},
                    {**valid, "base_sha256": "ABC" * 22}, {**valid, "edits": []},
                    {**valid, "edits": valid["edits"] * 65},
                    {**valid, "edits": [{"old": "", "new": "pass"}]},
                    {**valid, "edits": [{"old": "a", "new": None}]},
                    {**valid, "edits": [{"old": "a", "new": "b", "after": 1}]},
                    {"path": "model.py", "content": "x" * (MAX_FILE_CHARS + 1)}]
        for invalid in invalids:
            with self.subTest(invalid_type=type(invalid).__name__), self.assertRaises(ValueError):
                validate_file_proposal(invalid)
        oversized = {**valid, "edits": [{"old": "a" * MAX_FILE_CHARS, "new": "b" * MAX_FILE_CHARS}] * 2}
        with self.assertRaisesRegex(ValueError, "payload"):
            validate_file_proposal(oversized)
        self.assertIs(validate_file_proposal(valid, role="formulation"), valid)
        self.assertEqual(len(FILE_PROPOSAL_SCHEMA["oneOf"]), 2)

    def test_materialized_file_and_total_source_size_limits_apply_before_writing(self):
        item = self.item([{"old": "alpha = 1", "new": "x" * MAX_FILE_CHARS}])
        with self.assertRaisesRegex(ValueError, "after exact edits"):
            self.apply([item])
        self.assertFalse(self.destination.exists())
        with self.assertRaisesRegex(ValueError, "context limit"):
            self.apply([{"path": "model.py", "content": "#" + "x" * 110_000},
                        {"path": "mapping.py", "content": "#" + "y" * 110_000}])
        self.assertFalse(self.destination.exists())


if __name__ == "__main__":
    unittest.main()
