"""Offline reproducibility check for one completed local backend study."""
import json,sys,zipfile,subprocess,unittest,tempfile
from pathlib import Path
from .hard_report import audit,read_json,digest,check
from .hard_study import ROOT,proven,same_quality

def main():
    run=Path(sys.argv[1]).resolve()
    result,scores,groups,cases=audit(run)
    check(result==read_json(run/'audit.json'),'Audit')
    state=read_json(run/'state.json')
    check(scores==state['results'] and groups==state['groups'] and cases==state['cases'],'Reported effects')
    tests=unittest.defaultTestLoader.discover(str(ROOT/'tests'),pattern='test_hard_backend.py')
    summary=unittest.TextTestRunner().run(tests)
    check(summary.wasSuccessful() and not summary.skipped,'Kernel tests')
    for name in ('study.zip','offline-solver.zip'):
        with zipfile.ZipFile(run/name) as z:
            check(z.testzip() is None,'Archive integrity')
            for member in z.namelist():
                check('..' not in Path(member).parts and not Path(member).is_absolute(),'Member path')
                if name=='offline-solver.zip':
                    check(z.read(member)==(run/'release'/member).read_bytes(),'Unexpected release data')
    with tempfile.TemporaryDirectory() as tmp:
        folder=Path(tmp)
        with zipfile.ZipFile(run/'offline-solver.zip') as z:z.extractall(folder)
        values=[]
        for mode in ['auto','experimental']:
            cmd=[sys.executable,'solve.py','--input','example.json','--output','result.json','--mode',mode,'--time-limit','12']
            subprocess.run(cmd,cwd=folder,check=True,timeout=45)
            r=read_json(folder/'result.json')
            check(proven(r) and not r['verification_errors'] and r['formulation']=='inventory','Offline validation')
            check(not any(d['errors'] for d in r['operator_stats'].values()),'Offline callback')
            check(r['selection']['profile']==(result['arm'] if mode=='experimental' or result['promote'] else 'fixed'),'Release routing')
            values.append(r)
        check(same_quality(*values),'Release proof mismatch')
    print('Offline release and raw evidence verified',result['rows'],digest(run/'offline-solver.zip'))
if __name__=='__main__':main()
