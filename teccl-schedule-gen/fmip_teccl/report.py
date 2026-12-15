"""Report paired case-level statistics, keeping failures in the denominator."""
import json
import csv
import statistics as st
from pathlib import Path
from collections import Counter

OUT=Path(__file__).parent/'outputs'
names=['gen','fmip_ps','compact','raw','unguided']
def aggregate(rows):
    def summarize(name):
        allrows=[r['results'][name] for r in rows]
        ok=[r for r in allrows if r['slots']]
        opt=sum(r['results'][name]['slots']==r['opt'] for r in rows)
        return dict(n=len(rows),completed=len(ok),optimal=opt,
                    sum_slots=sum(r['slots'] for r in ok),
                    med_all=st.median(r['ms'] for r in allrows),
                    med_ok=st.median(r['ms'] for r in ok) if ok else None,
                    statuses=Counter(r['meta'][-1]['status'] for r in allrows) if name!='gen' else {})
    def pair(a,b):
        common=[r['results'] for r in rows if r['results'][a]['slots'] and r['results'][b]['slots']]
        if not common:
            return dict(n=0)
        return dict(n=len(common),a_ms=st.median(r[a]['ms'] for r in common),
                    b_ms=st.median(r[b]['ms'] for r in common),
                    a_over_b=st.median(r[a]['ms']/r[b]['ms'] for r in common),
                    b_faster=sum(r[b]['ms']<r[a]['ms'] for r in common),
                    b_saved_ms=st.median(r[a]['ms']-r[b]['ms'] for r in common),
                    b_slots_saved=sum(r[a]['slots']-r[b]['slots'] for r in common))
    return dict(methods={n:summarize(n) for n in names},
                paired={a+'_'+b:pair(a,b) for a,b in [('fmip_ps','gen'),('compact','gen'),
                    ('raw','gen'),('unguided','gen'),('fmip_ps','compact')]})

def main():
    cases=[json.loads(f.read_text()) for f in sorted((OUT/'verified').glob('*.json'))]
    assert len(cases)==96 and all(c['config']==cases[0]['config'] for c in cases)
    totals=aggregate(cases)
    out={'all':totals}
    for split in ['test','benchmark','stress']:
        out[split]=aggregate([r for r in cases if r['split']==split])
    with (OUT/'cases.csv').open('w',newline='',encoding='utf-8-sig') as f:
        w=csv.writer(f)
        w.writerow(['id','nodes','chunks','opt','method','slots','optimal','feasible','median_ms','status','horizons','scip_calls'])
        for c in cases:
            for name in names:
                r=c['results'][name]
                meta=r['meta'] if name!='gen' else []
                w.writerow([c['key'],c['spec']['nodes'],c['spec']['chunks'],c['opt'],name,r['slots'],
                            int(r['slots']==c['opt']),int(bool(r['slots'])),r['ms'],
                            meta[-1]['status'] if meta else r['meta']['stop'],len(meta),
                            sum('scip_ms' in d for d in meta)])
    (OUT/'summary.json').write_text(json.dumps(out,indent=2))
    print(totals)

if __name__=='__main__':
    main()
