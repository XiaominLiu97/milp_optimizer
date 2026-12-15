import hashlib
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from milp_lab.seed_candidate import load_seed
from milp_lab.storage import fingerprint, read_json, write_json
import test_optimization_loop as fixtures


def seed_project(project):
    directory = project / "seed_candidate"
    directory.mkdir()
    files = {"model.py":"def build_model(params): return None\n# cost=2\n",
             "mapping.py":"# seed mapping\ndef map_solution(params, values): return dict(values)\n"}
    for name, data in files.items():
        (directory / name).write_text(data, encoding="utf-8")
    write_json(directory / "manifest.json", {"version":1, "reference_sha256":fingerprint(project),
               "candidate_sha256":{k:hashlib.sha256(v.encode()).hexdigest() for k,v in files.items()}})
    return project


class ProjectSeedTests(unittest.TestCase):
    def test_manifest_pins_every_file_to_the_frozen_parent(self):
        with tempfile.TemporaryDirectory() as tmp:
            project=seed_project(fixtures.OptimizationLoopTests().project(Path(tmp)))
            ref=fingerprint(project)
            self.assertEqual(load_seed(project,ref)[1]["files"][0]["path"],"model.py")
            with self.assertRaisesRegex(ValueError, "reference"):
                load_seed(project,{**ref,"settings.json":"0"*64})
            (project/"seed_candidate/mapping.py").write_text("changed")
            with self.assertRaisesRegex(ValueError,"fingerprint"):
                load_seed(project,ref)

    def test_seed_is_local_once_and_cannot_bypass_validation_or_holdout(self):
        f=fixtures.OptimizationLoopTests()
        for failed in [False,True]:
            with self.subTest(failed=failed), tempfile.TemporaryDirectory() as tmp:
                project=seed_project(f.project(Path(tmp)))
                with patch.object(f,"project",return_value=project):
                    run,backend,_,_ = f.execute(Path(tmp),lambda *a:fixtures.result(),rounds=2,fail_holdout=failed)
                self.assertEqual(read_json(run/"release.json")["selected"],"baseline" if failed else "r1-formulation")
                self.assertEqual(fingerprint(run/"reference"),fingerprint(project))
                self.assertEqual([n for role,n,c in backend.calls if role=="formulation"],[2])
                verifiers=[c for role,n,c in backend.calls if role=="verifier" and n==1]
                self.assertEqual(len(verifiers),1)
                self.assertTrue(all(set(f)=={"path"} for f in verifiers[0]["proposal"]["files"]))
                self.assertTrue(all(x["params"]["n"]==1 for x in verifiers[0]["instances"]))
                first=next(r for r in read_json(run/"history.json") if r["name"]=="r1-formulation")
                self.assertEqual(first["proposal_source"],"local_seed")
                self.assertTrue(first["train"]["eligible"] and first["validation"]["eligible"])
                self.assertEqual(read_json(run/"seed_manifest.json"),read_json(project/"seed_candidate/manifest.json"))
                events=[json.loads(l) for l in (run/"events.jsonl").read_text().splitlines()]
                self.assertEqual(sum(e["kind"]=="local_seed" for e in events),1)

    def test_restricted_formulation_node_remains_an_agent_call(self):
        f=fixtures.OptimizationLoopTests()
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp)
            project=seed_project(f.project(root))
            team=f.team()
            next(n for n in team["nodes"] if n["role"]=="formulation")["source_files"]=["model.py"]
            with patch.object(f,"project",return_value=project),patch.object(f,"team",return_value=team):
                run,backend,_,_=f.execute(root,lambda *a:fixtures.result(),rounds=1)
            self.assertEqual([n for role,n,c in backend.calls if role=="formulation"],[1])
            self.assertEqual(read_json(run/"release.json")["selected"],"baseline")
