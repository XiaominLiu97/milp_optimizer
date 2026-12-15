"""Optional frozen topology-family holdout contract for TECCL experiments."""
import copy
import hashlib
import json
from pathlib import Path

SPLITS = ('train','validation','test')

def instance_digest(instances):
    return hashlib.sha256(json.dumps(instances,sort_keys=True,separators=(',',':'),
                                     ensure_ascii=False,allow_nan=False).encode()).hexdigest()

def topology_groups(instances):
    groups={}
    for split in SPLITS:
        families=set()
        for row in instances[split]:
            name=row.get('params',{}).get('TopologyParams',{}).get('name')
            if not isinstance(name,str) or not name:
                raise ValueError('Topology split requires an explicit TopologyParams.name')
            families.add(name)
        groups[split]=sorted(families)
    return groups

def validate_protocol(project,instances):
    path=Path(project)/'split_protocol.json'
    if not path.exists():
        return None
    if path.is_symlink():
        raise ValueError('Split protocol must be a regular file')
    value=json.loads(path.read_text(encoding='utf-8-sig'))
    if value.get('version')!=1 or value.get('group_by')!='TopologyParams.name':
        raise ValueError('Unsupported dataset split protocol')
    groups=topology_groups(instances)
    for i,split in enumerate(SPLITS):
        for other in SPLITS[i+1:]:
            overlap=set(groups[split])&set(groups[other])
            if overlap:
                raise ValueError(f'Topology leakage between {split} and {other}: {sorted(overlap)}')
    if value.get('groups')!=groups:
        raise ValueError('Declared topology groups do not match instances.json')
    if value.get('instances_sha256')!=instance_digest(instances):
        raise ValueError('Frozen dataset changed; create a new dataset version')
    if (Path(project)/'seed_candidate').exists():
        raise ValueError('Topology holdout experiments must start without a historical candidate seed')
    return value

def training_feedback(context):
    """Hide held-out measurement details while preserving training feedback.

    Validation still selects a champion, an indirect selection signal. This is
    not a claim that validation is an untouched test set. Test stays final-only.
    """
    result=copy.deepcopy(context)
    for row in result.get('history',[]):
        if isinstance(row,dict):
            row.pop('validation',None)
            row.pop('test',None)
            if row.get('stage')=='review_or_validation':
                row['error']='Review or selection failed; held-out details withheld'
    if isinstance(result.get('loop_state'),dict):
        result['loop_state'].pop('champion_validation_speedup',None)
    result.pop('release',None)
    return result
