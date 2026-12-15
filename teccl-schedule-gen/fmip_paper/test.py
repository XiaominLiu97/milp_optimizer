"""Check our data adapter against FMIP's public forward and official binary schema."""
import torch
from fmip.dataset import GraphMILP
from fmip.models.gnn import MILPGCN
from fmip.utils.flow_scheduler import DiscreteFlow
from v2.data import read
from .model import Batch,load,OUT,Graph
from .train import data
from .bench import solve,validate
from simulator import Network

def main():
    torch.set_num_threads(1)
    torch.manual_seed(42)
    records=read('data','val')[:2]
    gs=data(records)
    model=load(OUT/'epoch1.pt')
    ref=MILPGCN(6,6,1,64,12,2,only_discrete=True)
    ref.load_state_dict(model.state_dict(),strict=True)
    ref.eval()
    b=Batch(gs)
    t=torch.tensor([.25,.75])[b.ids]
    z=DiscreteFlow(2,'uniform').sample(b.y,t)
    graph=GraphMILP()
    graph['cons'].x=b.rhs
    graph['Ivars'].x=b.x.clone()
    graph['Ivars'].batch=b.ids
    graph.input_Ivars_label_(z)
    edges=graph['Ivars','to','cons']
    edges.edge_index=b.edge
    edges.edge_attr=b.attr
    expected=ref(graph,t)[0]
    actual=model(b,z,t)
    torch.testing.assert_close(actual,expected,rtol=0,atol=0)
    # The transpose of the stored edge index builds Ax<=b, in both directions for equality.
    a=torch.sparse_coo_tensor(b.edge.flip(0),b.attr.flatten(),(len(b.rhs),len(b.y)))
    assert (a@b.y.float()[:,None]<=b.rhs).all()
    bad=torch.zeros_like(b.y).float()
    assert (a@bad[:,None]>b.rhs).any()
    example=records[0]
    rows=solve(example['spec'],model,1.)
    rows.update(solve(example['spec'],None,None))
    result={k:dict(plans=[p],times=[ms],records=[r]) for k,(p,r,ms) in rows.items()}
    validate(example['spec'],result,len(example['schedule']))
    print('Passed upstream output parity, equality encoding and validation smoke:',
          {k:v['slots'] for k,v in result.items()})

if __name__=='__main__':
    main()
