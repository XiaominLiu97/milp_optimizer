"""Full paper run, with atomic epoch checkpoints and deterministic resume."""
import gc,ctypes,sys
import argparse, json, time, hashlib, os
from pathlib import Path
import torch
from torch.nn.functional import cross_entropy
from fmip.utils.lr_schedulers import get_schedule_fn
from v2.data import read
from simulator import Network
from scale.suite import write
from .model import OUT, Graph, Batch, Model, dfm

def save(obj,path):
    tmp=path.with_suffix('.tmp')
    torch.save(obj,tmp)
    tmp.replace(path)

def data(rows):
    gs=[]
    for row in rows:
        g=Graph(Network(row['spec']),len(row['schedule']))
        g.y=g.labels(row['schedule'])
        gs.append(g)
    return gs

def loss(m,b):
    t=torch.rand(b.n)[b.ids]
    z=dfm.sample(b.y,t)
    return cross_entropy(m(b,z,t),b.y)

@torch.no_grad()
def validate(m,valid):
    m.eval()
    with torch.random.fork_rng():
        torch.manual_seed(103)
        return sum(loss(m,b).item()*len(b.y) for b in valid)/sum(len(b.y) for b in valid)

def backward(m,graphs):
    # Preserve the full batch noise stream and normalize once over all variables.
    full=Batch(graphs)
    t=torch.rand(full.n)[full.ids]
    z=dfm.sample(full.y,t)
    k=0
    total=0.
    chunks=[]
    chunk=[]
    edges=0
    for g in graphs:
        count=g.a.nnz+len(g.moves)
        if chunk and edges+count>25000:
            chunks.append(chunk)
            chunk=[]
            edges=0
        chunk.append(g)
        edges+=count
    chunks.append(chunk)
    for group in chunks:
        b=full if len(chunks)==1 else Batch(group)
        end=k+len(b.y)
        v=cross_entropy(m(b,z[k:end],t[k:end]),b.y,reduction='sum')/len(z)
        if not torch.isfinite(v):
            raise ValueError('Nonfinite loss')
        v.backward()
        total+=v.item()*len(z)
        k=end
    assert k==len(z)
    return total

def main():
    parser=argparse.ArgumentParser()
    parser.add_argument('--threads',type=int,default=6)
    parser.add_argument('--batch',type=int,default=8)
    parser.add_argument('--stop',type=int,default=300)
    parser.add_argument('--out',type=Path,default=OUT)
    args=parser.parse_args()
    torch.set_num_threads(args.threads)
    torch.manual_seed(42)
    root=args.out
    root.mkdir(exist_ok=True,parents=True)
    start=time.perf_counter()
    tr=read('data','train')+read('v2/extra','train')
    va=read('data','val')
    assert len({r['graph'] for r in tr+va})==640
    train=data(tr)
    valid=data(va)
    batch=args.batch
    valid=[Batch(valid[i:i+batch]) for i in range(0,len(valid),batch)]
    model=Model()
    # Checkpointing in the author's message method only saves memory. Disable
    # redundant backward recomputation on CPU. No dropout or BN in these layers.
    for layer in [*model.conv_vars2cons,*model.conv_cons2Ivars]:
        layer.training=False
    config=dict(epochs=300,layers=12,hidden=64,batch=batch,seed=42,train=len(tr),val=len(va),
                params=sum(x.numel() for x in model.parameters()),lr=.0002,weight_decay=.0001,
                nvars=sum(len(g.moves) for g in train),threads=args.threads,
                dataset=hashlib.sha256(json.dumps(tr+va,sort_keys=True).encode()).hexdigest())
    opt=torch.optim.AdamW(model.parameters(),lr=.0002,weight_decay=.0001,foreach=True)
    steps=(len(train)+batch-1)//batch
    scheduler=get_schedule_fn('cosine-decay',300*steps)(opt)
    history=[]
    checkpoint=root/'resume.pt'
    if checkpoint.exists():
        prev=torch.load(checkpoint,weights_only=True,map_location='cpu')
        assert config==prev['config']
        model.load_state_dict(prev['model'])
        opt.load_state_dict(prev['opt'])
        scheduler.load_state_dict(prev['scheduler'])
        torch.set_rng_state(prev['rng'])
        history=prev['history']
    print(config,'starting at',len(history),'prep seconds',time.perf_counter()-start)
    elapsed=history[-1]['elapsed'] if history else 0
    start=time.perf_counter()
    for epoch in range(len(history)+1,min(args.stop,300)+1):
        tick=time.perf_counter()
        model.train()
        for layer in [*model.conv_vars2cons,*model.conv_cons2Ivars]:
            layer.training=False
        indices=torch.randperm(len(train)).tolist()
        acc=0
        for j in range(0,len(train),batch):
            opt.zero_grad(set_to_none=True)
            acc+=backward(model,[train[i] for i in indices[j:j+batch]])
            opt.step()
            scheduler.step()
            if epoch==1 and (j==0 or (j//batch+1)%10==0):
                print('step',j//batch+1,'of',steps,'seconds',round(time.perf_counter()-tick,2))
        score=validate(model,valid)
        gc.collect()
        ctypes.CDLL(None).malloc_trim(0)
        rss=int(Path('/proc/self/statm').read_text().split()[1])*4096//(1024**2)
        row=dict(resident_mib=rss,epoch=epoch,train_ce=acc/config['nvars'],val_ce=score,
                 lr=opt.param_groups[0]['lr'],epoch_s=time.perf_counter()-tick,
                 elapsed=elapsed+time.perf_counter()-start)
        if score<min((h['val_ce'] for h in history),default=float('inf')):
            save(model.state_dict(),root/'model.pt')
        if epoch==1 or epoch%5==0:
            save(model.state_dict(),root/f'epoch{epoch}.pt')
        history.append(row)
        save(dict(config=config,history=history,rng=torch.get_rng_state(),model=model.state_dict(),
                  opt=opt.state_dict(),scheduler=scheduler.state_dict()),checkpoint)
        write(root/'training.json',dict(config=config,history=history,
              best=min(history,key=lambda h:h['val_ce'])))
        print(row)
        if rss>5300 and epoch<args.stop:
            print('Releasing CPU memory by resuming in a fresh process')
            os.execv(sys.executable,[sys.executable,'-u','-m','fmip_paper.train',*sys.argv[1:]])

if __name__=='__main__':
    main()
