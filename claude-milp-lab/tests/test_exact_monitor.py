import json
from pathlib import Path
import tempfile
import threading
import unittest
from urllib.request import Request, urlopen
from urllib.error import HTTPError
from unittest.mock import patch, Mock
from milp_lab.exact_monitor import Monitor, make_server,dataset_info


class ExactMonitorTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root=Path(self.temp.name)
        self.run=self.root/'runs/exact-team/run-1'
        self.run.mkdir(parents=True)
        self.monitor=Monitor(self.root)

    def write(self,path,value):
        path.parent.mkdir(parents=True,exist_ok=True)
        path.write_text(json.dumps(value),encoding='utf-8')

    def test_live_artifact_refresh_and_compact_measurements(self):
        events=self.run/'events.jsonl'
        events.write_text('{"kind":"baseline","timestamp":"2026-12-09T04:09:22Z"}\n{"partial":')
        self.write(self.run/'measurements/baseline-train.json',[dict(instance_id='x',seed=0,
            solve_time=30,status='timelimit',solution={'x':1},mapped_solution={'x':1})])
        before=self.monitor.detail('run-1')
        self.assertEqual(before['status'],'incomplete')
        self.assertEqual(len(before['events']),1)
        self.assertNotIn('solution',before['measurements'][0])
        self.assertNotIn('mapped_solution',before['measurements'][0])
        self.write(self.run/'release.json',dict(selected='baseline',improved=False))
        after=self.monitor.detail('run-1')
        self.assertEqual(after['status'],'completed')
        self.assertFalse(after['release']['improved'])

    def test_full_pipeline_heartbeat_prevents_duplicate_after_monitor_restart(self):
        from datetime import datetime,timezone
        path=self.root/'runs/full-pipeline/live/state.json'
        self.write(path,{'id':'live','status':'running','updated_at':datetime.now(timezone.utc).isoformat(),'stages':[]})
        self.assertFalse(self.monitor.listing()['pipelines'][0]['heartbeat_stale'])
        with patch('milp_lab.exact_monitor.os.name','nt'):
            with self.assertRaisesRegex(ValueError,'already running'):self.monitor.start()
        self.write(path,{'id':'live','status':'running','updated_at':'2000-01-01T00:00:00+00:00','stages':[]})
        self.assertTrue(self.monitor.pipelines()[0]['heartbeat_stale'])

    def test_new_launch_runs_full_pipeline_entry(self):
        process=Mock();process.poll.return_value=None
        with patch('milp_lab.exact_monitor.os.name','nt'),patch('milp_lab.exact_monitor.shutil.which',return_value='pwsh.exe'),\
             patch('milp_lab.exact_monitor.subprocess.CREATE_NO_WINDOW',0,create=True),\
             patch('milp_lab.exact_monitor.subprocess.Popen',return_value=process) as spawn:
            self.assertTrue(self.monitor.start()['active'])
            self.assertTrue(spawn.call_args.args[0][-1].endswith('run-full-pipeline.ps1'))

    def test_confined_candidate_diff(self):
        for path,content in [('reference/model.py','x = 1\n'),('candidates/c1/model.py','x = 2\n')]:
            file=self.run/path;file.parent.mkdir(parents=True,exist_ok=True);file.write_text(content)
        result=self.monitor.diff('run-1','c1')
        self.assertIn('-x = 1',result['files'][0]['diff'])
        self.assertIn('+x = 2',result['files'][0]['diff'])
        for run,candidate in [('../','c1'),('run-1','..'),('run-1','../../.local')]:
            with self.assertRaises(ValueError):
                self.monitor.diff(run,candidate)

    def test_expert_comparison_does_not_expose_vectors_or_prompt_data(self):
        folder=self.run/'expert-comparison'
        self.write(folder/'plan.json',{'settings':'cold'})
        self.write(folder/'measurements.json',[{'variant':'team','solve_seconds':3,'values':{'x':1}}])
        self.write(folder/'summary.json',{'reproduction_passed':True,'quality_audit_passed':True,'plan':{'large':'context'}})
        view=self.monitor.detail('run-1')['expert_comparison']
        self.assertTrue(view['started'])
        self.assertTrue(view['summary']['reproduction_passed'])
        self.assertNotIn('plan',view['summary'])
        self.assertNotIn('values',view['measurements'][0])

    def test_log_tail_reads_updates_without_exposing_arbitrary_files(self):
        path=self.run/'measurements/baseline-train-0.scip.log'
        path.parent.mkdir()
        path.write_text('x'*70_000+'SCIP solving')
        first=self.monitor.log('run-1',path.name)
        self.assertTrue(first['truncated'])
        self.assertEqual(len(first['text']),65536)
        with path.open('a') as stream:stream.write('\nSCIP Status: optimal')
        self.assertTrue(self.monitor.log('run-1',path.name)['text'].endswith('optimal'))
        with self.assertRaises(ValueError):self.monitor.log('run-1','../../.local/gateway-profile.json')

    def test_http_origin_token_and_single_run(self):
        server=make_server(self.root,0)
        thread=threading.Thread(target=server.serve_forever,daemon=True);thread.start()
        self.addCleanup(server.server_close);self.addCleanup(server.shutdown)
        base=f'http://127.0.0.1:{server.server_port}'
        with urlopen(base+'/api/monitor/runs') as r: state=json.load(r)
        with self.assertRaises(HTTPError) as error:
            urlopen(Request(base+'/api/monitor/start',method='POST'))
        self.assertEqual(error.exception.code,403)
        with patch.object(server.monitor,'start',return_value={'active':True}) as start:
            request=Request(base+'/api/monitor/start',method='POST',headers={
                'Origin':base,'X-Monitor-Token':state['token']})
            with urlopen(request) as r: self.assertTrue(json.load(r)['active'])
            start.assert_called_once()
        server.monitor.process=Mock()
        server.monitor.process.poll.return_value=None
        with patch('milp_lab.exact_monitor.os.name','nt'):
            with self.assertRaisesRegex(ValueError,'already running'):
                server.monitor.start()

    def test_active_dataset_is_distinct_from_historical_run(self):
        def instances(families):
            return {split:[dict(id=split,params={'TopologyParams':{'name':family},'InstanceParams':{'num_epochs':6}})]
                for split,family in zip(('train','validation','test'),families)}
        self.write(self.run/'instances.json',instances(('Mesh','Mesh','Mesh')))
        project=self.root/'examples/new'
        self.write(project/'instances.json',instances(('Mesh','DGX1','DGX2')))
        self.write(project/'split_protocol.json',{'name':'topology-family-holdout-v1'})
        self.write(self.root/'teams/exact-active.json',{'project':'examples/new','live_config':'teams/new.live.json'})
        self.write(self.root/'teams/new.live.json',{'time_limit':17})
        listing=self.monitor.listing()
        self.assertEqual(listing['config']['time_limit'],17)
        self.assertTrue(listing['next_dataset']['topology_disjoint'])
        self.assertFalse(self.monitor.detail('run-1')['dataset']['topology_disjoint'])

    def test_transfer_deployment_is_separate_from_agent_run(self):
        self.write(self.root/'teams/transfer-active.json',{'bundle':'runs/transfer/one/accelerator'})
        self.write(self.root/'runs/transfer/one/summary.json',{'cases':[{'id':'new-latency'}],'policy':{'selection':'default'}})
        data=self.monitor.listing()['transfer']
        self.assertEqual(data['cases'],[{'id':'new-latency'}])
        self.assertEqual(data['selection'],'default')

    def test_backend_tuning_progress_is_separate_from_deployment(self):
        self.write(self.root/'teams/backend-tuning-active.json',{'run':'runs/backend-tuning/example','kind':'adaptive'})
        self.write(self.root/'runs/backend-tuning/example/progress.json',{'stage':'screen','measurements':17})
        listing=self.monitor.listing()
        self.assertEqual(listing['backend_tuning']['progress']['measurements'],17)
        self.assertEqual(listing['backend_tuning']['summary'],{})
        self.assertEqual(listing['backend_tuning']['kind'],'adaptive')

    def test_failed_launcher_with_legacy_chinese_log_keeps_dashboard_available(self):
        self.monitor.output.parent.mkdir(parents=True)
        self.monitor.output.write_bytes('无法加载文件：禁止运行脚本'.encode('gb18030'))
        self.monitor.process=Mock()
        self.monitor.process.poll.return_value=1
        state=self.monitor.listing()
        self.assertFalse(state['launch']['active'])
        self.assertIn('禁止运行脚本',state['launch']['error'])

if __name__=='__main__':unittest.main()
