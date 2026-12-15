"""Adapter for the pure-integer path of upstream MILPGCN."""
from pathlib import Path
import torch
import numpy as np
import scipy.sparse as sp
from fmip.models.gnn import MILPGCN
from fmip.utils.flow_scheduler import DiscreteFlow, InferenceScheduler
from fmip_teccl.core import Graph

OUT=Path(__file__).resolve().parent/'outputs'
dfm=DiscreteFlow(2,'uniform')

class Batch:
    def __init__(self, graphs):
        # Same schema as fmip/utils/milp_reader.py. Each equality becomes two rows.
        self.n=len(graphs)
        self.sizes=[len(g.moves) for g in graphs]
        self.ids=torch.from_numpy(np.repeat(np.arange(self.n),self.sizes))
        self.x=torch.tensor([0.,1.,0.,1.,1.,0.]).repeat(len(self.ids),1)
        blocks=[sp.vstack([g.a,-g.a[:g.nd]],format='csr') for g in graphs]
        mat=sp.block_diag(blocks,format='coo') if self.n>1 else blocks[0].tocoo()
        self.edge=torch.from_numpy(np.stack((mat.col,mat.row))).long()
        self.attr=torch.from_numpy(mat.data).view(-1,1)
        self.rhs=torch.from_numpy(np.concatenate([np.concatenate((g.b,-g.b[:g.nd])) for g in graphs])).view(-1,1)
        if hasattr(graphs[0],'y'):
            self.y=torch.from_numpy(np.concatenate([g.y for g in graphs])).long()

class Model(MILPGCN):
    def __init__(self):
        super().__init__(input_dim_x_Cvars=6,input_dim_x_Ivars=6,input_dim_x_cons=1,
            hidden_dim=64,num_layers=12,max_integer_num=2,learn_norm=True,only_discrete=True)

    def forward(self,b,z,t):
        x=b.x.clone()
        x[:,-1]=z
        return self._forward_discrete(x,b.rhs,b.attr,b.edge,t,
                                      b.ids if b.n>1 else None)[0]

def load(path=None):
    m=Model()
    m.load_state_dict(torch.load(path or OUT/'model.pt',map_location='cpu',weights_only=True))
    return m.eval()
