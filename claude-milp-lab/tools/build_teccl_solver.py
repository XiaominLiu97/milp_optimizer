"""Build a versioned TECCL production bundle without any agent or network call."""
import argparse
import sys
from pathlib import Path
root = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(root))
from milp_lab.exporter import export_bundle
from milp_lab.teccl_compact import build_candidate

if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("destination", type=Path, help="New directory for the production bundle")
    p.add_argument("--compact-candidate", type=Path, help="Also generate a separate experimental SCIP formulation")
    a = p.parse_args()
    ref = root/"examples"/"teccl_allgather"
    if a.compact_candidate:
        build_candidate(ref, a.compact_candidate)
    print(export_bundle(ref, ref, a.destination, {"name":"TECCL AllGather Mesh exact and SCIP fallback",
                        "config":{"gap_limit":0, "seeds":[0]}, "search_backend":"none"}))
