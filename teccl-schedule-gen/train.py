"""Train on expert states. Select weights exclusively by validation rollouts."""
import argparse
import json
import time
from pathlib import Path

import numpy as np

from policy import Policy, examples, initialize, loss_grad, read_split, training_batch
from simulator import Network, rollout


def fit(args, kind, train, val, validation):
    start = time.perf_counter()
    rng = np.random.default_rng(args.seed)
    mean = train[0].mean(0)
    scale = np.maximum(train[0].std(0), .05)

    def normalize(batch):
        return ((batch[0] - mean) / scale, *batch[1:])

    train = normalize(train)
    vx, vy = training_batch(normalize(val), kind, np.random.default_rng(args.seed))
    params = initialize(vx.shape[1], rng)
    m = [np.zeros_like(w) for w in params]
    v = [np.zeros_like(w) for w in params]
    step, best, history = 0, (np.inf, np.inf), []
    for epoch in range(1, args.epochs + 1):
        x, y = training_batch(train, kind, rng)
        order = rng.permutation(len(y))
        total = 0
        for idx in range(0, len(y), args.batch):
            ids = order[idx:idx + args.batch]
            loss, grads = loss_grad(params, x[ids], y[ids], kind)
            total += loss * len(ids)
            step += 1
            for w, g, first, second in zip(params, grads, m, v):
                first *= .9
                first += .1 * g
                second *= .999
                second += .001 * g * g
                w -= args.lr * (first / (1 - .9**step)) / (np.sqrt(second / (1 - .999**step)) + 1e-8)
        val_loss = loss_grad(params, vx, vy, kind)[0]
        record = dict(epoch=epoch, train_loss=total / len(y), val_loss=val_loss)
        if epoch == 1 or epoch % 5 == 0 or epoch == args.epochs:
            policy = Policy(kind, params, mean, scale, args.seed)
            gaps = []
            for r in validation:
                slots = len(rollout(Network(r["spec"]), policy))
                gaps.append(slots / len(r["schedule"]) - 1)
            gap = float(np.mean(gaps))
            record["val_gap"] = gap
            if (gap, val_loss) < best:
                best = gap, val_loss
                policy.save(args.out / f"{kind}.npz", epoch)
            print(f"{kind} epoch={epoch} train={record['train_loss']:.4f} val={val_loss:.4f} gap={gap:.2%}")
        history.append(record)
    report = dict(history=history, seconds=time.perf_counter() - start)
    (args.out / f"{kind}.json").write_text(json.dumps(report, indent=2))


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--data", type=Path, default=Path("data"))
    parser.add_argument("--out", type=Path, default=Path("runs"))
    parser.add_argument("--kind", choices=["bc", "flow", "both"], default="both")
    parser.add_argument("--epochs", type=int, default=40)
    parser.add_argument("--lr", type=float, default=.002)
    parser.add_argument("--batch", type=int, default=256)
    parser.add_argument("--seed", type=int, default=42)
    args = parser.parse_args()
    if min(args.epochs, args.batch, args.lr) <= 0:
        parser.error("epochs, batch and lr must be positive")
    training, validation = [read_split(args.data, split) for split in ("train", "val")]
    if {r["graph"] for r in training} & {r["graph"] for r in validation}:
        raise ValueError("Graph leakage")
    train, val = examples(training), examples(validation)
    args.out.mkdir(parents=True, exist_ok=False)
    stats = dict(train_candidates=len(train[1]), train_sends=int(train[1].sum()),
                 train_slots=sum(len(r["schedule"]) for r in training), val_candidates=len(val[1]))
    print(stats)
    (args.out / "config.json").write_text(json.dumps({**vars(args), **stats}, default=str, indent=2))
    for kind in (["bc", "flow"] if args.kind == "both" else [args.kind]):
        fit(args, kind, train, val, validation)


if __name__ == "__main__":
    main()
