"""Loopback dashboard for persisted exact-team evidence and bounded live runs.

Uses only the standard library; the Windows gateway launcher owns credentials.
No source, credentials, or model solutions are accepted over HTTP.
"""
from datetime import datetime, timezone
import difflib
from functools import lru_cache
import hmac
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import mimetypes
import os
from pathlib import Path
import re
import secrets
import shutil
import subprocess
import threading
from urllib.parse import unquote, urlsplit

ID = re.compile(r'^[A-Za-z0-9][A-Za-z0-9_.-]{0,159}$')
ROW_KEYS = ('instance_id','seed','status','objective','gap','solve_time','process_wall_time',
            'feasible','verification_errors','error','n_nodes','primal_bound','dual_bound')
SOURCE_FILES = ('model.py','mapping.py','solver.py','settings.json')

@lru_cache(maxsize=96)
def _json_cached(path, modified, size):
    return json.loads(Path(path).read_text(encoding='utf-8-sig'))

def read(path, default=None, limit=32_000_000):
    try:
        if path.is_symlink() or not path.is_file():
            return default
        stat = path.stat()
        if stat.st_size > limit:
            return default
        return _json_cached(str(path),stat.st_mtime_ns,stat.st_size)
    except (ValueError,OSError):
        return default

def safe_path(root, *parts):
    path = root.joinpath(*parts)
    path.resolve().relative_to(root.resolve())
    for parent in (path,*path.parents):
        if parent == root.parent:
            break
        if parent.is_symlink():
            raise ValueError('Symbolic links are not supported')
    return path

def text_file(path, limit=160_000, *, log_encoding=False):
    try:
        if path.is_file() and not path.is_symlink() and path.stat().st_size <= limit:
            try:
                return path.read_text(encoding='utf-8-sig')
            except UnicodeDecodeError:
                if log_encoding:
                    return path.read_bytes().decode('gb18030',errors='replace')
                return ''
    except OSError:
        pass
    return ''

def events_at(run):
    path = run/'events.jsonl'
    if not path.is_file() or path.is_symlink():
        return []
    with path.open('rb') as stream:
        stream.seek(max(0,path.stat().st_size-600_000))
        lines = stream.read().decode('utf-8',errors='replace').splitlines()
    result = []
    for line in lines:
        try:
            item = json.loads(line)
            if isinstance(item,dict):
                result.append({k:item[k] for k in ('kind','timestamp','name','node_id','role','message','status',
                    'round_id','stage','split','step','total','passed_training_checks','reason') if k in item})
        except ValueError:
            pass
    return result[-600:]

def dataset_info(directory):
    instances=read(directory/'instances.json',{}) or {}
    groups={split:sorted({r.get('params',{}).get('TopologyParams',{}).get('name','unknown')
                         for r in instances.get(split,[])}) for split in ('train','validation','test')}
    nonempty=all(groups.values())
    disjoint=nonempty and all(not(set(groups[a])&set(groups[b]))
        for a,b in (('train','validation'),('train','test'),('validation','test')))
    protocol=read(directory/'split_protocol.json',{}) or {}
    return dict(groups=groups,topology_disjoint=disjoint,protocol=protocol.get('name'),
        counts={k:len(instances.get(k,[])) for k in groups},
        horizons={k:sorted({r.get('params',{}).get('InstanceParams',{}).get('num_epochs',0)
                           for r in instances.get(k,[])}) for k in groups})

class Monitor:
    def __init__(self,root):
        self.root = Path(root).resolve()
        self.runs = self.root/'runs/exact-team'
        self.token = secrets.token_urlsafe(32)
        self.lock = threading.Lock()
        self.process = None
        self.started = None
        self.output = self.root/'.local/exact-monitor-run.log'

    def run_path(self,identifier):
        if not ID.fullmatch(identifier):
            raise ValueError('Invalid run identifier')
        path = safe_path(self.runs,identifier)
        if not path.is_dir():
            raise FileNotFoundError('Run not found')
        return path

    def launch_status(self):
        code = self.process.poll() if self.process else None
        return {'active':self.process is not None and code is None,'started_at':self.started,
                'exit_code':code,'error':text_file(self.output,200_000,log_encoding=True)[-4000:] if code else None}

    def brief(self,run):
        release = read(run/'release.json',{}) or {}
        events = events_at(run)
        active = self.launch_status()['active']
        newer = bool(self.started and events and events[0].get('timestamp','') >= self.started)
        return dict(id=run.name,status='completed' if release else ('running' if active and newer else 'incomplete'),
            started_at=events[0].get('timestamp') if events else None,
            updated_at=events[-1].get('timestamp') if events else None,
            improved=release.get('improved'),selected=release.get('selected'),
            backend=release.get('backend','claude_code'),seeded=(run/'seed_manifest.json').is_file())

    def listing(self):
        paths = sorted(self.runs.iterdir(),reverse=True) if self.runs.is_dir() else []
        runs = [self.brief(p) for p in paths[:100] if p.is_dir() and not p.is_symlink() and ID.fullmatch(p.name)]
        active=read(self.root/'teams/full-active.json',{}) or read(self.root/'teams/exact-active.json',{}) or {}
        project=safe_path(self.root,active.get('project','examples/teccl_exact_team_v3'))
        config=safe_path(self.root,active.get('live_config','teams/exact-optimization.live.json'))
        transfer_active=read(self.root/'teams/transfer-active.json',{}) or {}
        transfer={}
        if transfer_active.get('bundle'):
            bundle=safe_path(self.root,transfer_active['bundle'])
            summary=read(bundle.parent/'summary.json',{}) or {}
            transfer={'bundle':transfer_active['bundle'],'cases':summary.get('cases',[]),
                      'selection':summary.get('policy',{}).get('selection'),
                      'production_demo':read(bundle.parent/'production-demo/summary.json',{}) or {}}
        tuning_active=read(self.root/'teams/backend-tuning-active.json',{}) or {}
        tuning={}
        if tuning_active.get('run'):
            folder=safe_path(self.root,tuning_active['run'])
            tuning={'run':tuning_active['run'],'kind':tuning_active.get('kind','global'),'progress':read(folder/'progress.json',{}) or {},
                    'selection':read(folder/'training-selection.json',{}) or {},
                    'summary':read(folder/'summary.json',{}) or {}}
        return dict(runs=runs,token=self.token,launch=self.launch_status(),backend_tuning=tuning,pipelines=self.pipelines(),
                    can_start=os.name=='nt',config=read(config,{}),
                    next_dataset=dataset_info(project),next_project=project.name,transfer=transfer)

    def pipelines(self):
        base=self.root/'runs/full-pipeline'
        if not base.is_dir():return []
        result=[]
        for folder in sorted(base.iterdir(),reverse=True)[:30]:
            if folder.is_symlink() or not folder.is_dir() or not ID.fullmatch(folder.name):continue
            value=read(folder/'state.json')
            if value:
                value=dict(value)
                if value.get('status')=='running':
                    try:value['heartbeat_stale']=(datetime.now(timezone.utc)-datetime.fromisoformat(value['updated_at'])).total_seconds()>30
                    except (KeyError,ValueError):value['heartbeat_stale']=True
                result.append(value)
        return result

    def agents(self,run):
        base = run/'workspaces'
        result=[]
        if not base.is_dir() or base.is_symlink():
            return result
        for marker in sorted(base.glob('*/*/invocation.json'))[:150]:
            try:
                folder=safe_path(base,*marker.parent.relative_to(base).parts)
            except ValueError:
                continue
            invocation=read(folder/'invocation.json',{}) or {}
            status=read(folder/'call_status.json',{}) or {}
            trace=read(folder/'trace.json',{}) or {}
            response=read(folder/'response.json',{}) or {}
            result.append(dict(id=folder.relative_to(base).as_posix(),**invocation,
                call_status=status,phase=trace.get('phase'),summary=response.get('summary'),
                approve=response.get('approve'),files=[f.get('path') for f in response.get('files',[])],
                trace=[{k:t.get(k) for k in ('at','phase','tool')} for t in trace.get('events',[])[-60:]]))
        return sorted(result,key=lambda a:a['call_status'].get('started_at',''))

    def detail(self,identifier):
        run=self.run_path(identifier)
        data=self.brief(run)
        data['dataset']=dataset_info(run)
        data.update(events=events_at(run),agents=self.agents(run),release=read(run/'release.json'),
                    history=read(run/'history.json',[]) or [],rounds=read(run/'rounds.json',{}) or {},
                    config=read(run/'config.json',{}) or {},team=read(run/'team.json',{}) or {},measurements=[])
        # Return only metrics, never the potentially huge raw/mapped variable dictionaries.
        measurements=safe_path(run,'measurements')
        for file in sorted(measurements.glob('*.json'))[:120]:
            rows=read(file,[]) or []
            if isinstance(rows,list):
                for row in rows:
                    if isinstance(row,dict):
                        data['measurements'].append(dict(series=file.stem,**{k:row.get(k) for k in ROW_KEYS}))
        audit=read(self.root/'runs/exact-team-audit'/identifier/'audit.json',{}) or {}
        data['audit']={k:audit[k] for k in ('mode','correction','passed') if k in audit}
        data['audit']['structural_count']=len(audit.get('structural',[]))
        data['audit']['numerical_count']=len(audit.get('numerical',[]))
        candidates=safe_path(run,'candidates')
        data['candidate_ids']=[p.name for p in sorted(candidates.iterdir())
            if p.is_dir() and not p.is_symlink() and ID.fullmatch(p.name)] if candidates.is_dir() else []
        data['logs']=[dict(name=p.name,modified=p.stat().st_mtime_ns,size=p.stat().st_size)
            for p in measurements.glob('*.scip.log') if p.is_file() and not p.is_symlink()]
        data['logs'].sort(key=lambda p:p['modified'],reverse=True)
        comparison=safe_path(run,'expert-comparison')
        summary=read(comparison/'summary.json',{}) or {}
        measurements=read(comparison/'measurements.json',[]) or []
        data['expert_comparison']={
            'summary':{k:summary[k] for k in ('iterative_scip_medians','iterative_wall_medians',
                'baseline_over_team','team_over_expert','quality_audit_passed','reproduction_passed') if k in summary},
            'measurements':[{k:r.get(k) for k in ('workload','variant','seed','solve_seconds','wall_seconds','error')}
                            for r in measurements],
            'started':(comparison/'plan.json').is_file()}
        return data

    def log(self,identifier,name):
        if not ID.fullmatch(name) or not name.endswith('.scip.log'):
            raise ValueError('Invalid solver log')
        path=safe_path(self.run_path(identifier),'measurements',name)
        with path.open('rb') as stream:
            size=path.stat().st_size
            stream.seek(max(0,size-65_536))
            content=stream.read().decode('utf-8',errors='replace')
        return dict(name=name,text=content,truncated=size>65_536)

    def diff(self,identifier,candidate):
        run=self.run_path(identifier)
        if not ID.fullmatch(candidate):
            raise ValueError('Invalid candidate')
        directory=safe_path(run,'candidates',candidate)
        if not directory.is_dir():
            raise FileNotFoundError('Candidate not found')
        files=[]
        for name in SOURCE_FILES:
            before=text_file(safe_path(run,'reference',name))
            after=text_file(safe_path(directory,name))
            if before!=after:
                diff=''.join(difflib.unified_diff(before.splitlines(True),after.splitlines(True),
                    fromfile='reference/'+name,tofile=candidate+'/'+name))
                files.append(dict(name=name,diff=diff[:100_000],truncated=len(diff)>100_000))
        return dict(candidate=candidate,files=files)

    def start(self):
        if os.name!='nt':
            raise ValueError('Use the Windows launcher to start an experiment')
        with self.lock:
            if self.launch_status()['active'] or any(p.get('status')=='running' and not p.get('heartbeat_stale') for p in self.pipelines()):
                raise ValueError('An experiment is already running from this console')
            self.output.parent.mkdir(exist_ok=True)
            shell=shutil.which('pwsh.exe')
            if not shell:
                raise ValueError('PowerShell 7 (pwsh.exe) is required by the existing gateway launcher')
            self.started=datetime.now(timezone.utc).isoformat()
            with self.output.open('wb') as log:
                self.process=subprocess.Popen([str(shell),'-NoProfile','-NonInteractive','-File',
                    str(self.root/'run-full-pipeline.ps1')],cwd=self.root,stdout=log,stderr=log,
                    creationflags=subprocess.CREATE_NO_WINDOW)
            return self.launch_status()

class Server(ThreadingHTTPServer):
    daemon_threads=True

class Handler(BaseHTTPRequestHandler):
    def log_message(self,*args):
        pass

    def send(self,status,payload,mime='application/json; charset=utf-8'):
        body=payload if isinstance(payload,bytes) else json.dumps(payload,ensure_ascii=False).encode()
        self.send_response(status)
        self.send_header('Content-Type',mime)
        self.send_header('Content-Length',str(len(body)))
        self.send_header('Cache-Control','no-store')
        self.send_header('X-Content-Type-Options','nosniff')
        self.send_header('Content-Security-Policy',"default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; connect-src 'self'; frame-ancestors 'none'; base-uri 'none'")
        self.end_headers()
        self.wfile.write(body)

    def valid_host(self):
        port=self.server.server_port
        return self.headers.get_all('Host') in ([f'localhost:{port}'],[f'127.0.0.1:{port}'])

    def do_GET(self):
        if not self.valid_host():
            return self.send(403,{'error':'Localhost requests only'})
        path=unquote(urlsplit(self.path).path)
        monitor=self.server.monitor
        try:
            if path=='/api/monitor/runs':
                return self.send(200,monitor.listing())
            logmatch=re.fullmatch(r'/api/monitor/runs/([^/]+)/log/([^/]+)',path)
            if logmatch:
                return self.send(200,monitor.log(*logmatch.groups()))
            match=re.fullmatch(r'/api/monitor/runs/([^/]+)(?:/diff/([^/]+))?',path)
            if match:
                value=monitor.diff(*match.groups()) if match[2] else monitor.detail(match[1])
                return self.send(200,value)
            name={'/':'monitor.html','/monitor.js':'monitor.js','/monitor.css':'monitor.css'}.get(path)
            if name:
                file=monitor.root/'milp_lab/web'/name
                return self.send(200,file.read_bytes(),(mimetypes.guess_type(name)[0] or 'text/plain')+'; charset=utf-8')
            return self.send(404,{'error':'Not found'})
        except (ValueError,FileNotFoundError) as exc:
            return self.send(404,{'error':str(exc)})
        except OSError:
            return self.send(503,{'error':'Records are being updated; retry shortly'})

    def do_POST(self):
        host=self.headers.get('Host','')
        if (not self.valid_host() or self.headers.get_all('Origin')!=['http://'+host]
                or not hmac.compare_digest(self.headers.get('X-Monitor-Token',''),self.server.monitor.token)):
            return self.send(403,{'error':'Refresh this local console before starting'})
        if self.path!='/api/monitor/start':
            return self.send(404,{'error':'Not found'})
        try:
            return self.send(202,self.server.monitor.start())
        except (ValueError,OSError) as exc:
            return self.send(409,{'error':str(exc)})

def make_server(root,port=8780):
    server=Server(('127.0.0.1',port),Handler)
    server.monitor=Monitor(root)
    return server

def main():
    import argparse
    parser=argparse.ArgumentParser()
    parser.add_argument('--port',type=int,default=8780)
    parser.add_argument('--root',type=Path,default=Path(__file__).resolve().parents[1])
    args=parser.parse_args()
    server=make_server(args.root,args.port)
    print(f'TECCL console: http://127.0.0.1:{server.server_port}',flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()

if __name__=='__main__':
    main()
