"""Create a new immutable dataset; never relabel old instance-level experiments."""
from pathlib import Path
import shutil
import sys

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
from milp_lab.dataset_split import instance_digest, topology_groups, validate_protocol
from milp_lab.storage import fingerprint, read_json, write_json
from milp_lab.orchestrator import load_project

def make_instances():
    result={}
    for split,topology in [('train','Mesh'),('validation','DGX1'),('test','DGX2')]:
        rows=[]
        for horizon in (6,8,10):
            tp=dict(name=topology,chassis=2 if topology=='DGX2' else 1,chunk_size=.0625)
            if topology=='Mesh':tp['side_length']=3
            rows.append(dict(id=f'{split}-{topology.lower()}-h{horizon}',params={
                'TopologyParams':tp,'InstanceParams':dict(collective=1,num_chunks=1,
                    num_epochs=horizon,objective_type=3,solution_method=1,epoch_type=2,
                    switch_copy=True,switch_to_gpu_link_on=False),'use_one_less_epoch':False}))
        result[split]=rows
    return result

def create(root=ROOT):
    source=root/'examples/teccl_allgather'
    destination=root/'examples/teccl_topology_split_v1'
    if destination.exists():
        instances=load_project(destination)
        validate_protocol(destination,instances)
        print('Existing frozen topology dataset retained')
        return destination
    destination.mkdir()
    for name in ('model.py','mapping.py','settings.json','domain.json','LICENSE.TECCL','SOURCE_PROVENANCE.json'):
        if (source/name).is_file():shutil.copyfile(source/name,destination/name)
    instances=make_instances()
    write_json(destination/'instances.json',instances)
    write_json(destination/'params.json',instances['train'][0]['params'])
    write_json(destination/'split_protocol.json',dict(version=1,
        name='topology-family-holdout-v1',group_by='TopologyParams.name',
        groups=topology_groups(instances),instances_sha256=instance_digest(instances),
        counts={k:len(v) for k,v in instances.items()},
        proposal_instances='train only',validation_usage='controller selection; detailed feedback withheld from agents',
        test_usage='evaluate once after candidate selection; no optimization after test',
        seeded=False,source_topologies_visible=True,
        claim_scope='Topology families are disjoint within this run. Model constructors are visible; families may be known from prior work.'))
    write_json(destination/'EXPERIMENT_PROVENANCE.json',dict(source='examples/teccl_allgather',
        source_hashes=fingerprint(source),purpose='New topology-family split; no prior optimized candidate seed',
        historical_runs_unchanged=True,not_a_claim_of_globally_unseen_topology=True))
    load_project(destination)
    print('Frozen topology split: train Mesh / validation DGX1 / test DGX2; three horizons per split')
    return destination

if __name__=='__main__':create()
