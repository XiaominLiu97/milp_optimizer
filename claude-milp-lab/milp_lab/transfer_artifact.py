"""Freeze an offline accelerator; runtime never invokes an agent."""
import hashlib
from pathlib import Path
import shutil
from .storage import read_json,write_json,fingerprint
from .topology_overrides import SOURCE,extend_schema


def seal_bundle(root):
    root=Path(root)
    paths=[p for p in root.rglob('*') if p.is_file() and p.name!='manifest.json'
           and '__pycache__' not in p.parts and p.suffix!='.pyc']
    write_json(root/'manifest.json',{'version':1,'sha256':{
        str(p.relative_to(root)).replace('\\','/'):hashlib.sha256(p.read_bytes()).hexdigest() for p in paths}})


def build_bundle(source_run,destination):
    run=Path(source_run);root=Path(destination)
    frozen=read_json(run/'frozen_candidate.json')
    if not frozen['exact_training_passed']:raise ValueError('Source candidate not verified')
    candidate=run/frozen['candidate']
    if fingerprint(candidate)!=frozen['candidate_sha256']:raise ValueError('Source candidate changed')
    return assemble_bundle(run/'reference',candidate,root,frozen['recipes'])


def assemble_bundle(reference,candidate,root,recipes):
    """Stage an experiment. Building the files alone does not certify a release."""
    root.mkdir(parents=True,exist_ok=False)
    for label,source in [('reference',reference),('candidate',candidate)]:
        dest=root/label;dest.mkdir()
        for name in ('model.py','mapping.py','domain.json'):
            path=source/name
            if path.exists():shutil.copyfile(path,dest/name)
        path=dest/'model.py'
        path.write_text(path.read_text(encoding='utf-8')+SOURCE,encoding='utf-8')
        write_json(dest/'domain.json',extend_schema(read_json(dest/'domain.json')))
        write_json(dest/'settings.json',{})
    for name,source in [('runtime_worker.py','worker.py'),('scip_starts.py','scip_starts.py'),('scip_selector.py','scip_selector.py'),('solve.py','transfer_runtime.py')]:
        shutil.copyfile(Path(__file__).with_name(source),root/name)
    write_json(root/'policy.json',{'settings':{},'feature_envelope':{},'training_groups':[],
        'selection':'default until an offline parameter experiment passes both training and validation',
        'recipes':recipes,'source_candidate_sha256':fingerprint(candidate)})
    write_json(root/'schedule-bank.json',{'version':1,'entries':[]})
    (root/'requirements.txt').write_text('pyscipopt==6.3.0\njsonschema>=4\n',encoding='utf-8')
    seal_bundle(root)
    return root
