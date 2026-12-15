"""Run each plugin in its own process so a native crash is attributable."""
import subprocess
import sys
from tests.test_teccl_plugins import PluginTests
from milp_lab.backend_tuning import instance

def test(key):
    PluginTests.setUpClass()
    engine=PluginTests.engine
    p=instance('smoke','Mesh',size=2,chunks=1,epochs=8,bandwidth=.78,latency=210)['params']
    m=engine.module.build_model(p)
    m.hideOutput()
    stats=PluginTests.ops.install(m,p,engine.module.describe(p),PluginTests.programs,key.split('+'))
    m.optimize()
    print(key,m.getStatus(),stats,flush=True)
    m.freeProb()

if __name__=='__main__':
    if len(sys.argv)>1:test(sys.argv[1])
    else:
        for k in ('presol','prop','heur','sepa','branch','presol+prop+sepa+heur+branch'):
            result=subprocess.run([sys.executable,'-X','faulthandler','-m','tests.probe_operators',k],capture_output=True,text=True)
            print(k,result.returncode,result.stdout,result.stderr[:370],flush=True)
