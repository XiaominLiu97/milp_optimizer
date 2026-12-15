"""Check the V6 release from raw evidence and a freshly extracted solver."""
import sys,subprocess,unittest,tempfile,zipfile
from pathlib import Path
from .adaptive_report import replay,check,read_json,ROOT,proven,same_quality,digest

def main():
    run=Path(sys.argv[1]).resolve()
    result=replay(run)
    state=read_json(run/'state.json')
    if 'repair' in state:
        from .adaptive_report import verify_repair
        folder=ROOT/'runs/adaptive-coldstart'/state['repair']['id']
        check(state['repair']==verify_repair(run,folder),'Repair evidence mismatch')
    check(all(state[k]==v for k,v in result.items()) and result['audit']==read_json(run/'audit.json'),'Audit mismatch')
    for filename in ['test_adaptive.py','test_hard_backend.py']:
        tests=unittest.defaultTestLoader.discover(str(ROOT/'tests'),pattern=filename)
        summary=unittest.TextTestRunner().run(tests)
        check(summary.wasSuccessful() and not summary.skipped,'Unit tests failed')
    for name in ('study.zip','offline-solver.zip'):
        with zipfile.ZipFile(run/name) as z:
            check(z.testzip() is None,'Invalid archive')
            for member in z.namelist():
                check('..' not in Path(member).parts and not Path(member).is_absolute(),'Member path')
                if name=='offline-solver.zip':
                    check(z.read(member)==(run/'release'/member).read_bytes(),'Release drift')
    with tempfile.TemporaryDirectory() as tmp:
        folder=Path(tmp)
        with zipfile.ZipFile(run/'offline-solver.zip') as z:z.extractall(folder)
        decision=read_json(folder/'decision.json')
        rows=[]
        for mode in ['auto','fixed','experimental','open']:
            cmd=[sys.executable,'solve.py','--input','example.json','--output','result.json','--mode',mode,'--time-limit','25']
            subprocess.run(cmd,cwd=folder,check=True,timeout=60)
            r=read_json(folder/'result.json')
            check(r['formulation']=='inventory' and not r['verification_errors'] and proven(r),'Smoke proof not completed')
            check(not any(s['errors'] for s in r['operator_stats'].values()),'Smoke callback')
            use=mode in ('experimental','open') or (mode=='auto' and decision['promote'] and
                [r['effective_topology']['topology'],r['features']['chunks'],r['features']['epochs']] in decision['shapes'])
            check(r['selection']['operators']==(decision['operators'] if use else []),'Routing')
            check((mode=='open')==r['selection']['generation'].endswith('_open'),'Ungated control')
            rows.append(r)
        check(all(same_quality(rows[0],r) for r in rows),'Inconsistent solution')
    print('Verified',result['audit']['rows'],'formal solves, four solver modes, zip',digest(run/'offline-solver.zip'))
if __name__=='__main__':main()
