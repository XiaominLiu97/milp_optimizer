"""Package the verified offline formulation for new topology/configuration inputs."""
import argparse
from pathlib import Path
import sys
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from milp_lab.transfer_artifact import build_bundle

if __name__=='__main__':
    p=argparse.ArgumentParser();p.add_argument('--source-run',type=Path,required=True);p.add_argument('--output',type=Path,required=True)
    a=p.parse_args();print(build_bundle(a.source_run,a.output))
