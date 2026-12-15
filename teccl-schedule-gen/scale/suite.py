"""Deterministic, sparse, single-chunk direct-link AllGather suite."""
import json
import random
from pathlib import Path

ROOT = Path(__file__).resolve().parent
OUT = ROOT / "results"
SIZES = (16,32,64)
NAMES = ("ring", "grid", "torus", "cube", "directed-A", "directed-B")


def graph(n, name):
    rows, cols = {16:(4,4), 32:(4,8), 64:(8,8)}[n]
    edges = set()
    seed = None
    if name == "ring" or name.startswith("directed"):
        for i in range(n):
            edges.update(((i,(i+1)%n), (i,(i-1)%n)))
    elif name in ("grid","torus"):
        for i in range(n):
            a,b = divmod(i,cols)
            for u,v in ((a-1,b),(a+1,b),(a,b-1),(a,b+1)):
                if name == "torus" or (0<=u<rows and 0<=v<cols):
                    edges.add((i,(u%rows)*cols+v%cols))
    elif name == "cube":
        for i in range(n):
            for k in range(n.bit_length()-1):
                edges.add((i,i^(1<<k)))
    else:
        raise ValueError(name)
    if name.startswith("directed"):
        seed = 20261214 + 10*n + int(name.endswith("B"))
        rng = random.Random(seed)
        dest = list(range(n))
        while True:
            rng.shuffle(dest)
            if all(i!=j and (i,j) not in edges for i,j in enumerate(dest)):
                break
        edges.update(enumerate(dest))
        links = [[i,j,1+int(rng.random()<.30),1+int(rng.random()<.25)] for i,j in sorted(edges)]
    else:
        links = [[i,j,1,1] for i,j in sorted(edges)]
    return dict(nodes=n, name=name, chunks=1, epoch_seconds=.000625, links=links, topology_seed=seed)


def suite():
    for n in SIZES:
        for name in NAMES:
            yield f"{n}-{name}", graph(n,name)


def write(path, obj):
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_suffix(".partial")
    temp.write_text(json.dumps(obj, ensure_ascii=False), encoding="utf-8")
    temp.replace(path)


def check(spec, plan):
    """Independent exact check of the direct-link integer TE-CCL constraints."""
    n = spec["nodes"]
    chunks = spec["chunks"]
    links = {(i,j):(cap,d) for i,j,cap,d in spec["links"]}
    arrival = {(i,i,c):0 for i in range(n) for c in range(chunks)}
    for t, slot in enumerate(plan):
        counts = {}
        for src, i,j,c in slot:
            cap,delay = links[i,j]
            counts[i,j] = counts.get((i,j),0) + 1
            if counts[i,j]>cap or arrival.get((src,i,c),t+1)>t or (src,j,c) in arrival:
                raise ValueError(f"Invalid send at {t}: {(src,i,j,c)}")
            arrival[src,j,c] = t+delay
    if len(arrival)!=n*n*chunks or max(arrival.values()) != len(plan):
        raise ValueError("Incomplete or wrong horizon")
    return len(arrival)-n*chunks
