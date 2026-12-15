"""Faithful one-subproblem TE-CCL AllGather SCIP adapter.

Derived from microsoft/TE-CCL (MIT, Copyright Microsoft Corporation), the local
SCIP backend, and the source fingerprints in SOURCE_PROVENANCE.json. Runtime
depends only on Python's standard library and PySCIPOpt. It never imports TECCL.

Preserved upstream behavior includes Mesh adjacent-index row-boundary links,
NDv2 node 0 as a switch (15 demand endpoints for two chassis), DGX2's two-chassis
construction, switch forwarding/copy timing, and PAPER=-100*sum(demand rewards).
This builds an explicit-horizon MILP; it does NOT run the outer horizon search,
A*, schedule postprocessing, warmstarts from files, or GPU communication.

Original source license (retained in standalone exports):
MIT License

    Copyright (c) Microsoft Corporation.

    Permission is hereby granted, free of charge, to any person obtaining a copy
    of this software and associated documentation files (the "Software"), to deal
    in the Software without restriction, including without limitation the rights
    to use, copy, modify, merge, publish, distribute, sublicense, and/or sell
    copies of the Software, and to permit persons to whom the Software is
    furnished to do so, subject to the following conditions:

    The above copyright notice and this permission notice shall be included in all
    copies or substantial portions of the Software.

    THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR
    IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY,
    FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE
    AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER
    LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM,
    OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN THE
    SOFTWARE
"""
from __future__ import annotations
from abc import ABC, abstractmethod
from dataclasses import dataclass
from enum import Enum
from itertools import product
import logging
import math
import time
from types import SimpleNamespace
from pyscipopt import Model as SCIPModel, quicksum

GRB = SimpleNamespace(INTEGER='I', BINARY='B', CONTINUOUS='C', INFINITY=float('inf'))

def zeros(shape):
    return [zeros(shape[1:]) for _ in range(shape[0])] if shape else 0



class TopologyParams:
    name: str = 'DGX1'
    chassis: int = 1
    chunk_size: float = 1
    alpha: tuple = (0, 0)
    side_length: int = 4

    def __init__(self, **kwargs):
        for key, value in kwargs.items():
            setattr(self, key, value)

class ObjectiveType(Enum):
    """
        Different objective functions for AllGather.
        1 - BINARY_USED_EPOCHS - Uses a binary variable for each epoch and minimizes the number of used epochs.
        2 - TOTAL_DEMAND - Gives a reward starting from the epoch all the demands are met.
        3 - PAPER - For each demand met, gives a reward starting from the epoch the demand is met.
        4 - ASTAR - Motivate the solver to make as much progress towards the goal of satisfying all demands as possible in each epoch.
    """
    BINARY_USED_EPOCHS = 1
    TOTAL_DEMAND = 2
    PAPER = 3
    ASTAR = 4

class Collective(Enum):
    ALLGATHER = 1
    ALLTOALL = 2

class EpochType(Enum):
    """ 
        Epoch_type is used to set the epoch duration. 
            1 - FASTEST_LINK - set epoch duration based on the fastest link (fine-grained epoch duration)
            2 - SLOWEST_LINK - set epoch duration based on the slowest link (coarse-grained epoch duration)
            3 - USER_INPUT - uses the input epoch duration 
    """
    FASTEST_LINK = 1
    SLOWEST_LINK = 2
    USER_INPUT = 3

class SolutionMethod(Enum):
    """
        1 - One shot - The optimization is run till the time limit is reached or it finds a solution within the specified mip gap
        2 - Iterative - The optimization is run iteratively using binary search to find a solution within limit of num_epochs.
    """
    ONE_SHOT = 1
    ITERATIVE = 2

class InstanceParams:
    collective: Collective = Collective.ALLGATHER
    num_chunks: int = 1
    epoch_type: EpochType = EpochType.FASTEST_LINK
    epoch_duration: float = -1
    epoch_multiplier: int = 1
    num_epochs: int = -1
    epsilon: float = pow(10, -1)
    alpha_threshold: float = 0.1
    alpha_epoch_duration_ratio_max: int = 200
    switch_copy: bool = True
    switch_to_gpu_link_on: bool = False
    debug: bool = False
    debug_output_file: str = ''
    objective_type: ObjectiveType = ObjectiveType.PAPER
    solution_method: SolutionMethod = SolutionMethod.ONE_SHOT
    schedule_output_file: str = ''
    lower: bool = False
    lower_xml: str = ''
    warmstart: str = ''
    symmetry: bool = False

    def __init__(self, **kwargs):
        for key, value in kwargs.items():
            setattr(self, key, value)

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

class AdapterModel:

    def __init__(self, name):
        self.scip = SCIPModel(name)
        self.Params = Params(self)
        self.variables = []
        self.settings = {}

    def addVar(self, lb=0, ub=float('inf'), vtype='C', name=''):
        var = Var(self.scip.addVar(name=name, vtype=vtype, lb=lb, ub=None if ub == float('inf') else ub), self)
        self.variables.append(var)
        return var

    def addConstr(self, constraint, name=''):
        if isinstance(constraint, tuple):
            result, extreme = constraint
            binary = all((isinstance(v, (int, float)) and v in (0, 1) or (isinstance(v, Var) and v.expr.vtype() == 'BINARY') for v in extreme.values))
            if binary:
                values = [unwrap(v) for v in extreme.values]
                for i, value in enumerate(values):
                    self.scip.addCons(result >= value if extreme.maximum else result <= value, name=f'{name}_bound_{i}')
                total = quicksum(values)
                return self.scip.addCons(result <= total if extreme.maximum else result >= total - len(values) + 1, name=name)
            selectors = []
            for i, item in enumerate(extreme.values):
                value = unwrap(item)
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

class Params:
    def __init__(self, model):
        self.model = model


gp = SimpleNamespace(Model=AdapterModel, LinExpr=LinExpr, max_=max_, min_=min_)

class Topology(ABC):

    @abstractmethod
    def __init__(self, topo_input: TopologyParams):
        self.chassis = topo_input.chassis
        self.chunk_size = topo_input.chunk_size
        self.capacity: List[List[float]] = []
        self.alpha: List[List[float]] = []
        self.switch_indices: List[int] = []
        self.equivalent_node_indices: List[List[int]] = []
        self.epoch_duration_fast_link = 0.0
        self.epoch_duration_slow_link = 0.0
        self.node_per_chassis = 0
        self.side_length = topo_input.side_length
        self.construct_topology(topo_input)
        assert len(self.capacity) > 0, 'Link capacities not set in the construct_topology function'
        assert len(self.alpha) > 0, 'Link alphas not set in the construct_topology function '
        self.get_epoch_duration_fast_link()
        self.get_epoch_duration_slow_link()
        self.set_switch_indicies()

    @abstractmethod
    def construct_topology(self, topo_input: TopologyParams) -> None:
        pass

    @abstractmethod
    def set_switch_indicies(self) -> None:
        pass

    def compute_pairwise_hop_distance(self) -> None:
        INF = float('inf')
        hop_distance = []
        for i, row in enumerate(self.capacity):
            dist_row = []
            for j, c in enumerate(row):
                if c > 0:
                    dist_row.append(1)
                else:
                    dist_row.append(INF)
            hop_distance.append(dist_row)
        n = len(self.capacity)
        for k, i, j in product(range(n), repeat=3):
            hop_distance[i][j] = min(hop_distance[i][j], hop_distance[i][k] + hop_distance[k][j])
        self.hop_distances = hop_distance

    def get_max_hop_distance(self) -> int:
        self.compute_pairwise_hop_distance()
        return max([max(filter(lambda x: x != float('inf'), row)) for row in self.hop_distances])

    def get_largest_time_chunk(self) -> float:
        max_time = 0
        for i, crow in enumerate(self.capacity):
            for j, c in enumerate(crow):
                if c > 0:
                    time_for_chunk = 1.0 / c + self.alpha[i][j]
                    max_time = max(max_time, time_for_chunk)
        assert max_time > 0, 'Max time chunk is 0'
        return max_time

    def get_min_alpha(self) -> float:
        return min([min(filter(lambda x: x >= 0, row)) for row in self.alpha])

    def get_epoch_duration_fast_link(self) -> float:
        if self.epoch_duration_fast_link != 0:
            return self.epoch_duration_fast_link
        self.epoch_duration_fast_link = max([max([x for x in self.capacity[i] if x != 0]) for i in range(len(self.capacity))])
        self.epoch_duration_fast_link = 1.0 / self.epoch_duration_fast_link
        return self.epoch_duration_fast_link

    def get_epoch_duration_slow_link(self) -> float:
        if self.epoch_duration_slow_link != 0:
            return self.epoch_duration_slow_link
        self.epoch_duration_slow_link = min([min([x for x in self.capacity[i] if x != 0]) for i in range(len(self.capacity))])
        self.epoch_duration_slow_link = 1.0 / self.epoch_duration_slow_link
        return self.epoch_duration_slow_link

class Mesh(Topology):

    def __init__(self, topo_input: TopologyParams):
        super().__init__(topo_input)

    def construct_topology(self, topo_input: TopologyParams):
        self.node_per_chassis = self.side_length ** 2
        speed = 100 / self.chunk_size
        self.capacity = []
        for i in range(self.node_per_chassis):
            row = []
            for j in range(self.node_per_chassis):
                if j == i - 1 or j == i + 1 or j == i - self.side_length or (j == i + self.side_length):
                    row.append(speed)
                else:
                    row.append(0)
            self.capacity.append(row)
        self.alpha = []
        for r in self.capacity:
            row = []
            for i in r:
                if i:
                    row.append(topo_input.alpha[0])
                else:
                    row.append(-1)
            self.alpha.append(row)

    def set_switch_indicies(self) -> None:
        super().set_switch_indicies()

class DGX1(Topology):

    def __init__(self, topo_input: TopologyParams):
        super().__init__(topo_input)

    def construct_topology(self, topo_input: TopologyParams):
        self.node_per_chassis = 8
        speed = 25 / self.chunk_size
        self.capacity = [[0, 2 * speed, 1 * speed, 1 * speed, 2 * speed, 0, 0, 0], [2 * speed, 0, 1 * speed, 2 * speed, 0, 1 * speed, 0, 0], [1 * speed, 1 * speed, 0, 2 * speed, 0, 0, 2 * speed, 0], [1 * speed, 2 * speed, 2 * speed, 0, 0, 0, 0, 1 * speed], [2 * speed, 0, 0, 0, 0, 2 * speed, 1 * speed, 1 * speed], [0, 1 * speed, 0, 0, 2 * speed, 0, 1 * speed, 2 * speed], [0, 0, 2 * speed, 0, 1 * speed, 1 * speed, 0, 2 * speed], [0, 0, 0, 1 * speed, 1 * speed, 2 * speed, 2 * speed, 0]]
        self.alpha = []
        for r in self.capacity:
            row = []
            for i in r:
                if i:
                    row.append(topo_input.alpha[0])
                else:
                    row.append(-1)
            self.alpha.append(row)

    def set_switch_indicies(self) -> None:
        super().set_switch_indicies()

class NDv2(Topology):

    def __init__(self, topo_input: TopologyParams):
        super().__init__(topo_input)
        self.node_per_chassis = 8

    def construct_topology(self, topo_input: TopologyParams):
        chassis = topo_input.chassis
        conversion_map = {}
        conversion_map[0] = 0
        conversion_map[23] = 43.47826 // self.chunk_size
        conversion_map[46] = 43.47826 // (2 * self.chunk_size)
        conversion_map[23] = 50 / self.chunk_size
        conversion_map[46] = 50 / (2 * self.chunk_size)
        conversion_map[107] = 9.5238 // self.chunk_size
        conversion_map[107] = 12.5 / self.chunk_size
        self.switch_indices = []
        if chassis == 2:
            capacity = [[0, 23, 46, 46, 23, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0], [23, 0, 46, 23, 0, 46, 0, 0, 107, 0, 0, 0, 0, 0, 0, 0], [46, 46, 0, 23, 0, 0, 23, 0, 0, 0, 0, 0, 0, 0, 0, 0], [46, 23, 23, 0, 0, 0, 0, 46, 0, 0, 0, 0, 0, 0, 0, 0], [23, 0, 0, 0, 0, 23, 46, 46, 0, 0, 0, 0, 0, 0, 0, 0], [0, 46, 0, 0, 23, 0, 46, 23, 0, 0, 0, 0, 0, 0, 0, 0], [0, 0, 23, 0, 46, 46, 0, 23, 0, 0, 0, 0, 0, 0, 0, 0], [0, 0, 0, 46, 46, 23, 23, 0, 0, 0, 0, 0, 0, 0, 0, 0], [0, 0, 0, 0, 0, 0, 0, 0, 0, 23, 46, 46, 23, 0, 0, 0], [107, 0, 0, 0, 0, 0, 0, 0, 23, 0, 46, 23, 0, 46, 0, 0], [0, 0, 0, 0, 0, 0, 0, 0, 46, 46, 0, 23, 0, 0, 23, 0], [0, 0, 0, 0, 0, 0, 0, 0, 46, 23, 23, 0, 0, 0, 0, 46], [0, 0, 0, 0, 0, 0, 0, 0, 23, 0, 0, 0, 0, 23, 46, 46], [0, 0, 0, 0, 0, 0, 0, 0, 0, 46, 0, 0, 23, 0, 46, 23], [0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 23, 0, 46, 46, 0, 23], [0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 46, 46, 23, 23, 0]]
        else:
            self.switch_indices = [0]
            single_capacity = [[0, 23, 46, 46, 23, 0, 0, 0], [23, 0, 46, 23, 0, 46, 0, 0], [46, 46, 0, 23, 0, 0, 23, 0], [46, 23, 23, 0, 0, 0, 0, 46], [23, 0, 0, 0, 0, 23, 46, 46], [0, 46, 0, 0, 23, 0, 46, 23], [0, 0, 23, 0, 46, 46, 0, 23], [0, 0, 0, 46, 46, 23, 23, 0]]
            capacity = [[0] * 8 * chassis + [0]]
            for i in range(chassis):
                for j in single_capacity:
                    cap = [0] * 8 * chassis
                    for k in range(8):
                        cap[8 * i + k] = j[k]
                    capacity.append([0] + cap)
            for i in range(chassis):
                capacity[0][i * 8 + 1] = 107
                capacity[i * 8 + 2][0] = 107
        capacity = list(map(list, zip(*capacity)))
        self.capacity = [list(map(lambda x: conversion_map[x], r)) for r in capacity]
        self.topology = [list(map(lambda x: int(x > 0), r)) for r in self.capacity]
        self.alpha = []
        for r in capacity:
            row = []
            for i in r:
                if i:
                    if i == 107:
                        row.append(1.3 * pow(10, -6))
                    else:
                        row.append(0.7 * pow(10, -6))
                else:
                    row.append(-1)
            self.alpha.append(row)

    def set_switch_indicies(self) -> None:
        if self.chassis > 1:
            self.switch_indices = [0]

class DGX2(Topology):

    def __init__(self, topo_input: TopologyParams):
        super().__init__(topo_input)
        self.node_per_chassis = 16

    def construct_topology(self, topo_input: TopologyParams):
        switch_connections = [0] + [1] * 16
        gpu_connections = [1] + [0] * 16
        single_node = [gpu_connections for _ in range(16)]
        single_node.insert(0, switch_connections)
        chassis = 2
        total_nodes = 16 * chassis + chassis
        self.topology = []
        for i in range(chassis):
            for j in single_node:
                cap = [0] * total_nodes
                for k in range(17):
                    cap[17 * i + k] = j[k]
                self.topology.append(cap)
        link_capacity = 125 / self.chunk_size
        self.capacity = [list(map(lambda x: x * link_capacity, r)) for r in self.topology]
        self.alpha = [list(map(lambda x: x * 0.35 * pow(10, -6), r)) for r in self.topology]
        inter_node_link_capacity = 12.5 / self.chunk_size
        taccl = {'1': [0], '3': [2], '5': [4], '7': [6], '9': [8], '11': [10], '13': [12], '15': [14]}
        for i in range(chassis):
            for j in range(chassis):
                if i == j:
                    continue
                for s in taccl:
                    for r in taccl[s]:
                        src = int(s) + i * 17 + 1
                        dst = r + j * 17 + 1
                        self.topology[src][dst] = 1
                        self.capacity[src][dst] = inter_node_link_capacity
                        self.alpha[src][dst] = 2.6 * pow(10, -6)

    def set_switch_indicies(self) -> None:
        self.switch_indices = [17 * i for i in range(2)]

class BaseFormulation(ABC):

    @abstractmethod
    def __init__(self, user_input: UserInputParams, topology: Topology) -> None:
        """
            Base class for all the solvers which creates the model and the variables common across solvers.
            Sets the epoch duration and the number of epochs using the user input and the topology.
        """
        self.user_input = user_input
        self.solver_name = ''
        self.topology = topology
        self.model = gp.Model('Base')
        if user_input.instance.collective == Collective.ALLGATHER:
            self.all_gather_demand_generator()
        elif user_input.instance.collective == Collective.ALLTOALL:
            self.all_to_all_demand_generator()
        else:
            raise ValueError(f'Demand type {user_input.instance.collective} is not expected')
        self.num_nodes = len(self.topology.capacity)
        self.num_chunks = self.user_input.instance.num_chunks
        self.nodes = list(range(self.num_nodes))
        self.chunks = list(range(self.num_chunks))
        self.aux_var: List[dict] = []
        self.set_epoch_duration()
        self.set_num_epochs()

    def set_epoch_duration(self) -> None:
        """
            Sets the epoch duration based on the user input and the topology.
            If the user input is not -1, then the epoch duration is set to the user input.
            If the user input is -1, then the epoch duration is set to the fastest or slowest link in the topology,
                which means the time it takes for one chunk to go on the fastest or slowest link.
        """

        def alpha_check():
            """
                Checks if the alpha_epoch_duration_ratio_max is too large in which case the epoch duration is increased
                    to avoid large models. (Solution quality is not affected much as alpha dominates the collective finish time).           
            """
            min_alpha = self.topology.get_min_alpha()
            alpha_epoch_ratio = min_alpha / self.epoch_duration
            if alpha_epoch_ratio > self.user_input.instance.alpha_epoch_duration_ratio_max:
                logging.warning(f'alpha_epoch_ratio is too large. alpha_epoch_ratio = {alpha_epoch_ratio}. changing epoch_duration to alpha_epoch_ratio in the user input = {self.user_input.instance.alpha_epoch_duration_ratio_max}')
                self.epoch_duration = min_alpha / self.user_input.instance.alpha_epoch_duration_ratio_max
        if self.user_input.instance.epoch_duration != -1:
            self.epoch_duration = self.user_input.instance.epoch_duration
        elif self.user_input.instance.epoch_type == EpochType.FASTEST_LINK:
            self.epoch_duration = self.topology.epoch_duration_fast_link * self.user_input.instance.epoch_multiplier
            assert self.epoch_duration > 0, 'Epoch Multiplier in the user input is not positive'
        elif self.user_input.instance.epoch_type == EpochType.SLOWEST_LINK:
            self.epoch_duration = self.topology.epoch_duration_slow_link * self.user_input.instance.epoch_multiplier
            assert self.epoch_duration > 0, 'Epoch Multiplier in the user input is not positive'
        else:
            raise ValueError(f'Using epoch_type {EpochType.USER_INPUT} but epoch_duration is not set')
        self.expected_epoch_duration = self.epoch_duration
        alpha_check()

    def set_num_epochs(self, epochs=100) -> None:
        if self.user_input.instance.num_epochs != -1:
            assert self.user_input.instance.num_epochs > 0, 'Number of epochs in the user input is not positive'
            self.num_epochs = self.user_input.instance.num_epochs
        else:
            self.num_epochs = epochs
        self.epochs = list(range(self.num_epochs))

    def get_alpha_num_back(self, i: int, j: int) -> int:
        """
            The number of epochs required for a chunk to travel on the link (i,j) taking
            into account the link propagation delay.
            If the link has a propogation delay of 1 us, and the epoch is 0.5 us, then the chunk
            takes 2 additional epochs to reach j.
        """
        link_alpha = self.topology.alpha[i][j]
        if link_alpha / self.epoch_duration > self.user_input.instance.alpha_threshold:
            return math.ceil(link_alpha / self.epoch_duration)
        else:
            return 0

    def get_beta_num_back(self, i: int, j: int) -> int:
        """
            The number of extra epochs required for a chunk to travel on the link (i,j).
            If the link capacity is >= 1 chunk/sec, then there is no beta_num_back as the chunk can travel in one epoch.
            If the link capacity is < 1 chunk/sec, then the chunk needs to travel in multiple epochs.
            For example, if the link capacity is 0.5 chunk/sec, then the chunk needs to travel in 2 epochs.
            Since we account for one epoch implicity, this function returns 2-1 = 1 as the extra epoch.
        """
        epoch_capacity = self.topology.capacity[i][j] * self.epoch_duration
        return max(0, math.ceil(1 / epoch_capacity) - 1)

    class LinkType(Enum):
        GPU_GPU = 1
        SWITCH_GPU = 2
        GPU_SWITCH = 3
        SWITCH_SWITCH = 4

    def get_link_type(self, i, j) -> LinkType:
        if i not in self.topology.switch_indices and j not in self.topology.switch_indices:
            return self.LinkType.GPU_GPU
        elif i not in self.topology.switch_indices and j in self.topology.switch_indices:
            return self.LinkType.GPU_SWITCH
        elif i in self.topology.switch_indices and j in self.topology.switch_indices:
            return self.LinkType.SWITCH_SWITCH
        elif i in self.topology.switch_indices and j not in self.topology.switch_indices:
            return self.LinkType.SWITCH_GPU
        else:
            raise ValueError('Invalid link type')

    def all_gather_demand_generator(self) -> None:
        gpus = len(self.topology.capacity)
        chunks = self.user_input.instance.num_chunks
        self.demand = zeros((gpus, gpus, chunks))
        for s in range(gpus):
            for t in range(gpus):
                for c in range(chunks):
                    if s == t:
                        continue
                    if s in self.topology.switch_indices or t in self.topology.switch_indices:
                        continue
                    self.demand[s][t][c] = 1

class AllGatherFormulation(BaseFormulation):

    def __init__(self, user_input: UserInputParams, topology: Topology) -> None:
        super().__init__(user_input, topology)
        self.solver_name = 'AllGather_MILP'
        self.required_flows = []
        self.flows_str_info = {}

    def initialize_variables(self) -> None:
        """
            flow (s, i, j, c, k) : Whether chunk (s,c) is going on link (i,j) in epoch k.
            buffer (s, i, c, k) : Whether the chunk (s, c) is in the buffer at node i at beginning of epoch k.
            total_demand_sat (s, i, c, k):  Whether the demand for chunk (s,c) is satisfied at node i by the end of epoch k.
        """
        logging.debug(f'Initializing flow variables')
        time_start = time.time()
        self.flow = zeros((self.num_nodes, self.num_nodes, self.num_nodes, self.num_chunks, self.num_epochs))
        for i, j in product(self.nodes, self.nodes):
            if self.topology.capacity[i][j] <= 0:
                continue
            alpha_num_back = self.get_alpha_num_back(i, j)
            link_type = self.get_link_type(i, j)
            beta_num_back = self.get_beta_num_back(i, j)
            extra_epochs = alpha_num_back + beta_num_back
            if link_type == self.LinkType.GPU_SWITCH and (not self.user_input.instance.switch_to_gpu_link_on):
                extra_epochs += 1
            not_necessary_k = [self.num_epochs - i - 1 for i in range(extra_epochs)]
            for s, c, k in product(self.nodes, self.chunks, self.epochs):
                if s == j:
                    continue
                if link_type == self.LinkType.GPU_SWITCH and k in not_necessary_k:
                    continue
                if link_type == self.LinkType.GPU_GPU and k in not_necessary_k:
                    continue
                self.flow[s][i][j][c][k] = self.model.addVar(0, 1, vtype=GRB.INTEGER, name='flow_%d_%d_%d_%d_%d' % (s, i, j, c, k))
        logging.debug(f'Finished initializing flow variables in {time.time() - time_start}')
        logging.debug(f'Initializing buffer and demand_sat variables')
        time_start = time.time()
        self.buffer = zeros((self.num_nodes, self.num_nodes, self.num_chunks, self.num_epochs))
        self.total_demand_sat = zeros((self.num_nodes, self.num_nodes, self.num_chunks, self.num_epochs))
        for s, i, c, k in product(self.nodes, self.nodes, self.chunks, self.epochs):
            self.buffer[s][i][c][k] = self.model.addVar(0, 1, vtype=GRB.INTEGER, name='buffer_%d_%d_%d_%d' % (s, i, c, k))
            if self.demand[s][i][c] and (not (isinstance(self.topology, NDv2) and self.topology.chassis == 2) or k == self.num_epochs - 1):
                self.total_demand_sat[s][i][c][k] = self.model.addVar(0, 1, vtype=GRB.INTEGER, name='total_demand_%d_%d_%d_%d' % (s, i, c, k))
        if isinstance(self.topology, NDv2) and self.topology.chassis == 2:
            for s,i,c in product(self.nodes,self.nodes,self.chunks):
                if self.demand[s][i][c]:
                    for k in range(self.num_epochs-1):
                        self.total_demand_sat[s][i][c][k] = self.buffer[s][i][c][k+1]
        logging.debug(f'Finished initializing buffer and demand_sat variables in {time.time() - time_start}')

    def destination_constraints(self, astar_multiple_rounds: bool=False) -> None:
        """
            Adds constraints to the model for calculating the demand satisfied at each node after each epoch.
            When astar_multiple_rounds is False, it adds constraints that demand must be satisfied by the end of the last epoch.
        """
        logging.debug(f'Adding destination constraints')
        start = time.time()
        for s, d, c, k in product(self.nodes, self.nodes, self.chunks, self.epochs):
            if not self.demand[s][d][c]:
                continue
            if k + 1 < self.num_epochs:
                if isinstance(self.topology, NDv2) and self.topology.chassis == 2:
                    continue
                self.model.addConstr(self.total_demand_sat[s][d][c][k] == self.buffer[s][d][c][k + 1], name='dest_total_s_%d_d_%d_c_%d_k_%d' % (s, d, c, k))
            else:
                dem_sat_constr = gp.LinExpr(0.0)
                dem_sat_constr.add(self.buffer[s][d][c][k])
                for i in self.nodes:
                    if self.topology.capacity[i][d] > 0:
                        alpha_num_back = self.get_alpha_num_back(i, d)
                        link_type = self.get_link_type(i, d)
                        if link_type != self.LinkType.SWITCH_GPU or self.user_input.instance.switch_to_gpu_link_on:
                            beta_num_back = self.get_beta_num_back(i, d)
                            if k - alpha_num_back - beta_num_back >= 0:
                                dem_sat_constr.add(self.flow[s][i][d][c][k - alpha_num_back - beta_num_back])
                self.model.addConstr(dem_sat_constr == self.total_demand_sat[s][d][c][k], name='dest_total_last_s_%d_d_%d_c_%d_k_%d' % (s, d, c, k))
                if not astar_multiple_rounds:
                    self.model.addConstr(self.total_demand_sat[s][d][c][k] == self.demand[s][d][c], name='dest_final_s_%d_d_%d_c_%d_k_%d' % (s, d, c, k))
        logging.debug(f'Finished adding destination constraints in {time.time() - start}')

    def node_constraint_helper(self, i: int, s: int, c: int, k: int, previous_round_buffers: List[List[int]]) -> None:
        """
            Adds contraints to model how the buffer changes with each epoch.
            Adds constraints to model what flows can arise from a node given the buffers.
        """
        buffer_constr = gp.LinExpr(0.0)
        if k == 0 and i != s:
            buffer_constr.add(self.buffer[s][i][c][k])
            from_last_round = 0
            if i not in self.topology.switch_indices and previous_round_buffers:
                from_last_round = previous_round_buffers[s][i][c][0]
            self.model.addConstr(buffer_constr == from_last_round, name='node_first_buffer_s_%d_i_%d_c_%d_k_%d' % (s, i, c, k))
        elif k == 0 and i == s:
            dem_c = max([self.demand[s][d][c] for d in self.nodes])
            buffer_constr.add(self.buffer[s][s][c][0])
            self.model.addConstr(buffer_constr == dem_c, name='node_initial_buffer_s_%d_i_%d_c_%d_k_%d' % (s, i, c, k))
        elif i not in self.topology.switch_indices:
            buffer_constr.add(self.buffer[s][i][c][k - 1])
            for j in self.nodes:
                if self.topology.capacity[j][i] > 0:
                    alpha_num_back = self.get_alpha_num_back(j, i)
                    beta_num_back = self.get_beta_num_back(j, i)
                    link_type = self.get_link_type(j, i)
                    if link_type != self.LinkType.SWITCH_GPU or self.user_input.instance.switch_to_gpu_link_on:
                        if k - alpha_num_back - 1 - beta_num_back >= 0:
                            buffer_constr.add(self.flow[s][j][i][c][k - alpha_num_back - 1 - beta_num_back])
                    elif k - alpha_num_back >= 0:
                        buffer_constr.add(self.flow[s][j][i][c][k - alpha_num_back])
            if previous_round_buffers and k < len(previous_round_buffers[s][i][c]):
                if previous_round_buffers[s][i][c][k - 1] == 0 and previous_round_buffers[s][i][c][k] == 1:
                    buffer_constr.add(previous_round_buffers[s][i][c][k])
            self.model.addConstr(buffer_constr == self.buffer[s][i][c][k], name='node_buffer_s_%d_i_%d_c_%d_k_%d' % (s, i, c, k))
        elif i in self.topology.switch_indices:
            buffer_constr.add(self.buffer[s][i][c][k])
            self.model.addConstr(buffer_constr == 0, name='node_switch_buffer_s_%d_i_%d_c_%d_k_%d' % (s, i, c, k))
        if isinstance(self.topology, NDv2) and self.topology.chassis == 2 and i not in self.topology.switch_indices:
            for j in self.nodes:
                flow = self.flow[s][i][j][c][k]
                if isinstance(flow, Var):
                    self.model.addConstr(flow <= self.buffer[s][i][c][k], name=f'ndv2_gpu_edge_{s}_{i}_{j}_{c}_{k}')
        elif i not in self.topology.switch_indices:
            self.aux_var.append(self.model.addVar(0, GRB.INFINITY, vtype=GRB.CONTINUOUS, name='aux_var_%d_%d_%d_%d' % (s, i, c, k)))
            self.model.addConstr(self.aux_var[len(self.aux_var) - 1] == gp.max_([self.flow[s][i][v][c][k] for v in range(self.num_nodes) if self.topology.capacity[i][v] > 0]), name='node_aux_flow_s_%d_i_%d_c_%d_k_%d' % (s, i, c, k))
            node_constr = gp.LinExpr(0.0)
            node_constr.add(self.buffer[s][i][c][k])
            self.model.addConstr(node_constr >= self.aux_var[len(self.aux_var) - 1], name='node_flow_s_%d_i_%d_c_%d_k_%d' % (s, i, c, k))
        else:
            switch_node_constr = gp.LinExpr(0.0)
            if k > 0:
                for j in range(self.num_nodes):
                    if self.topology.capacity[j][i] > 0:
                        alpha_num_back = self.get_alpha_num_back(j, i)
                        beta_num_back = self.get_beta_num_back(j, i)
                        if k - alpha_num_back - 1 - beta_num_back >= 0:
                            switch_node_constr.add(self.flow[s][j][i][c][k - alpha_num_back - 1 - beta_num_back])
            if previous_round_buffers and k < len(previous_round_buffers[s][i][c]):
                switch_node_constr.add(previous_round_buffers[s][i][c][k])
            if not self.user_input.instance.switch_copy:
                '\n                    switch no-copy version. For every outgoing chunk there has to be a corresponding incoming chunk.\n                '
                switch_outgoing_links = gp.LinExpr(0.0)
                for v in range(self.num_nodes):
                    if self.topology.capacity[i][v] > 0:
                        switch_outgoing_links.add(self.flow[s][i][v][c][k])
                self.model.addConstr(switch_node_constr >= switch_outgoing_links, name='switch_flow_s_%d_i_%d_c_%d_k_%d' % (s, i, c, k))
            else:
                '\n                    switch copy version. The switch can copy the incoming chunk to multiple outgoing links.\n                '
                self.aux_var.append(self.model.addVar(0, GRB.INFINITY, vtype=GRB.CONTINUOUS, name='aux_var_%d_%d_%d_%d' % (s, i, c, k)))
                self.model.addConstr(self.aux_var[len(self.aux_var) - 1] == gp.max_([self.flow[s][i][v][c][k] for v in range(self.num_nodes) if self.topology.capacity[i][v] > 0]), name='node_switch_flow_s_%d_i_%d_c_%d_k_%d' % (s, i, c, k))
                if self.user_input.instance.symmetry:
                    self.model.addConstr(switch_node_constr == self.aux_var[len(self.aux_var) - 1], name='switch_flow_s_%d_i_%d_c_%d_k_%d' % (s, i, c, k))
                else:
                    self.model.addConstr(switch_node_constr >= self.aux_var[len(self.aux_var) - 1], name='switch_flow_s_%d_i_%d_c_%d_k_%d' % (s, i, c, k))

    def node_constraints(self, previous_buffers=None) -> None:
        logging.debug(f'Adding node buffer and flow constraints')
        start = time.time()
        for i, s, c, k in product(self.nodes, self.nodes, self.chunks, self.epochs):
            self.node_constraint_helper(i, s, c, k, previous_buffers)
        logging.debug(f'Finished adding node buffer and flow constraints in {time.time() - start}')

    def capacity_constraints(self) -> None:
        logging.debug(f'Adding capacity constraints')
        start = time.time()
        for i, j, k in product(self.nodes, self.nodes, self.epochs):
            if self.topology.capacity[i][j] <= 0:
                continue
            cap_constr = gp.LinExpr(0.0)
            epoch_capacity = self.topology.capacity[i][j] * self.epoch_duration
            beta_num_back = max(0, math.ceil(1 / epoch_capacity) - 1)
            if k - beta_num_back < 0:
                continue
            for l in range(beta_num_back + 1):
                for s, c in product(self.nodes, self.chunks):
                    if k - l >= 0:
                        cap_constr.add(self.flow[s][i][j][c][k - l])
            self.model.addConstr(cap_constr <= (beta_num_back + 1) * epoch_capacity, name='capacity_i_%d_j_%d_k_%d' % (i, j, k))
        logging.debug(f'Finished adding capacity constraints in {time.time() - start}')

    def use_one_less_epoch(self) -> None:
        """
           Constraints to find the solution using one less epoch than the input number of epochs.
           This is required for the case when the switch to gpu link is off (instantaneous transfer).
           We have flow_K to know which node n is receiving the chunk from the switch, but the demand at
           node n is taken to be satisifed in the previous epoch K-1.
           For the iterative search, the solver needs extra epochs to find the solution at K-1, but it can
           also find the solution at K epochs as we stop the search when the solution count is 1.
        """
        if self.user_input.instance.switch_to_gpu_link_on:
            return
        logging.debug(f'Adding demand sat for switch to gpu link constraints to limit max epochs to 1 less than input')
        start = time.time()
        self.aux_var.append(self.model.addVar(0, GRB.INFINITY, vtype=GRB.CONTINUOUS, name='aux_var_switch_gpu'))
        required_demand_sats = []
        for s, d, c in product(self.nodes, self.nodes, self.chunks):
            if not self.demand[s][d][c]:
                continue
            required_demand_sats.append(self.total_demand_sat[s][d][c][self.num_epochs - 2])
        self.model.addConstr(self.aux_var[len(self.aux_var) - 1] == gp.min_(required_demand_sats), name='min_total_demand_sat_switch_gpu')
        self.model.addConstr(1 == self.aux_var[len(self.aux_var) - 1], name='min_total_demand_sat_switch_gpu_1')
        logging.debug(f'Finished adding demand sat for switch to gpu link constraints in {time.time() - start}')

    def add_symmetry_constraints(self) -> None:
        """
            Constraints to make the solution symmetric.
            If node i and j are symmetric, then the total outflow /inflow from i and j should be the same.
        """
        logging.debug(f'Adding symmetry constraints')
        start = time.time()
        for symmetry_nodes in self.topology.equivalent_node_indices:
            i = symmetry_nodes[0]
            for j in symmetry_nodes[1:]:
                flow_equality_out_constr = gp.LinExpr(0.0)
                flow_equality_in_constr = gp.LinExpr(0.0)
                for s, l, c, k in product(self.nodes, self.nodes, self.chunks, self.epochs):
                    flow_equality_out_constr.add(self.flow[s][i][l][c][k])
                    flow_equality_out_constr.add(self.flow[s][j][l][c][k], -1)
                    flow_equality_in_constr.add(self.flow[s][l][i][c][k])
                    flow_equality_in_constr.add(self.flow[s][l][j][c][k], -1)
                self.model.addConstr(flow_equality_out_constr == 0, name='symmetry_out_%d_%d' % (i, j))
                self.model.addConstr(flow_equality_in_constr == 0, name='symmetry_in_%d_%d' % (i, j))
        logging.debug(f'Finished adding symmetry constraints in {time.time() - start}')

    def objective_formulation(self, objective_type: ObjectiveType=ObjectiveType.PAPER) -> gp.LinExpr:
        logging.debug(f'Adding objective')
        start = time.time()
        objective = gp.LinExpr(0.0)
        mulitplier = 100
        self.epoch_used = []
        demand_total = 0
        for s, d, c in product(self.nodes, self.nodes, self.chunks):
            if not self.demand[s][d][c]:
                continue
            demand_total += 1
        if objective_type == ObjectiveType.BINARY_USED_EPOCHS:
            for k in self.epochs:
                self.epoch_used.append(self.model.addVar(vtype=GRB.BINARY, name=f'epoch_used_{k}'))
                if len(self.epoch_used) > 1:
                    self.model.addConstr(self.epoch_used[-2] >= self.epoch_used[-1], name=f'epoch_used_{k}-{k - 1}')
                tmp = gp.LinExpr(0.0)
                for i, j in product(self.nodes, self.nodes):
                    if self.topology.capacity[i][j] <= 0 or i in self.topology.switch_indices:
                        continue
                    beta_num_back = self.get_beta_num_back(i, j)
                    if k - beta_num_back < 0:
                        continue
                    for l in range(beta_num_back + 1):
                        for s, c in product(self.nodes, self.chunks):
                            if k - l >= 0:
                                tmp.add(self.flow[s][i][j][c][k - l])
                self.model.addConstr(self.epoch_used[-1] * demand_total >= tmp, name=f'flows_sum_{k}')
                objective.add(self.epoch_used[-1])
        if objective_type == ObjectiveType.TOTAL_DEMAND:
            for k in self.epochs:
                demand_total = 0
                tmp = gp.LinExpr(0.0)
                for s, d, c in product(self.nodes, self.nodes, self.chunks):
                    if not self.demand[s][d][c]:
                        continue
                    demand_total += 1
                    tmp.add(self.total_demand_sat[s][d][c][k])
                self.aux_var.append(self.model.addVar(-demand_total, 1, vtype=GRB.CONTINUOUS, name='aux_var_obj1_%d_%d_%d_%d' % (s, d, c, k)))
                demand_total = demand_total - 1
                tmp.add(demand_total, -1)
                self.model.addConstr(self.aux_var[len(self.aux_var) - 1] == tmp, name='obj1_s_%d_i_%d_c_%d_k_%d' % (s, d, c, k))
                self.aux_var.append(self.model.addVar(0, 1, vtype=GRB.CONTINUOUS, name='aux_var_obj2_%d_%d_%d_%d' % (s, d, c, k)))
                self.model.addConstr(self.aux_var[len(self.aux_var) - 1] == gp.max_([self.aux_var[len(self.aux_var) - 2], 0]), name='obj2_s_%d_i_%d_c_%d_k_%d' % (s, d, c, k))
                objective.add(self.aux_var[len(self.aux_var) - 1], -mulitplier)
        if objective_type == ObjectiveType.PAPER:
            for s, d, c, k in product(self.nodes, self.nodes, self.chunks, self.epochs):
                if not self.demand[s][d][c]:
                    continue
                objective.add(self.total_demand_sat[s][d][c][k], -mulitplier)
                '\n                  To disallow unnecessary flows, we can give a positive contribution to the objective for each flow.\n                  This however affects the solver time significantly and unnecessary flows are pruned in post processing.\n                '
        logging.debug(f'Finished adding objective in {time.time() - start}')
        return objective


_TOPOLOGY_FIELDS = {'name', 'chassis', 'chunk_size', 'alpha', 'side_length'}
_INSTANCE_FIELDS = {'collective', 'num_chunks', 'epoch_type', 'epoch_duration',
    'epoch_multiplier', 'num_epochs', 'alpha_threshold', 'alpha_epoch_duration_ratio_max',
    'switch_copy', 'switch_to_gpu_link_on', 'symmetry', 'objective_type', 'solution_method'}


def normalized_input(params):
    """Validate the supported model contract and create fresh per-call inputs."""
    if not isinstance(params, dict) or set(params) - {'TopologyParams', 'InstanceParams', 'use_one_less_epoch'}:
        raise ValueError('Expected TopologyParams, InstanceParams and optional use_one_less_epoch')
    topo = params.get('TopologyParams', {})
    inst = params.get('InstanceParams', {})
    if not isinstance(topo, dict) or set(topo) - _TOPOLOGY_FIELDS:
        raise ValueError('Unsupported TopologyParams field')
    if not isinstance(inst, dict) or set(inst) - _INSTANCE_FIELDS:
        raise ValueError('Unsupported InstanceParams field; no file IO or solver settings in model parameters')
    tp = TopologyParams(**topo)
    ip = InstanceParams(**inst)
    if tp.name not in {'Mesh', 'DGX1', 'NDv2', 'DGX2'}:
        raise ValueError('Supported topologies: Mesh, DGX1, NDv2, DGX2')
    if type(tp.chassis) is not int or not 1 <= tp.chassis <= 4:
        raise ValueError('chassis must be an integer in 1..4')
    if tp.name in {'Mesh', 'DGX1'} and tp.chassis != 1:
        raise ValueError('Mesh and DGX1 adapter accept one chassis')
    if tp.name == 'DGX2' and tp.chassis != 2:
        raise ValueError('Upstream DGX2 hardcodes two chassis; declare chassis=2 explicitly')
    if type(tp.side_length) is not int or not 2 <= tp.side_length <= 4:
        raise ValueError('side_length must be in 2..4')
    if type(tp.chunk_size) not in (int, float) or not math.isfinite(tp.chunk_size) or tp.chunk_size <= 0:
        raise ValueError('chunk_size must be positive and finite, in GB')
    if not isinstance(tp.alpha, (list, tuple)) or len(tp.alpha) != 2 or any(type(v) not in (int, float) or not math.isfinite(v) or v < 0 for v in tp.alpha):
        raise ValueError('alpha must contain two nonnegative finite delays in seconds')
    if type(ip.num_chunks) is not int or not 1 <= ip.num_chunks <= 8:
        raise ValueError('num_chunks must be in 1..8')
    if type(ip.num_epochs) is not int or not 2 <= ip.num_epochs <= 128:
        raise ValueError('An explicit num_epochs in 2..128 is required; automatic/iterative search is outside this adapter')
    if ip.collective not in (1, Collective.ALLGATHER) or ip.solution_method not in (1, SolutionMethod.ONE_SHOT):
        raise ValueError('Only one-shot AllGather subproblem construction is supported')
    ip.collective = Collective.ALLGATHER
    ip.solution_method = SolutionMethod.ONE_SHOT
    ip.objective_type = ObjectiveType(ip.objective_type)
    if ip.objective_type not in (ObjectiveType.BINARY_USED_EPOCHS, ObjectiveType.TOTAL_DEMAND, ObjectiveType.PAPER):
        raise ValueError('A* objective is not supported')
    ip.epoch_type = EpochType(ip.epoch_type)
    if type(ip.epoch_multiplier) not in (int, float) or not math.isfinite(ip.epoch_multiplier) or ip.epoch_multiplier <= 0:
        raise ValueError('epoch_multiplier must be positive and finite')
    if type(ip.epoch_duration) not in (int, float) or not math.isfinite(ip.epoch_duration) or (ip.epoch_duration != -1 and ip.epoch_duration <= 0):
        raise ValueError('epoch_duration must be -1 or positive seconds')
    if ip.epoch_type == EpochType.USER_INPUT and ip.epoch_duration == -1:
        raise ValueError('USER_INPUT requires a positive epoch_duration')
    for field in ('alpha_threshold', 'alpha_epoch_duration_ratio_max'):
        value = getattr(ip, field)
        if type(value) not in (int, float) or not math.isfinite(value) or value < 0 or (field.endswith('max') and value == 0):
            raise ValueError(field + ' must be finite and nonnegative (ratio_max strictly positive)')
    for field in ('switch_copy', 'switch_to_gpu_link_on', 'symmetry'):
        if type(getattr(ip, field)) is not bool:
            raise ValueError(field + ' must be boolean')
    if type(params.get('use_one_less_epoch', False)) is not bool:
        raise ValueError('use_one_less_epoch must be boolean')
    return SimpleNamespace(topology=tp, instance=ip)


def make_formulation(params):
    user = normalized_input(params)
    topology = {'Mesh': Mesh, 'DGX1': DGX1, 'NDv2': NDv2, 'DGX2': DGX2}[user.topology.name](user.topology)
    return AllGatherFormulation(user, topology)


def describe(params):
    """Describe effective topology and timing without optimizing or reading files."""
    formulation = make_formulation(params)
    output = {'topology': formulation.user_input.topology.name,
              'nodes': formulation.num_nodes, 'switch_indices': formulation.topology.switch_indices,
              'demand_endpoints': [i for i in formulation.nodes if i not in formulation.topology.switch_indices],
              'nonlocal_demands': sum(formulation.demand[s][d][c] for s, d, c in product(formulation.nodes, formulation.nodes, formulation.chunks)),
              'epoch_duration': formulation.epoch_duration, 'num_epochs': formulation.num_epochs,
              'capacity': formulation.topology.capacity, 'alpha': formulation.topology.alpha,
              'objective_type': formulation.user_input.instance.objective_type.value}
    formulation.model.scip.freeProb()
    return output


def add_ndv2_bridge_cuts(f):
    """A remote receipt requires an earlier crossing of its unique directed bridge.

    dist is a relaxation of earliest possession/forwarding time. Capacity
    competition and immediate switch forwarding restrictions can only delay
    those times. This derivation uses the discrete link rules of this specific
    model, including zero additional epochs for an instantaneous switch egress.
    No symmetry or replication assumptions about the returned schedule are used.
    """
    n = f.num_nodes
    if n != 16 or f.topology.switch_indices != [0]:
        raise ValueError("Unexpected native two-chassis NDv2 graph")
    delay = {}
    inf = 10**12
    dist = [[0 if i == j else inf for j in range(n)] for i in range(n)]
    for i in f.nodes:
        for j in f.nodes:
            if f.topology.capacity[i][j] <= 0:
                continue
            ticks = f.get_alpha_num_back(i, j)
            if f.get_link_type(i, j) != f.LinkType.SWITCH_GPU or f.user_input.instance.switch_to_gpu_link_on:
                ticks += 1 + f.get_beta_num_back(i, j)
            dist[i][j] = delay[i, j] = ticks
    for u in range(n):
        for i in range(n):
            for j in range(n):
                dist[i][j] = min(dist[i][j], dist[i][u] + dist[u][j])
    for side in (0, 1):
        crossing = [(i,j) for i,j in delay if i//8 == side and j//8 != side]
        if len(crossing) != 1:
            raise ValueError("Expected one directed bridge across this NDv2 cut")
        u,v = crossing[0]
        for s in f.nodes:
            if s//8 != side or s in f.topology.switch_indices:
                continue
            for c in f.chunks:
                # Expressions accumulate in fresh objects, avoiding repeated long
                # expression builds for destinations with the same latency.
                prefix = []
                for k in f.epochs:
                    current = gp.LinExpr(0.0) if not prefix else gp.LinExpr(prefix[-1])
                    current.add(f.flow[s][u][v][c][k])
                    prefix.append(current)
                for d in f.nodes:
                    if d//8 == side or not f.demand[s][d][c]:
                        continue
                    for k in f.epochs:
                        # A demand bit is measured at end of k. The corresponding
                        # next GPU buffer opens at k+1, including the final step's
                        # possibly stricter original terminal-delivery equation.
                        last = k + 1 - delay[u,v] - dist[v][d]
                        upper = 0 if last < 0 else prefix[min(last, f.num_epochs-1)]
                        f.model.addConstr(f.total_demand_sat[s][d][c][k] <= upper,
                                          name=f"ndv2_bridge_{s}_{d}_{c}_{k}")


def build_model(params):
    """Build exactly the supported original encode_problem MILP, without solving."""
    formulation = make_formulation(params)
    formulation.model.scip.freeProb()
    formulation.model = gp.Model('AllGather_MILP')
    formulation.initialize_variables()
    formulation.destination_constraints()
    formulation.node_constraints()
    formulation.capacity_constraints()
    if isinstance(formulation.topology, NDv2) and formulation.topology.chassis == 2:
        add_ndv2_bridge_cuts(formulation)
    if params.get('use_one_less_epoch', False):
        formulation.use_one_less_epoch()
    if formulation.user_input.instance.symmetry:
        formulation.add_symmetry_constraints()
    formulation.model.setObjective(formulation.objective_formulation(formulation.user_input.instance.objective_type))
    return formulation.model.scip
