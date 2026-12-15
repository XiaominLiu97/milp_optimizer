"""Graph Transformer and conditional binary-action flow. No ranking decoder."""
import math

import torch
from torch import nn
from torch.nn import functional as F


class Attention(nn.Module):
    def __init__(self, d, relations, heads=4):
        super().__init__()
        self.heads = heads
        self.qkv = nn.Linear(d, d * 3)
        self.edges = nn.Linear(relations, heads, bias=False)
        self.out = nn.Linear(d, d)

    def forward(self, x, rel, mask):
        b, n, d = x.shape
        q, k, v = self.qkv(x).view(b, n, 3, self.heads, d // self.heads).permute(2, 0, 3, 1, 4).unbind(0)
        bias = self.edges(rel).permute(0, 3, 1, 2).masked_fill(~mask[:, None, None, :], -1e4)
        h = F.scaled_dot_product_attention(q, k, v, attn_mask=bias)
        return self.out(h.transpose(1, 2).reshape(b, n, d))


class GraphEncoder(nn.Module):
    """Encode raw GPU x piece state and directed link attributes with shared weights."""
    def __init__(self, d):
        super().__init__()
        self.pair = nn.Sequential(nn.Linear(4, d), nn.SiLU(), nn.Linear(d, d))
        self.link = nn.Linear(4, d, bias=False)
        self.attention = Attention(d, 4)
        self.norm = nn.LayerNorm(d)
        self.action = nn.Sequential(nn.Linear(5 * d + 3, d), nn.SiLU(), nn.Linear(d, d))
        self.relations = nn.Linear(4, d, bias=False)

    def forward(self, state, links, nodes, indices, relation):
        # Zero-padded links are absent edges, padded pairs have no status flag.
        pairs = self.pair(state) * state[..., :3].sum(-1, keepdim=True)
        gpu = pairs.sum(2) / 4 + self.link(links).sum(2) / 2
        gpu = self.norm(gpu + self.attention(gpu, links, nodes))
        piece = pairs.sum(1) / 3
        s, i, j, p = indices.unbind(-1)
        b = torch.arange(gpu.size(0), device=gpu.device)[:, None]
        a = torch.cat([gpu[b, s], gpu[b, i], gpu[b, j], piece[b, p],
                       pairs[b, i, p], links[b, i, j, :2], (s == i).float().unsqueeze(-1)], -1)
        return self.action(a) + self.relations(relation.sum(2)) / 4


class DiTBlock(nn.Module):
    def __init__(self, d):
        super().__init__()
        self.attn = Attention(d, 4)
        self.norm = nn.LayerNorm(d, elementwise_affine=False)
        self.ada = nn.Sequential(nn.SiLU(), nn.Linear(d, d * 6))
        self.ff = nn.Sequential(nn.Linear(d, d * 2), nn.GELU(), nn.Linear(d * 2, d))
        # Sum messages carry cardinality information that normalized attention loses.
        self.incidence = nn.Linear(4, d, bias=False)

    def forward(self, x, cond, rel, mask, z):
        a, b, g, c, e, f = self.ada(cond).chunk(6, -1)
        x = x + self.incidence((rel * z[:, None, :, None]).sum(2)) / 3
        x = x + g * self.attn(self.norm(x) * (1 + a) + b, rel, mask)
        return x + f * self.ff(self.norm(x) * (1 + c) + e)


class JointFlow(nn.Module):
    def __init__(self, d=48, layers=2, endpoint=False):
        super().__init__()
        self.endpoint = endpoint
        self.graph = GraphEncoder(d)
        self.time = nn.Sequential(nn.Linear(5, d), nn.SiLU(), nn.Linear(d, d))
        self.noise = nn.Linear(1, d)
        self.blocks = nn.ModuleList(DiTBlock(d) for _ in range(layers))
        self.head = nn.Sequential(nn.LayerNorm(d), nn.Linear(d, 1))

    def predict(self, ctx, rel, mask, z, t):
        a = t * math.pi
        time = self.time(torch.cat((t, a.sin(), a.cos(), (2*a).sin(), (2*a).cos()), 1))
        cond = ctx + time[:, None]
        x = ctx + self.noise(z.unsqueeze(-1))
        for block in self.blocks:
            x = block(x, cond, rel, mask, z)
        return self.head(x).squeeze(-1)

    def forward(self, state, links, nodes, indices, rel, mask, z, t):
        return self.predict(self.graph(state, links, nodes, indices, rel), rel, mask, z, t)

    def draw(self, inputs, noise, steps):
        state, links, nodes, indices, rel, mask = inputs
        ctx = self.graph(state, links, nodes, indices, rel)
        z = noise
        for k in range(steps):
            t = z.new_full((z.shape[0], 1), k / steps)
            value = self.predict(ctx, rel, mask, z, t)
            # A binary endpoint predictor parameterizes the same linear-path
            # conditional velocity field E[(x1 - z) / (1-t) | state,z,t].
            v = (2 * value.sigmoid() - 1 - z) / (1 - t) if self.endpoint else value
            z = z + v / steps
        return z > 0
