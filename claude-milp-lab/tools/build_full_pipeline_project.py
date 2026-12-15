"""Create the unified family split without changing source-bound MILP code."""
from pathlib import Path
import shutil
import sys
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from milp_lab.storage import read_json,write_json
from milp_lab.dataset_split import instance_digest,topology_groups

ROOT=Path(__file__).resolve().parents[1]


def main():
    source=ROOT/'examples/teccl_topology_split_v1';dest=ROOT/'examples/teccl_full_pipeline_v1'
    dest.mkdir(parents=True,exist_ok=True)
    for name in ('model.py','mapping.py','domain.json','settings.json','solver.py'):
        if (source/name).exists():shutil.copyfile(source/name,dest/name)
    original=read_json(source/'instances.json')
    training=original['train']+original['validation']
    for c in training:c['id']='training-'+c['id']
    validation=[{'id':f'validation-ndv2-h{h}','params':{
        'TopologyParams':{'name':'NDv2','chassis':1,'chunk_size':.0625},
        'InstanceParams':{'num_chunks':1,'num_epochs':h,'objective_type':3,'solution_method':1,'epoch_type':3,'epoch_duration':.005}}} for h in (6,8,10)]
    instances={'train':training,'validation':validation,'test':original['test']}
    write_json(dest/'instances.json',instances)
    write_json(dest/'split_protocol.json',{'version':1,'name':'full-pipeline-topology-family-v1','group_by':'TopologyParams.name',
        'groups':topology_groups(instances),'instances_sha256':instance_digest(instances),
        'counts':{k:len(v) for k,v in instances.items()},'proposal_instances':'train only',
        'validation_usage':'Deferred to complete pipeline after selector freeze',
        'test_usage':'Deferred to complete pipeline; no tuning after final tests','source_topologies_visible':True})
    team=read_json(ROOT/'teams/exact-recipes.json')
    team['name']='TECCL 完整离线优化团队'
    for node in team['nodes']:
        node['prompt']+='\nFull-pipeline contract: use only supplied training evidence. The controller runs the broad parameter search and feature-selector calibration after the MILP stage. Treat deployment as pending until the final pipeline release. The reporter summarizes completed stages without modifying artifacts or selection rules.'
    write_json(ROOT/'teams/full-pipeline.json',team)
    write_json(ROOT/'teams/full-active.json',{'project':'examples/teccl_full_pipeline_v1','team':'teams/full-pipeline.json',
        'live_config':'teams/exact-recipes.live.json','full_config':'teams/exact-recipes.config.json'})


if __name__=='__main__':main()
