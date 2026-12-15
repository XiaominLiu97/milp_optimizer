import unittest
from pyscipopt import Model
from milp_lab.scip_starts import offer_initial_solution

class ScipStartTests(unittest.TestCase):
    def model(self):
        m=Model();m.hideOutput();self.addCleanup(m.freeProb)
        x=m.addVar(name='x',vtype='B');y=m.addVar(name='y',vtype='B')
        m.addCons(x+y>=1);m.setObjective(x+2*y,'minimize')
        return m

    def test_suboptimal_start_does_not_fix_or_replace_exact_search(self):
        m=self.model();bounds=[(v.getLbOriginal(),v.getUbOriginal()) for v in m.getVars()]
        result=offer_initial_solution(m,{'x':0,'y':1})
        self.assertTrue(result['accepted']);self.assertEqual(result['objective'],2)
        self.assertEqual(bounds,[(v.getLbOriginal(),v.getUbOriginal()) for v in m.getVars()])
        self.assertEqual(int(m.getStage()),1)
        m.optimize();self.assertEqual(str(m.getStatus()),'optimal');self.assertEqual(m.getObjVal(),1)

    def test_invalid_and_missing_starts_allow_cold_fallback(self):
        for values in (None,{'x':1},{'x':0,'y':0},{'x':.5,'y':.5},{'x':float('nan'),'y':1}):
            with self.subTest(values=values):
                m=self.model();self.assertFalse(offer_initial_solution(m,values)['accepted'])
                self.assertEqual(m.getNSols(),0)
                m.optimize();self.assertEqual(str(m.getStatus()),'optimal');self.assertEqual(m.getObjVal(),1)

if __name__=='__main__':unittest.main()
