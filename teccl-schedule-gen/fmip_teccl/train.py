import time
import torch
from torch.nn.functional import cross_entropy
from v2.data import read
from scale.suite import write
from .core import Graph, Batch, Net, Network, OUT, dfm

def data(rows):
    graphs=[]
    for r in rows:
        g=Graph(Network(r['spec']),len(r['schedule']))
        g.y=g.labels(r['schedule'])
        graphs.append(g)
    graphs.sort(key=lambda g:len(g.y))
    return [Batch(graphs[k:k+12]) for k in range(0,len(graphs),12)]

def loss(m,b):
    t=torch.rand(b.n)[b.ids]
    noisy=dfm.sample(b.y,t)
    return cross_entropy(m(b,noisy,t),b.y)

@torch.no_grad()
def val(m,batches):
    with torch.random.fork_rng():
        torch.manual_seed(103)
        return sum(float(loss(m,b))*len(b.y) for b in batches for _ in range(3))/(3*sum(len(b.y) for b in batches))

def main():
    torch.manual_seed(42)
    torch.set_num_threads(1)
    OUT.mkdir(exist_ok=True)
    start=time.perf_counter()
    tr=read('data','train')+read('v2/extra','train')
    va=read('data','val')
    assert len({x['graph'] for x in tr+va})==640
    train,valid=data(tr),data(va)
    m=Net()
    opt=torch.optim.AdamW(m.parameters(),lr=.0015,weight_decay=.0001)
    epochs=40
    sch=torch.optim.lr_scheduler.CosineAnnealingLR(opt,epochs,eta_min=.0001)
    meta=dict(train=len(tr),val=len(va),params=sum(x.numel() for x in m.parameters()),
              nvars=sum(len(b.y) for b in train),prep_s=time.perf_counter()-start,seed=42)
    print(meta)
    start=time.perf_counter()
    best=float('inf')
    history=[]
    for epoch in range(1,epochs+1):
        m.train()
        acc=0.
        for ix in torch.randperm(len(train)):
            b=train[ix]
            opt.zero_grad(set_to_none=True)
            err=loss(m,b)
            err.backward()
            torch.nn.utils.clip_grad_norm_(m.parameters(),1.)
            opt.step()
            acc+=err.item()
        sch.step()
        m.eval()
        score=val(m,valid)
        if score<best:
            best=score
            torch.save(m.state_dict(),OUT/'model.pt')
            meta.update(best_epoch=epoch,best_val=score)
        history.append(dict(epoch=epoch,ce=acc/len(train),val=score,seconds=time.perf_counter()-start))
        write(OUT/'training.json',dict(meta=meta,history=history))
        if epoch==1 or epoch%5==0:
            print(history[-1])
if __name__=='__main__':
    main()
