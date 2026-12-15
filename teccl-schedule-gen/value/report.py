"""Generate reproducible timing and quality tables from successful full plans."""
import csv
import json
from statistics import median
from .benchmark import instances
from .critic import OUT
from scale.suite import write,check


def compare(rows,a,b):
    pairs=[(r['results'][a],r['results'][b],1000*r['spec']['epoch_seconds']) for r in rows
           if r['results'][a]['slots'] and r['results'][b]['slots']]
    if not pairs:
        return {}
    t0=sum(x['ms'] for x,y,d in pairs)
    t1=sum(y['ms'] for x,y,d in pairs)
    return dict(n=len(pairs),median_speedup=median(x['ms']/y['ms'] for x,y,d in pairs),
                baseline_median_ms=median(x['ms'] for x,y,d in pairs),
                new_median_ms=median(y['ms'] for x,y,d in pairs),
                median_saved_ms=median(x['ms']-y['ms'] for x,y,d in pairs),
                faster=sum(y['ms']<x['ms'] for x,y,d in pairs),
                total_saved_ms=t0-t1,saving_pct=100*(1-t1/t0),
                slots_improved=sum(x['slots']>y['slots'] for x,y,d in pairs),
                slots_worse=sum(x['slots']<y['slots'] for x,y,d in pairs),
                communication_saved_ms=sum((x['slots']-y['slots'])*d for x,y,d in pairs))


def summarize(rows):
    result={}
    for name in rows[0]['results']:
        valid=[r for r in rows if r['results'][name]['slots']]
        data=[r['results'][name] for r in valid]
        total=sum(z['ms'] for z in data)
        result[name]=dict(n=len(rows),feasible=len(data),
            optimal=sum(r['opt']==r['results'][name]['slots'] for r in valid),
            slots=sum(z['slots'] for z in data),
            communication_ms=sum(r['results'][name]['slots']*1000*r['spec']['epoch_seconds'] for r in valid),
            median_ms=median(z['ms'] for z in data) if data else None,total_success_ms=total,
            all_attempts_ms=sum(r['results'][name]['ms'] for r in rows),
            expanded_cases=sum(z['meta'].get('expanded',0)>0 for z in data),
            value_used_cases=sum(z['meta'].get('ranked',0)>0 for z in data),
            improved_cases=sum(z['meta'].get('initial_slots',0)>z['slots'] for z in data))
    for a,b in [('v3','fast'),('v3','quality'),('milp','fast'),('one','fast'),('bound','fast')]:
        if a in result and b in result:
            result[a+'_to_'+b]=compare(rows,a,b)
    return result


def main():
    report={}
    records=[]
    for scale in (False,True):
        folder='scale' if scale else 'main'
        if not (OUT/folder).exists():
            continue
        rows=[]
        for split,key,spec,opt in instances(scale):
            row=json.loads((OUT/folder/(key+'.json')).read_text())
            assert row['spec']==spec and row['opt']==opt
            for name,v in row['results'].items():
                if v['schedule']:
                    check(spec,v['schedule'])
                    assert v['slots']==len(v['schedule'])>=opt
                records.append(dict(key=key,split=split,n=spec['nodes'],chunks=spec['chunks'],
                    method=name,opt=opt,slots=v['slots'],ms=v['ms'],
                    communication_ms=v['slots']*spec['epoch_seconds']*1000 if v['slots'] else None,
                    stop=v['meta'].get('stop',v['meta'].get('status')),
                    initial_slots=v['meta'].get('initial_slots'),expanded=v['meta'].get('expanded'),
                    ranked=v['meta'].get('ranked'),pruned=v['meta'].get('pruned')))
            rows.append(row)
        assert len(rows)==(26 if scale else 96)
        report[folder]=summarize(rows)
        if scale:
            for n in (16,32,64):
                report[f'scale_{n}_1']=summarize([r for r in rows if r['spec']['nodes']==n and r['spec']['chunks']==1])
            report['scale_one']=summarize([r for r in rows if r['spec']['chunks']==1])
            report['scale_two']=summarize([r for r in rows if r['spec']['chunks']==2])
        else:
            for split in ('test','benchmark','stress'):
                report[split]=summarize([r for r in rows if r['split']==split])
    if (OUT/'seeds.json').exists():
        rows=json.loads((OUT/'seeds.json').read_text())
        report['seeds']={k:dict(n=len(rows),optimal=sum(r[k]==r['opt'] for r in rows),
            per_seed=[sum(r[k]==r['opt'] for r in rows if r['seed']==s) for s in range(42,47)],
            slots=sum(r[k] for r in rows),
            communication_ms=sum(r[k]*r['epoch_ms'] for r in rows),
            improved_vs_v3=sum(r[k]<r['v3'] for r in rows),worse_vs_v3=sum(r[k]>r['v3'] for r in rows))
            for k in ('v3','one','bound','fast','quality')}
    write(OUT/'summary.json',report)
    with (OUT/'cases.csv').open('w',encoding='utf-8-sig',newline='') as f:
        writer=csv.DictWriter(f,fieldnames=list(records[0]))
        writer.writeheader()
        writer.writerows(records)
    print('Wrote',len(records),'records')
    print(report['main']['v3_to_fast'])


if __name__=='__main__':
    main()
