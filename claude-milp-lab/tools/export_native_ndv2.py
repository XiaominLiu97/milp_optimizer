"""Export the original NDv2 fixed-horizon solver, or explicitly export an experimental candidate."""
import argparse
import json
import sys
from pathlib import Path

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
from milp_lab.exporter import export_bundle
from milp_lab.orchestrator import load_project

if __name__=="__main__":
    parse=argparse.ArgumentParser(description=__doc__)
    parse.add_argument("destination",type=Path)
    parse.add_argument("--experimental-candidate",type=Path)
    a=parse.parse_args()
    ref=ROOT/"examples/teccl_allgather_ndv2"
    load_project(ref)
    cand=a.experimental_candidate or ref
    bundle=export_bundle(cand,ref,a.destination,{"name":"TE-CCL native two-chassis NDv2 AllGather (explicit horizon)",
        "type":"experimental candidate" if a.experimental_candidate else "unchanged SCIP baseline",
        "config":{"gap_limit":0,"seeds":[0]}})
    manifest=json.loads((bundle/"manifest.json").read_text())
    assert not manifest.get("specialization_module")
    print(bundle)
