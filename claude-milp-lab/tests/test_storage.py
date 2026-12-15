from pathlib import Path
import tempfile
import unittest

from milp_lab.storage import apply_proposal, sources


class ArtifactBoundaryTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.parent = self.root / "parent"
        self.parent.mkdir()
        (self.parent / "model.py").write_text("def build_model(p): return None\n")
        (self.parent / "domain.json").write_text('{"type":"object"}')

    def test_cannot_escape_or_rewrite_domain_or_evaluator(self):
        for name in ("../model.py", "domain.json", "worker.py", "C:/evil.py"):
            with self.subTest(name=name), self.assertRaises(ValueError):
                apply_proposal(self.parent, self.root / "candidate", "formulation",
                               {"files": [{"path": name, "content": "pass"}]})
        self.assertFalse((self.root / "candidate").exists())

    def test_agent_role_limits(self):
        with self.assertRaises(ValueError):
            apply_proposal(self.parent, self.root / "candidate", "tuning",
                           {"files": [{"path": "model.py", "content": "pass"}]})

    def test_parent_preserved_and_syntax_validated(self):
        with self.assertRaises(SyntaxError):
            apply_proposal(self.parent, self.root / "candidate", "formulation",
                           {"files": [{"path": "model.py", "content": "def ???"}]})
        before = sources(self.parent)
        dest = apply_proposal(self.parent, self.root / "valid", "formulation",
                              {"files": [{"path": "model.py", "content": "def build_model(p): return 1"}]})
        self.assertEqual(sources(self.parent), before)
        self.assertNotEqual(sources(dest)["model.py"], before["model.py"])
