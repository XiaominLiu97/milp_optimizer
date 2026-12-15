"""Discrete flow with optional MILP guidance. The paper baseline uses 12 steps."""
import torch
from .model import Batch, InferenceScheduler, dfm

@torch.no_grad()
def sample(m,b,temperature=None,*,steps=12):
    schedule=InferenceScheduler(steps,'cosine')
    z=dfm.x_0_sample((len(b.ids),))
    if temperature is not None:
        assert b.n==1
        a=torch.sparse_coo_tensor(b.edge.flip(0),b.attr.flatten(),(len(b.rhs),len(z))).coalesce()
    for step in range(steps):
        t,end=map(float,schedule(step))
        logits=m(b,z,torch.tensor([t],dtype=torch.float32))
        p=logits.softmax(1)
        if temperature is None:
            trans=dfm.next_state_probs(p,z,t,end)
        else:
            # Eq. (5). No cost term inside a fixed feasibility horizon.
            draws=torch.multinomial(p,10,replacement=True).T
            residual=torch.sparse.mm(a,draws.T.float())-b.rhs
            f=50*residual.relu().square().sum(0)
            weight=(-(f-f.mean())/(1e-6+f.std(unbiased=False))/temperature).softmax(0)
            rates=dfm.rate_matrix(draws,z,t,end)
            trans=(rates*weight[:,None,None]).sum(0)*(end-t)
            trans.scatter_(1,z[:,None],0.)
            trans.scatter_(1,z[:,None],1-trans.sum(1,keepdim=True))
            trans.clamp_(0,1)
            trans/=trans.sum(1,keepdim=True)
        if step==steps-1:
            return trans[:,1].numpy()
        z=torch.multinomial(trans,1).flatten()
