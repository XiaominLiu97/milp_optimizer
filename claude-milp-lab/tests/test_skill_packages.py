import hashlib
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import MagicMock, patch

from milp_lab.agents import ClaudeBackend
from milp_lab.native_skills import SKILL_ID, snapshot_skill, validate_skills


class SkillPackageTests(unittest.TestCase):
    def test_only_known_formulation_skill_can_be_selected(self):
        self.assertEqual(validate_skills([SKILL_ID], "formulation"), [SKILL_ID])
        for value in (None, SKILL_ID, ["../private"], [SKILL_ID, SKILL_ID], [True]):
            with self.subTest(value=value), self.assertRaises(ValueError):
                validate_skills(value)
        with self.assertRaises(ValueError):
            validate_skills([SKILL_ID], "tuning")

    def test_snapshot_has_full_native_entry_and_upstream_references(self):
        with tempfile.TemporaryDirectory() as tmp:
            target, audit = snapshot_skill(Path(tmp))
            manifest = json.loads((target / "manifest.json").read_text())
            self.assertEqual(audit["id"], SKILL_ID)
            self.assertTrue((target / ".claude-plugin/plugin.json").is_file())
            self.assertTrue((target / "skills/mip-formulation/SKILL.md").is_file())
            references = list((target / "skills/mip-formulation/references").rglob("*.md"))
            self.assertGreaterEqual(len(references), 4)
            for name, digest in manifest["files"].items():
                self.assertEqual(hashlib.sha256((target / name).read_bytes()).hexdigest(), digest)
            self.assertTrue((Path(tmp) / "skill_manifest.json").is_file())

    def test_unlisted_and_changed_package_files_are_rejected(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            package = root / "packages" / SKILL_ID
            package.mkdir(parents=True)
            original = b"reviewed skill"
            (package / "SKILL.md").write_bytes(original)
            (package / "manifest.json").write_text(json.dumps({"id": SKILL_ID, "files": {
                "SKILL.md": hashlib.sha256(original).hexdigest()}}))
            destination = root / "invocation"
            destination.mkdir()
            with patch("milp_lab.native_skills.PACKAGE_ROOT", package.parent):
                (package / "SKILL.md").write_bytes(b"unreviewed change")
                with self.assertRaisesRegex(ValueError, "integrity"):
                    snapshot_skill(destination)
                (package / "SKILL.md").write_bytes(original)
                (package / "extra.md").write_text("unexpected")
                with self.assertRaisesRegex(ValueError, "inventory"):
                    snapshot_skill(destination)

    def test_backend_explicitly_invokes_native_skill_with_restricted_reads(self):
        result = {"summary": "fixture", "files": [], "assumptions": [], "risks": [], "approve": True}
        process = MagicMock(returncode=0)
        process.communicate.return_value = (json.dumps({"type": "result", "subtype": "success",
                                                       "structured_output": result}), "")
        with tempfile.TemporaryDirectory() as tmp, \
                patch("milp_lab.agents.shutil.which", return_value="claude.exe"), \
                patch("milp_lab.agents.subprocess.Popen", return_value=process) as popen:
            self.assertEqual(ClaudeBackend({"skills": [SKILL_ID]}).call("formulation", {}, Path(tmp)), result)
            args = popen.call_args.args[0]
            env = popen.call_args.kwargs["env"]
            self.assertIn("--bare", args)
            self.assertIn("--restricted", args)
            self.assertEqual(args[args.index("--tools") + 1], "Skill,Read")
            self.assertIn("--plugin-dir", args)
            self.assertNotIn("--dangerously-skip-permissions", args)
            Path(env["CLAUDE_CONFIG_DIR"]).relative_to(Path(tmp).resolve())
            self.assertTrue(process.communicate.call_args.args[0].startswith(
                "/llm4mip-formulation:mip-formulation\n"))
            status = json.loads((Path(tmp) / "call_status.json").read_text())
            self.assertEqual(status["skills"][0]["id"], SKILL_ID)
            self.assertEqual(status["state"], "succeeded")
