"""Run the final benchmark as soon as selection finishes, then audit and report."""
import time,json
from pathlib import Path
from scale.suite import write

def main():
    folder=Path(__file__).resolve().parent/'outputs'
    start=time.time()
    while True:
        selection=folder/'selection.json'
        if selection.exists() and 'temperature' in json.loads(selection.read_text()):
            break
        if time.time()-max(start,(folder/'training.json').stat().st_mtime if (folder/'training.json').exists() else 0)>5400:
            raise RuntimeError('Training produced no new checkpoint in 90 minutes')
        time.sleep(15)
    from . import bench,audit,report
    bench.main()
    audit.main()
    report.main()
    write(folder/'completed.json',dict(bench=True,audit=True,report=True))

if __name__=='__main__':
    main()
