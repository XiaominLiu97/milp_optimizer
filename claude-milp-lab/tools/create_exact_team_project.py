"""Freeze the source-derived model and disjoint cases for the new exact team."""
from pathlib import Path
import copy
import hashlib
import json
import shutil
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from milp_lab.orchestrator import load_project
from milp_lab.storage import fingerprint, write_json

def main():
    source = ROOT/'examples/teccl_allgather'
    dest = ROOT/'examples/teccl_exact_team_v3'
    if dest.exists():
        load_project(dest)
        print('Existing exact team project retained')
        return
    dest.mkdir()
    for name in ('model.py','mapping.py','settings.json','domain.json','LICENSE.TECCL','SOURCE_PROVENANCE.json'):
        if (source/name).exists():
            shutil.copyfile(source/name, dest/name)
    def case(topology, horizon, early=False):
        tp = {'name':topology,'chassis':2 if topology=='NDv2' else 1,'chunk_size':0.0625}
        if topology == 'Mesh':
            tp['side_length'] = 3
        return {'id':f'{topology.lower()}-h{horizon}'+('-early' if early else ''), 'params':{
            'TopologyParams':tp, 'InstanceParams':{'collective':1,'num_chunks':1,'num_epochs':horizon,
            'objective_type':3,'solution_method':1,'epoch_type':2,'switch_copy':True,'switch_to_gpu_link_on':False},
            'use_one_less_epoch':early}}
    instances = {'train':[case('Mesh',6),case('NDv2',11)],
                 'validation':[case('Mesh',7),case('NDv2',11,True)],
                 'test':[case('Mesh',10),case('NDv2',14)]}
    write_json(dest/'instances.json', instances)
    write_json(dest/'params.json', instances['train'][1]['params'])
    write_json(dest/'regression.json', {'expected_status':'infeasible','instance':case('NDv2',10,True)})
    write_json(dest/'EXPERIMENT_PROVENANCE.json', {
        'source':'examples/teccl_allgather', 'source_hashes':fingerprint(source),
        'purpose':'Live methodology-guided reproduction; no seeded optimized implementation',
        'previously_seen_family':True,
        'holdout_scope':'Input-disjoint within this experiment; not an unseen-topology generalization claim',
        'reference_semantics':'Original switch 0, 15 endpoints, 210 nonlocal demands per chunk on NDv2 chassis=2'})
    load_project(dest)
    print('Created frozen exact-team project with six disjoint inputs and one infeasible regression')

if __name__ == '__main__':
    main()
