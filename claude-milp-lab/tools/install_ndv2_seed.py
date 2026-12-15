"""Attach an already qualified, frozen NDv2 formulation to the project's next live optimization."""
import json
from pathlib import Path
import shutil
import sys
import tempfile

root=Path.cwd()
sys.path.insert(0,str(root))
from milp_lab.storage import fingerprint
proj=root/"examples/teccl_allgather_ndv2"
work=root/"runs/ndv2-native-scip-v1"
sel=json.loads((work/"selection.json").read_text())
assert all(json.loads((work/(sp+".json")).read_text())["passed"] for sp in ["validation","test"])
ref=fingerprint(proj)
source=root/"releases/teccl-ndv2-v1/optimized/candidate"
cand=fingerprint(source)
assert sel["reference_hashes"]==ref and sel["source_hashes"]==cand
assert set(cand)==set(ref) and all(cand[k]==ref[k] for k in ("domain.json","settings.json"))
dest=proj/"seed_candidate"
if dest.exists(): raise FileExistsError(dest)
with tempfile.TemporaryDirectory(dir=proj,prefix=".seed-") as tmp:
    folder=Path(tmp)/"proposal";folder.mkdir()
    for f in ["model.py","mapping.py"]:shutil.copyfile(source/f,folder/f)
    (folder/"manifest.json").write_text(json.dumps({"version":1,"reference_sha256":ref,
        "candidate_sha256":{k:cand[k] for k in ("model.py","mapping.py")}},indent=2)+"\n")
    folder.rename(dest)
print(dest)
