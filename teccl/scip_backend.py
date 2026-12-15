"""Small, explicit adapter for the Gurobi modeling subset used by TE-CCL.

All variables/constraints are built in SCIP; gurobipy is not imported.
General min/max equalities use exact indicator disjunctions, not arbitrary M.
"""
import json
import os
import shutil
import tempfile
from pathlib import Path
from types import SimpleNamespace
from pyscipopt import Model as SCIPModel, quicksum

GRB = SimpleNamespace(INTEGER='I', BINARY='B', CONTINUOUS='C', INFINITY=float('inf'),
                      OPTIMAL=2, INFEASIBLE=3, TIME_LIMIT=9, SOLUTION_LIMIT=10)

def unwrap(value):
    return value.expr if isinstance(value, LinExpr) else value

class Extreme:
    def __init__(self, values, maximum):
        self.values = list(values)
        self.maximum = maximum
        if not self.values:
            raise ValueError('Empty min/max expression')

def max_(values):
    return Extreme(values, True)

def min_(values):
    return Extreme(values, False)

class LinExpr:
    def __init__(self, value=0.0):
        self.expr = quicksum([]) + unwrap(value)
    def add(self, value, coefficient=1):
        self.expr += coefficient * unwrap(value)
    def __add__(self, other):
        return LinExpr(self.expr + unwrap(other))
    __radd__ = __add__
    def __sub__(self, other):
        return LinExpr(self.expr - unwrap(other))
    def __rsub__(self, other):
        return LinExpr(unwrap(other) - self.expr)
    def __mul__(self, other):
        return LinExpr(self.expr * unwrap(other))
    __rmul__ = __mul__
    def __neg__(self):
        return LinExpr(-self.expr)
    def __truediv__(self, other):
        return LinExpr(self.expr / other)
    def __eq__(self, other):
        if isinstance(other, Extreme):
            return (self.expr, other)
        return self.expr == unwrap(other)
    def __le__(self, other):
        return self.expr <= unwrap(other)
    def __ge__(self, other):
        return self.expr >= unwrap(other)

class Var(LinExpr):
    def __init__(self, var, model):
        self.expr = var
        self.model = model
        self.varName = var.name
    @property
    def x(self):
        return self.model.scip.getVal(self.expr)

class Params:
    def __init__(self, model):
        object.__setattr__(self, 'model', model)
    def __setattr__(self, key, value):
        self.model.setParam(key, value)

class Model:
    def __init__(self, name):
        self.scip = SCIPModel(name)
        self.Params = Params(self)
        self.variables = []
        self.settings = {}
    def addVar(self, lb=0, ub=float('inf'), vtype='C', name=''):
        var = Var(self.scip.addVar(name=name, vtype=vtype, lb=lb,
                                  ub=None if ub == float('inf') else ub), self)
        self.variables.append(var)
        return var
    def addConstr(self, constraint, name=''):
        if isinstance(constraint, tuple):
            result, extreme = constraint
            binary = all((isinstance(v, (int, float)) and v in (0, 1)) or
                         (isinstance(v, Var) and v.expr.vtype() == 'BINARY')
                         for v in extreme.values)
            if binary:
                values = [unwrap(v) for v in extreme.values]
                for i, value in enumerate(values):
                    self.scip.addCons(result >= value if extreme.maximum else result <= value,
                                      name=f'{name}_bound_{i}')
                total = quicksum(values)
                return self.scip.addCons(result <= total if extreme.maximum else
                                         result >= total - len(values) + 1, name=name)
            selectors = []
            for i, item in enumerate(extreme.values):
                value = unwrap(item)
                # result >= all values, and result <= one selected value.
                diff = result - value if extreme.maximum else value - result
                self.scip.addCons(diff >= 0, name=f'{name}_bound_{i}')
                selector = self.scip.addVar(vtype='B', name=f'{name}_select_{i}')
                self.scip.addConsIndicator(diff <= 0, binvar=selector, name=f'{name}_equal_{i}')
                selectors.append(selector)
            return self.scip.addCons(quicksum(selectors) == 1, name=name)
        if isinstance(constraint, bool):
            constraint = quicksum([]) == (0 if constraint else 1)
        return self.scip.addCons(constraint, name=name)
    def setObjective(self, expr):
        self.scip.setObjective(unwrap(expr), 'minimize')
    def setParam(self, key, value):
        self.settings[key] = value
        mapped = {'TimeLimit': 'limits/time', 'MIPGap': 'limits/gap',
                  'SolutionLimit': 'limits/solutions', 'OptimalityTol': 'numerics/dualfeastol'}
        if key in mapped:
            self.scip.setParam(mapped[key], value)
        elif key in ('FeasibilityTol', 'IntFeasTol'):
            # SCIP uses one tolerance for both; use the stricter requested value.
            self.scip.setRealParam('numerics/feastol', min(self.settings.get('FeasibilityTol', 1e-6),
                                                        self.settings.get('IntFeasTol', 1e-6)))
        elif key in ('OutputFlag', 'LogToConsole'):
            self.scip.hideOutput(not (self.settings.get('OutputFlag', 1) and self.settings.get('LogToConsole', 1)))
        elif key == 'LogFile':
            Path(value).parent.mkdir(parents=True, exist_ok=True)
            self.scip.setLogfile(value)
        elif key in ('Crossover', 'MIPFocus', 'Method', 'Heuristics', 'Presolve', 'PreSOS1BigM'):
            pass  # Gurobi tuning has no exact SCIP equivalent; recorded in metadata.
        else:
            raise NotImplementedError(f'Unsupported solver parameter: {key}')
    def optimize(self):
        folder = os.environ.get('TECCL_SCIP_OUTPUT')
        if folder:
            directory = Path(folder)
            directory.mkdir(parents=True, exist_ok=True)
            index = max((int(p.stem.split("_")[1]) for p in directory.glob("model_*.json")), default=-1) + 1
            prefix = directory / f"model_{index:03d}"
            # SCIP's writer does many small writes; avoid WSL/Windows mount latency.
            with tempfile.TemporaryDirectory() as temp:
                source = Path(temp) / 'model.cip'
                self.scip.writeProblem(str(source))
                shutil.copyfile(source, str(prefix) + '.cip')
        self.original_constraints = self.scip.getNConss()
        self.scip.optimize()
        if folder:
            solution = self.scip.getBestSol()
            data = {'status': str(self.scip.getStatus()), 'objective': self.ObjVal if solution else None,
                    'dual_bound': self.ObjBound, 'gap': self.scip.getGap() if solution else None,
                    'solve_seconds': self.scip.getSolvingTime(), 'variables': len(self.scip.getVars(transformed=False)),
                    'constraints': self.original_constraints,
                    'solution_valid': self.scip.checkSol(solution, completely=True, original=True) if solution else None,
                    'gurobi_settings_received': self.settings,
                    'unmapped_tuning': ['Crossover', 'MIPFocus', 'Method', 'Heuristics', 'Presolve', 'PreSOS1BigM']}
            Path(str(prefix) + '.json').write_text(json.dumps(data, indent=2))
            if solution:
                self.scip.writeBestSol(str(prefix) + '.sol')
    @property
    def Status(self):
        return {'optimal': 2, 'infeasible': 3, 'timelimit': 9, 'sollimit': 10}.get(str(self.scip.getStatus()), 13)
    @property
    def SolCount(self):
        return self.scip.getNSols()
    @property
    def ObjVal(self):
        return self.scip.getObjVal()
    @property
    def ObjBound(self):
        return self.scip.getDualbound()
    def getVars(self):
        return self.variables
    def update(self):
        pass
    def read(self, filename):
        # readSol requires a transformed problem; TECCL calls read before optimize.
        solution = self.scip.readSolFile(filename)
        if not self.scip.checkSol(solution, completely=True, original=True):
            self.scip.freeSol(solution)
            raise ValueError(f'Warm start violates the current model: {filename}')
        return self.scip.addSol(solution)
    def write(self, filename):
        if filename.endswith('.sol'):
            self.scip.writeBestSol(filename)
        else:
            self.scip.writeProblem(filename)
