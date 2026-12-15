"""Exact projection of a full slot onto capacitated integral matchings."""
import numpy as np
from scipy.optimize import linear_sum_assignment


class Slot:
    """The same sparse action set is used by the DiT and every projection.

    Maximize (count, sum of probabilities) lexicographically. Each capacity
    unit is a row and each (destination, origin, chunk) is a column.
    """
    def __init__(self, state):
        net = state.net
        self.actions = state.candidates()
        self.size = len(self.actions)
        if not self.size:
            return
        s, i, j, c = self.actions.T
        links, link_id, count = np.unique(i * net.n + j, return_inverse=True, return_counts=True)
        demand, demand_id = np.unique((j * net.n + s) * net.chunks + c, return_inverse=True)
        # No link can use more units than its number of possible transmissions.
        units = np.minimum(count, net.cap.flat[links])
        base = np.full((len(links), len(demand)), -1, dtype=np.int64)
        base[link_id, demand_id] = np.arange(self.size)
        self.index = np.repeat(base, units, axis=0)
        self.rows, self.cols = np.nonzero(self.index >= 0)
        self.real_ids = self.index[self.rows, self.cols]
        nrows, ncols = self.index.shape
        self.bonus = float(min(nrows, ncols) + 1)
        # Every row also has a private zero-reward idle option.
        self.rewards = np.full((nrows, ncols + nrows), -1., dtype=np.float64)
        idx = np.arange(nrows)
        self.rewards[idx, ncols + idx] = 0.

    def project(self, probabilities):
        p = np.asarray(probabilities, dtype=np.float64)
        if p.shape != (self.size,) or not np.all((p >= 0) & (p <= 1)):
            raise ValueError("Expected a finite probability per candidate")
        result = np.zeros(self.size, dtype=bool)
        if not self.size:
            return result
        self.rewards[self.rows, self.cols] = self.bonus + p[self.real_ids]
        row, col = linear_sum_assignment(self.rewards, maximize=True)
        active = col < self.index.shape[1]
        ids = self.index[row[active], col[active]]
        if not len(ids) or (ids < 0).any():
            raise RuntimeError("Invalid matching returned")
        result[ids] = True
        return result
