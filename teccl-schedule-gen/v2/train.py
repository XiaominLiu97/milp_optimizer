"""Train a conditional joint flow from verified TE-CCL trajectories."""
import argparse
import json
import time
from pathlib import Path

import torch

from .data import batch, demonstrations, read
from .model import JointFlow


def objective(model, values):
    *inputs, y = values
    rel, mask = inputs[-2:]
    eps = torch.randn_like(y)
    t = torch.distributions.Beta(1.5, 1.).sample((len(y), 1))
    if model.endpoint:
        t = torch.where(torch.rand_like(t) < .18, 0., t)
    z = (1 - t) * eps + t * y
    v = model(*inputs, z, t)
    if model.endpoint:
        prob = v.sigmoid() * mask
        label = ((y+1)/2) * mask
        loss = torch.nn.functional.binary_cross_entropy_with_logits(v, label, reduction="none")
        # Regularize predicted group occupancies and penalize excess probability mass.
        ids = inputs[3]
        b = torch.arange(len(y))[:, None]
        cap = inputs[1][b, ids[..., 1], ids[..., 2], 0]
        limits = torch.stack((cap, torch.ones_like(cap)), -1)
        groups = rel[..., :2]
        count = groups.sum(2).clamp_min(1.)
        occ = (groups * prob[:, None, :, None]).sum(2)
        truth = (groups * label[:, None, :, None]).sum(2)
        consistency = ((occ-truth).square() + 2 * (occ-limits).relu().square()) / count
        fm = ((prob-label)*2 / (1-t).clamp_min(.25)).square()
        return ((loss*mask + .2*fm).sum() + consistency.sum()) / mask.sum()
    err = (v - (y - eps)) * mask
    # Joint auxiliary loss for the predicted endpoint's link and demand totals.
    # No capacity decisions are made by the loss or by the simulator.
    totals = (rel[..., :2] * (err * (1 - t))[:, None, :, None]).sum(2)
    count = rel[..., :2].sum(2).clamp_min(1.)
    return (err.square().sum() + 0.5 * (totals.square() / count).sum()) / mask.sum()


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--data", type=Path, default=Path("data"))
    parser.add_argument("--out", type=Path, default=Path("v2/outputs"))
    parser.add_argument("--epochs", type=int, default=60)
    parser.add_argument("--seed", type=int, default=42)
    parser.add_argument("--threads", type=int, default=4)
    parser.add_argument("--batch", type=int, default=48)
    parser.add_argument("--extra", type=Path)
    parser.add_argument("--endpoint", action="store_true")
    args = parser.parse_args()
    torch.set_num_threads(args.threads)
    torch.manual_seed(args.seed)
    train, val = [read(args.data, split) for split in ("train", "val")]
    if args.extra:
        train.extend(read(args.extra, "train"))
    if len({r["graph"] for r in train}) != len(train):
        raise ValueError("Duplicate training graph")
    if {r["graph"] for r in train} & {r["graph"] for r in val}:
        raise ValueError("Overlap")
    train, val = demonstrations(train), demonstrations(val)
    model = JointFlow(endpoint=args.endpoint)
    optimizer = torch.optim.AdamW(model.parameters(), lr=0.0016, weight_decay=.0001)
    decay = torch.optim.lr_scheduler.CosineAnnealingLR(optimizer, args.epochs, eta_min=.00015)
    args.out.mkdir(parents=True, exist_ok=False)
    info = dict(**vars(args), torch=str(torch.__version__), params=sum(w.numel() for w in model.parameters()),
                train_states=len(train), val_states=len(val), actions=sum(len(a[2]) for a in train))
    print(info)
    (args.out / "config.json").write_text(json.dumps(info, default=str, indent=2))
    history = []
    start = time.perf_counter()
    val.sort(key=lambda v: len(v[2]))
    validation = [batch(val[k:k+args.batch]) for k in range(0, len(val), args.batch)]
    for epoch in range(1, args.epochs + 1):
        # Bucket by token count, randomize both membership and batch order.
        noise = torch.rand(len(train)).tolist()
        ids = sorted(range(len(train)), key=lambda i: len(train[i][2]) + 8 * noise[i])
        groups = [ids[k:k+args.batch] for k in range(0, len(ids), args.batch)]
        model.train()
        losses = []
        for k in torch.randperm(len(groups)).tolist():
            data = batch([train[i] for i in groups[k]])
            optimizer.zero_grad(set_to_none=True)
            loss = objective(model, data)
            loss.backward()
            torch.nn.utils.clip_grad_norm_(model.parameters(), 1., error_if_nonfinite=True)
            optimizer.step()
            losses.append(loss.item())
        decay.step()
        model.eval()
        with torch.no_grad(), torch.random.fork_rng(devices=[]):
            torch.manual_seed(args.seed + 10000)
            scores = [objective(model, v).item() for v in validation for _ in range(4)]
        row = dict(epoch=epoch, train=sum(losses)/len(losses), val=sum(scores)/len(scores),
                   seconds=time.perf_counter()-start)
        history.append(row)
        if epoch == 1 or epoch % 10 == 0 or epoch == args.epochs:
            print(row, flush=True)
            torch.save(dict(weights=model.state_dict(), endpoint=model.endpoint), args.out / f"epoch{epoch}.pt")
            (args.out / "history.json").write_text(json.dumps(history, indent=2))


if __name__ == "__main__":
    main()
