"""Compare direct schedules at the first horizon only. No SCIP or retries."""
import hashlib
import json
import torch
from simulator import Network, replay
from scale.suite import check
from value.benchmark import instances
from .model import Batch, Graph, OUT, load
from .sample import sample


def evaluate(net, graph, p):
    y = (p > .5).astype(int)
    residual = graph.a @ y - graph.b
    demand = residual[:graph.nd]
    other = residual[graph.nd:]
    info = dict(ok=bool(graph.feasible(y)), missing=int((demand < 0).sum()),
                duplicate=int((demand > 0).sum()), other=int((other > 0).sum()))
    if info['ok']:
        plan = graph.decode(y)
        check(net.spec, plan)
        replay(net, plan)
        info['slots'] = len(plan)
    return info


def reference(key, spec, h, digest, temp):
    # Only reuse the first attempt of an identical verified experiment.
    path = OUT / 'verified' / (key + '.json')
    if not path.exists():
        return None
    saved = json.loads(path.read_text())
    cfg = saved['config']
    if saved['spec'] != spec or any(cfg[k] != v for k, v in
            dict(fmip=digest, seed=42, steps=12, samples=10, temperature=temp).items()):
        return None
    attempts = [rep[0] for rep in saved['results']['raw']['records']]
    assert all(a['h'] == h and a['raw_ok'] == attempts[0]['raw_ok'] for a in attempts)
    return attempts[0]['raw_ok']


def main():
    torch.set_num_threads(1)
    selected = OUT / 'selected.pt'
    cfg = json.loads((OUT / 'selection.json').read_text())
    digest = hashlib.sha256(selected.read_bytes()).hexdigest()
    assert cfg['sha256'] == digest
    temp = cfg['temperature']
    model = load(selected)
    rows = []
    path = OUT / 'one_step.json'

    def save():
        path.write_text(json.dumps(dict(sha256=digest, temperature=temp, seed=42,
            horizon='network lower bound', cases=rows), indent=2))

    for split, key, spec, opt in instances(False):
        net = Network(spec)
        g = Graph(net, net.lower)
        b = Batch([g])
        row = dict(key=key, split=split, h=net.lower, optimum=opt, variables=len(g.moves))
        for name, temperature in [('direct', None), ('guided', temp)]:
            torch.manual_seed(42)
            row[name] = evaluate(net, g, sample(model, b, temperature, steps=1))
        row['guided12'] = reference(key, spec, net.lower, digest, temp)
        rows.append(row)
        if len(rows) % 8 == 0:
            print(len(rows), 'direct, guided:', *(sum(r[k]['ok'] for r in rows)
                                                    for k in ('direct', 'guided')))
            save()

    for row, (_, key, spec, _) in zip(rows, instances(False)):
        assert row['key'] == key
        if row['guided12'] is None or key == 'benchmark-1':
            net = Network(spec)
            g = Graph(net, net.lower)
            torch.manual_seed(42)
            result = evaluate(net, g, sample(model, Batch([g]), temp))
            assert row['guided12'] in (None, result['ok'])
            row['guided12'] = result['ok']
            print(key, '12 steps:', result['ok'])
            save()
    print('12-step feasible:', sum(r['guided12'] for r in rows))


if __name__ == '__main__':
    main()
