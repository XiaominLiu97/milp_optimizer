import json
from pathlib import Path
import tempfile
import unittest

from milp_lab.specialized_release import read_teccl_release


class ReleaseSummaryTests(unittest.TestCase):
    def test_only_verified_no_cache_benchmark_has_summary(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            path = root/"releases/teccl-mesh-v1/benchmark.json"
            self.assertIsNone(read_teccl_release(root))
            path.parent.mkdir(parents=True)
            row = {"backend":"teccl_mesh_exact","checked":True,"runs":["private raw data"]}
            r = {"inputs":[row]*6 + [{"backend":"SCIP","epoch_multiplier":2,"checked":True,"speedup":1.4}],
                 "cache":{"hits":0,"entries":0}, "cold_cli":{"comparable":True,"speedup":2.5},
                 "family":{"all_verified":True,"minimum":115,"geomean":125}}
            path.write_text(json.dumps(r))
            got = read_teccl_release(root)
            self.assertEqual(got, {"minimum":115,"geomean":125,"cold_cli":2.5,"fallback":1.4,
                                   "cases":6,"bundle":"releases/teccl-mesh-v1/bundle"})
            r["cache"]["hits"] = 1
            path.write_text(json.dumps(r))
            self.assertIsNone(read_teccl_release(root))
            path.write_bytes(b" "*250001)
            self.assertIsNone(read_teccl_release(root))
