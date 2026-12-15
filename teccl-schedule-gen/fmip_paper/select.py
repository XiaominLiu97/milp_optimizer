"""Evaluate each fifth epoch on validation only, in a separate CPU process."""
import json, time, shutil, hashlib
import numpy as np
import torch
from scale.suite import write
from v2.data import read
from .model import OUT, Batch, load
from .sample import sample
from .train import data,save

def ap(y,p):
    order=np.argsort(-p,kind='stable')
    y=y[order]
    k=np.r_[np.flatnonzero(np.diff(p[order])),len(y)-1]
    tp=y.cumsum()[k]
    return float((np.diff(np.r_[0,tp])*tp/(k+1)).sum()/tp[-1])

def validation(model,batches):
    torch.manual_seed(421)
    return float(np.average([ap(b.y.numpy(),sample(model,b)) for b in batches],weights=[b.n for b in batches]))

def tune(model,graphs):
    scores=[]
    for temp in (.1,1.,10.):
        feasible=0
        precision=[]
        errors=[]
        for g in graphs:
            torch.manual_seed(42)
            p=sample(model,Batch([g]),temp)
            y=(p>.5).astype(int)
            feasible+=int(g.feasible(y))
            residual=g.a@y-g.b
            residual[g.nd:]=np.maximum(0,residual[g.nd:])
            errors.append(float(residual@residual/len(g.b)))
            precision.append(ap(g.y,p))
        row=dict(temperature=temp,feasible=feasible,ap=float(np.mean(precision)),mse=float(np.mean(errors)))
        print(row)
        scores.append(row)
    return scores

def main():
    torch.set_num_threads(2)
    graphs=data(read('data','val'))
    batches=[Batch(graphs[i:i+8]) for i in range(0,len(graphs),8)]
    out=OUT/'selection.json'
    log=json.loads(out.read_text()) if out.exists() else dict(validation=[])
    models=OUT/'candidates'
    models.mkdir(exist_ok=True)
    for epoch in range(5,301,5):
        if any(r['epoch']==epoch for r in log['validation']):
            continue
        path=models/f'epoch{epoch}.pt'
        previous=OUT/path.name
        while not path.exists():
            if previous.exists():
                shutil.copyfile(previous,path)
                break
            training=json.loads((OUT/'training.json').read_text())
            current=training['history'][-1]['epoch']
            if current > epoch:
                raise RuntimeError(f'Missing epoch {epoch}')
            if current==epoch:
                ck=torch.load(OUT/'resume.pt',weights_only=True,map_location='cpu')
                assert ck['history'][-1]['epoch']==epoch
                save(ck['model'],path)
                break
            time.sleep(8)
        m=load(path)
        row=dict(epoch=epoch,ap=validation(m,batches))
        log['validation'].append(row)
        log['best']=max(log['validation'],key=lambda r:r['ap'])
        print(row)
        write(out,log)
    if 'temperature' not in log:
        path=models/('epoch%d.pt'%log['best']['epoch'])
        shutil.copyfile(path,OUT/'selected.pt')
        log['sha256']=hashlib.sha256((OUT/'selected.pt').read_bytes()).hexdigest()
        log['sweep']=tune(load(path),graphs)
        log['temperature']=max(log['sweep'],key=lambda r:(r['feasible'],-r['mse'],r['ap']))['temperature']
        write(out,log)
    print('Selected',log['best'],log['temperature'])

if __name__=='__main__':
    main()
