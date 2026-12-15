"""Post-hoc validation, not included in scheduling time."""
import gc
import hashlib
import json
from simulator import Network, State, replay
from verify import verify
from .suite import suite, OUT, check, write
from .certify import lower_bound


def audit(key, spec):
    file=OUT/"flow42"/(key+".json")
    raw=file.read_bytes()
    item=json.loads(raw)
    proof=json.loads((OUT/"proof"/(key+".json")).read_text())
    net=Network(spec)
    if item["spec"]!=spec or proof["spec"]!=spec or proof["lower"]!=lower_bound(spec):
        raise RuntimeError("Invalid inputs")
    if len(proof["schedule"])!=proof["lower"]:
        raise RuntimeError("Not a certificate")
    check(spec, proof["schedule"])
    replay(net,proof["schedule"])
    plan=item["flow"]["schedule"]
    deliveries=check(spec,plan)
    verify(net, plan)
    counts=[]
    st=State(net)
    for actions in plan:
        counts.append(len(st.candidates()))
        st.step(actions)
    if not st.done or len(plan)<proof["lower"]:
        raise RuntimeError("Invalid rollout")
    result=dict(scip_checked=True, deliveries=deliveries, candidate_counts=counts,peak=max(counts),
                attention_pairs=sum(x*x for x in counts),optimal_slots=proof["lower"],
                flow_sha256=hashlib.sha256(raw).hexdigest())
    write(OUT/"verified"/(key+".json"),result)
    print(key,deliveries,max(counts),len(plan),proof["lower"],flush=True)


if __name__=="__main__":
    for key,spec in suite():
        saved=OUT/"verified"/(key+".json")
        source=OUT/"flow42"/(key+".json")
        if not source.exists():
            print("Pending",key)
            continue
        if saved.exists() and json.loads(saved.read_text())["flow_sha256"]==hashlib.sha256(source.read_bytes()).hexdigest():
            continue
        audit(key,spec)
        gc.collect()
