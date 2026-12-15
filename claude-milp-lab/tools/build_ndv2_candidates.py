"""Generate the two experimental NDv2 MILPs for a paired comparison with the immutable reference."""
from pathlib import Path
import sys
from argparse import ArgumentParser

root=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(root))
from milp_lab.teccl_ndv2_compact import build_candidate

if __name__=="__main__":
    cli=ArgumentParser(description=__doc__)
    cli.add_argument("output",type=Path)
    dest=cli.parse_args().output
    ref=root/"examples/teccl_allgather_ndv2"
    for name,enabled in (("compact",False),("compact-bridge",True)):
        print(build_candidate(ref,dest/name,bridge_cuts=enabled))
