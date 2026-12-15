"""Standalone offline-trained TECCL accelerator for new parameterized scenarios."""
import argparse
import hashlib
import json
import math
from pathlib import Path
import sys
import time
from jsonschema import validate
from runtime_worker import build_model,load_module,controlled_parameters,verify_solution,validate_settings,validate_values
from scip_starts import offer_initial_solution
from scip_selector import scenario_features,choose_profile


def read(path):
    return json.loads(Path(path).read_text(encoding='utf-8'),parse_constant=lambda v:(_ for _ in ()).throw(ValueError(v)))


def write(path,value):
    path=Path(path);path.parent.mkdir(parents=True,exist_ok=True)
    temp=path.with_suffix(path.suffix+'.tmp')
    temp.write_text(json.dumps(value,ensure_ascii=False,allow_nan=False,indent=2),encoding='utf-8')
    temp.replace(path)


def fingerprint(value):
    return hashlib.sha256(json.dumps(value,sort_keys=True,separators=(',',':'),allow_nan=False).encode()).hexdigest()


def features(meta,params):
    return scenario_features(meta,params)


def shape(meta,params):
    # Name-identity transfer only: no guessing source/GPU identities across sizes.
    return {'nodes':meta['nodes'],'switches':sorted(meta['switch_indices']),
            'chunks':params.get('InstanceParams',{}).get('num_chunks',1),'epochs':meta['num_epochs'],
            'objective':meta['objective_type']}


class Accelerator:
    def __init__(self,bundle=None,online_cache=None):
        self.root=Path(bundle or Path(__file__).resolve().parent).resolve()
        manifest=read(self.root/'manifest.json')
        for relative,expected in manifest['sha256'].items():
            path=(self.root/relative).resolve()
            if self.root not in path.parents or path.is_symlink() or hashlib.sha256(path.read_bytes()).hexdigest()!=expected:
                raise ValueError('Offline artifact checksum mismatch: '+relative)
        self.bundle_id=fingerprint(manifest)
        self.policy=read(self.root/'policy.json')
        self.selector_version_ok=True
        expected=self.policy.get('selector',{}).get('solver_version')
        if expected:
            from pyscipopt import Model
            probe=Model();probe.hideOutput()
            actual=f'{probe.getMajorVersion()}.{probe.getMinorVersion()}.{probe.getTechVersion()}'
            probe.freeProb();self.selector_version_ok=actual==expected
        self.bank=read(self.root/'schedule-bank.json')['entries']
        self.cache=Path(online_cache).resolve() if online_cache else None
        if self.cache and (self.cache==self.root or self.root in self.cache.parents):
            raise ValueError('Online cache must be outside the frozen artifact')
        if self.cache and self.cache.exists():
            data=read(self.cache)
            if data.get('bundle_id')==self.bundle_id:self.bank+=data.get('entries',[])
        self.bank=list({e['id']:e for e in self.bank if isinstance(e,dict) and {'id','shape','features','values'}<=set(e)}.values())[-64:]
        self.schema=read(self.root/'reference/domain.json')
        self.module=load_module(self.root/'candidate/model.py')
        saved=sys.modules.get('model');sys.modules['model']=self.module
        try:self.mapper=load_module(self.root/'candidate/mapping.py')
        finally:
            if saved is None:sys.modules.pop('model',None)
            else:sys.modules['model']=saved

    def choose_settings(self,vector):
        if self.policy.get('selector'):
            if not self.selector_version_ok:return {},'solver_version_mismatch'
            decision=choose_profile(self.policy['selector'],vector)
            return validate_settings(decision['settings']),decision['reason']
        settings=validate_settings(self.policy['settings'])
        if not settings:return {},'default_no_profile_certified'
        if self.policy.get('applicability')=='validated_global':
            return settings,'global_profile_passed_topology_validation'
        envelope=self.policy['feature_envelope']
        if not envelope or any(k not in vector or not bounds[0]<=vector[k]<=bounds[1] for k,bounds in envelope.items()):
            return {},'outside_offline_feature_range'
        return settings,'offline_profile_within_feature_range'

    def solve(self,params,time_limit=30,seed=0,mode='accelerated',settings_override=None,remember=False,warm_start='auto',experiment=None):
        start=time.perf_counter()
        if mode not in ('original','optimized_cold','accelerated'):raise ValueError('Unknown solve mode')
        if warm_start not in ('auto','always','off'):raise ValueError('Unknown warm-start policy')
        if type(time_limit) not in (int,float) or not math.isfinite(time_limit) or time_limit<=0:raise ValueError('Invalid time limit')
        if type(seed) is not int or not 0<=seed<2**31:raise ValueError('Invalid seed')
        params=json.loads(json.dumps(params,allow_nan=False));validate(params,self.schema)
        meta=self.module.describe(params);vector=features(meta,params)
        selection_start=time.perf_counter()
        if self.policy.get('selector',{}).get('version')==3:
            dt=meta['epoch_duration']
            links=[]
            for i,row in enumerate(meta['capacity']):
                for j,cap in enumerate(row):
                    if cap<=0:continue
                    a=meta['alpha'][i][j]/dt
                    w=math.ceil(1/(cap*dt))
                    links.append([i,j,math.ceil(a) if a>vector['alpha_threshold'] else 0,w,math.floor(w*cap*dt)])
            vector['discrete']=fingerprint([meta['switch_indices'],links])
        if experiment is not None:
            decision=experiment
            settings,reason=validate_settings(decision['settings']),'offline_factorial'
        elif mode=='accelerated' and self.policy.get('selector'):
            decision=choose_profile(self.policy['selector'],vector) if self.selector_version_ok else {
                'profile':'default','settings':{},'reason':'solver_version_mismatch'}
            settings,reason=validate_settings(decision['settings']),decision['reason']
        else:
            settings,reason=self.choose_settings(vector) if mode=='accelerated' else ({},'default_control')
            decision={'profile':'legacy' if settings else 'default','reason':reason}
        if settings_override is not None:
            settings=validate_settings(settings_override);reason='explicit_offline_experiment'
            decision={'profile':'explicit_override','reason':reason}
        arrival=self.policy.get('arrival_policy')
        if (arrival and self.selector_version_ok and experiment is None and mode=='accelerated'
                and settings_override is None and vector['switches']==0 and vector['objective']==3
                and not vector['symmetry'] and not vector['one_less_epoch']
                and 1<=vector['chunks']<=5 and 8<=vector['epochs']<=13 and vector['nodes'] in (4,8,9)
                and all(row[i]<=0 for i,row in enumerate(meta['capacity']))):
            decision=dict(profile=arrival,settings=settings,formulation='arrival',
                          operators=['heur'] if arrival=='arrival.heur' else [])
            reason='frozen_arrival_projection'
        evo=self.policy.get('evolution')
        if (evo and experiment is None and self.selector_version_ok and mode=='accelerated'
                and settings_override is None and vector['objective']==3 and not vector['symmetry']
                and not vector['one_less_epoch'] and vector['nodes']-vector['switches']>1
                and all(row[i]<=0 for i,row in enumerate(meta['capacity']))
                and 1<=vector['chunks']<=5 and 6<=vector['epochs']<=14
                and vector['switch_copy'] and not vector['switch_to_gpu_link_on']
                and meta['topology'] in ('Mesh','DGX1','NDv2','DGX2')):
            decision={**evo,'settings':settings}
            reason='evolved_inventory'
        selection_seconds=time.perf_counter()-selection_start
        original=mode=='original' or decision.get('formulation')=='reference'
        folder=self.root/('reference' if original else 'candidate')
        projection=not original and decision.get('formulation')=='arrival'
        compact=not original and decision.get('formulation')=='inventory'
        model_stats={}
        if compact and decision.get('codesign'):
            model,lift,removed,model_stats=load_module(self.root/'joint_inventory.py').build(meta,params,self.policy['generations'][decision['generation']])
        elif compact:
            model,lift,removed=load_module(self.root/'compact_inventory.py').build(meta,params)
        elif projection:
            project=load_module(self.root/'arrival_projection.py')
            model,lift,removed=project.build(meta,params,self.policy['programs'])
        else:
            model=build_model(folder,params)
        plugin=None
        op_stats={}
        attempts=[];accepted=False;bank_entry=None
        try:
            for key,value in settings.items():model.setParam(key,value)
            if decision.get('callback'):
                plugin=load_module(self.root/'scores.py')
                plugin.configure(model,params)
            controlled_parameters(model,time_limit=time_limit,gap_limit=0,seed=seed)
            if decision.get('generation') and decision.get('operators'):
                implementation=load_module(self.root/'codesign_callbacks.py')
                op_stats=implementation.install(model,params,meta,self.policy['generations'][decision['generation']],decision['operators'])
            elif decision.get('operators'):
                implementation=load_module(self.root/'teccl_plugins.py')
                op_stats=implementation.install(model,params,meta,self.policy['programs'],decision['operators'])
            variables=model.getVars(transformed=False)
            names={v.name for v in variables}
            original_conss=model.getNConss()
            warm_reason='disabled' if warm_start=='off' else 'no_valid_compatible_schedule'
            if mode=='accelerated' and warm_start!='off' and not original and not projection and not compact:
                candidates=[e for e in self.bank if e['shape']==shape(meta,params)]
                if warm_start=='auto':
                    threshold=self.policy.get('warm_start_min_source_seconds',1.0)
                    eligible=[e for e in candidates if e.get('source_solve_seconds',0)>=threshold]
                    if candidates and not eligible:warm_reason='skipped_fast_source_to_avoid_validation_overhead'
                    candidates=eligible
                # Prioritize close actual link capacity/latency, not topology names.
                def distance(entry):
                    return sum(abs(vector[k]-entry['features'].get(k,vector[k]))/max(1,abs(vector[k])) for k in vector if k!='discrete')
                for entry in sorted(candidates,key=distance)[:3]:
                    try:values=validate_values(entry['values'],names)
                    except (ValueError,TypeError):
                        attempts.append({'source':entry['id'],'accepted':False,'reason':'invalid_or_incompatible_values'});continue
                    # Verify in the NEW reference before offering any incumbent.
                    mapped=self.mapper.map_solution(params,values)
                    probe=model.createOrigSol()
                    try:
                        for var in variables:model.setSolVal(probe,var,values[var.name])
                        objective=model.getSolObjVal(probe,original=True)
                    finally:model.freeSol(probe)
                    valid,_,errors=verify_solution(self.root/'reference',params,mapped,objective,model.getObjectiveSense())
                    if not valid or errors:
                        attempts.append({'source':entry['id'],'accepted':False,'reason':'infeasible_in_new_scenario'});continue
                    offered=offer_initial_solution(model,values)
                    attempts.append({'source':entry['id'],**offered})
                    if offered['accepted']:accepted=True;break
            preparation=time.perf_counter()-start
            model.optimize()
            result={'status':str(model.getStatus()),'mode':mode,'seed':seed,'features':vector,
                'effective_topology':meta,'effective_topology_sha256':fingerprint(meta),'settings':settings,'policy_reason':reason,
                'selection':decision,'selection_seconds':selection_seconds,
                'warm_start':{'accepted':accepted,'attempts':attempts,
                              'reason':'stored' if accepted else warm_reason,'policy':warm_start},
                'preparation_seconds':preparation,'solve_seconds':model.getSolvingTime(),
                'nodes':model.getNNodes(),'depth':model.getMaxDepth(),'n_vars':len(variables),'n_cons':original_conss,
                'formulation':'inventory' if compact else 'arrival' if projection else folder.name,'lp_iterations':model.getNLPIterations(),
                'primal_bound':model.getPrimalbound(),'dual_bound':model.getDualbound(),
                'policy_stats':dict(plugin.MILP_EVO_STATS) if plugin else {},
                'operator_stats':op_stats,'model_stats':model_stats,
                'feasible':False,'objective':None,'gap':None,'verification_errors':[]}
            if projection or compact:result['early_flows_removed']=removed
            if model.getNSols():
                sol=model.getBestSol();objective=model.getSolObjVal(sol,original=True)
                values={v.name:model.getSolVal(sol,v) for v in variables}
                if projection or compact:values=lift(values)
                mapped=values if original else self.mapper.map_solution(params,values)
                valid,reference_value,errors=verify_solution(self.root/'reference',params,mapped,objective,model.getObjectiveSense())
                result.update(feasible=valid,objective=objective,original_objective=reference_value,gap=model.getGap(),verification_errors=errors)
                if valid and not errors and mode!='original':
                    bank_entry={'id':fingerprint(params),'params':params,'shape':shape(meta,params),'features':vector,
                        'effective_topology_sha256':fingerprint(meta),'values':values,
                        'source_solve_seconds':result['solve_seconds'],
                        'source':'verified offline or prior production solve; never assumed optimal for a new scenario'}
                    result['schedule']=[{'src':int(s),'via':int(i),'dst':int(j),'chunk':int(c),'epoch':int(k)}
                        for name,value in values.items() if name.startswith('flow_') and value>.5
                        for _,s,i,j,c,k in [name.split('_')]]
            result['pipeline_seconds']=time.perf_counter()-start
        finally:model.freeProb()
        if original:bank_entry=None
        if remember and bank_entry is not None:
            self.bank=[e for e in self.bank if e['id']!=bank_entry['id']]+[bank_entry]
            self.bank=self.bank[-64:]
            if self.cache:write(self.cache,{'bundle_id':self.bundle_id,'entries':self.bank})
        return result,bank_entry


def main():
    p=argparse.ArgumentParser(description='Frozen TECCL accelerator; no API key or agent required')
    p.add_argument('--input',type=Path,required=True);p.add_argument('--output',type=Path,required=True)
    p.add_argument('--time-limit',type=float,default=30);p.add_argument('--seed',type=int,default=0)
    p.add_argument('--cache',type=Path);p.add_argument('--mode',choices=['original','optimized_cold','accelerated'],default='accelerated')
    p.add_argument('--warm-start',choices=['auto','always','off'],default='auto')
    a=p.parse_args();accelerator=Accelerator(online_cache=a.cache)
    result,_=accelerator.solve(read(a.input),a.time_limit,a.seed,mode=a.mode,remember=bool(a.cache),warm_start=a.warm_start)
    write(a.output,result)
    print(json.dumps({k:result[k] for k in ('status','feasible','objective','solve_seconds','pipeline_seconds','warm_start','policy_reason')},ensure_ascii=False))

if __name__=='__main__':main()
