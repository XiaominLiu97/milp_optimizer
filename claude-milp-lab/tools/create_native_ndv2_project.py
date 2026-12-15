"""Create a separate NDv2 project without rewriting an existing input or release."""
from pathlib import Path
import copy
import json
import shutil
import sys
import tempfile

root=Path.cwd()
sys.path.insert(0,str(root))
from milp_lab.orchestrator import load_project
source=root/"examples/teccl_allgather"
dest=root/"examples/teccl_allgather_ndv2"
load=lambda name:json.loads((source/name).read_text(encoding="utf-8-sig"))
def dump(f,x):
    f.write_text(json.dumps(x,indent=2,ensure_ascii=False)+"\n",encoding="utf-8")
if dest.exists(): raise FileExistsError(dest)
with tempfile.TemporaryDirectory(dir=root/"examples",prefix=".ndv2-") as tmp:
    out=Path(tmp)/"model";out.mkdir()
    for f in ("model.py","mapping.py","settings.json","LICENSE.TECCL","SOURCE_PROVENANCE.json"):
        shutil.copyfile(source/f,out/f)
    schema=load("domain.json")
    schema["title"]="TE-CCL two-chassis NDv2 explicit-horizon AllGather"
    tp=schema["properties"]["TopologyParams"]
    tp["required"]=["name","chassis"]
    tp["properties"]["name"]={"const":"NDv2"}
    tp["properties"]["chassis"]={"type":"integer","const":2}
    dump(out/"domain.json",schema)
    params=load("params.ndv2.json")
    def row(h,short=False):
        p=copy.deepcopy(params); p["InstanceParams"]["num_epochs"]=h; p["use_one_less_epoch"]=short
        return {"id":f"ndv2-2ch-c1-h{h}"+("-shorter" if short else ""),"params":p}
    splits={"train":[row(11),row(12)],"validation":[row(11,True),row(13)],"test":[row(12,True),row(14)]}
    dump(out/"instances.v1.json",splits)
    for split,h,variants in (("train",11,[(.03125,1),(.03125,2),(.0625,2)]),
                             ("validation",13,[(.046875,2)]),("test",14,[(.0390625,2)])):
        for size,count in variants:
            item=row(h)
            item["id"]=f"ndv2-fixed10ms-c{count}-s{size}-h{h}"
            item["params"]["TopologyParams"]["chunk_size"]=size
            item["params"]["InstanceParams"].update(num_chunks=count,epoch_type=3,epoch_duration=.01)
            splits[split].append(item)
    dump(out/"instances.json",splits)
    dump(out/"params.json",splits["train"][0]["params"])
    dump(out/"regression_infeasible.json",{"expected_status":"infeasible","instance":row(10,True),
            "source":"TE-CCL-main/results/ndv2_upstream_slow/comparison.json, model_005"})
    (out/"README.md").write_text("""# TE-CCL NDv2 AllGather

This project uses the original source-derived two-chassis NDv2 topology with switch 0, 15 demand endpoints, and 210 directed nonlocal demands per chunk. Model and solution mapping are unchanged copies of the source-checked adapter. The domain requires NDv2 and chassis=2.

The original six performance cases use one chunk per endpoint and slowest-link epochs. Five additional cases vary chunk count and size at a fixed 10 ms epoch. Each split uses different inputs. All cases use PAPER. The known infeasible horizon-10 shorter case is a separate correctness regression.

The source iterative scheduler chooses its own horizon. Here each call solves one fixed-horizon MILP, so its runtime must be compared to the same fixed-horizon reference. Do not use Mesh results, cached schedules or previously known objective values as evidence of NDv2 speedup. Source fingerprints and license are included.
""",encoding="utf-8")
    load_project(out)
    out.rename(dest)
print(dest)
