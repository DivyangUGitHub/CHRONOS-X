"""Quantile regression forest (Meinshausen, 2006) on scikit-learn trees.

The forest is grown on squared error; a prediction weights every training label by how often it
shares a leaf with the query row, and reads quantiles from that weighted distribution. The trees are
kept as plain arrays and traversed here, so a saved model needs no pickle and reloads exactly.
"""

from typing import Any

import numpy as np
from sklearn.ensemble import RandomForestRegressor

from chronos_x.chronos.interfaces import History, ModelInfo
from chronos_x.chronos.tabular.direct import WARMUP, Arrays, DirectTrees


class QuantileForest(DirectTrees):
    info = ModelInfo("random_forest", min_history=WARMUP + 28, multi_step="direct, lead feature",
                     uncertainty="leaf-weighted empirical quantiles")  # fmt: skip

    def __init__(self, seed: int = 42, trees: int = 80, threads: int = 2):
        super().__init__(seed)
        self.trees, self.threads = trees, threads

    def fit(self, history: History, max_lead: int) -> None:
        super().fit(history, max_lead)
        with np.errstate(all="ignore"):
            counts = np.isfinite(self.x).sum(axis=0)
            sums = np.nansum(self.x, axis=0)
        self.fill = np.divide(sums, counts, out=np.zeros(len(sums)), where=counts > 0)
        x = self._impute(self.x)
        rf = RandomForestRegressor(self.trees, min_samples_leaf=5, max_features=0.5,
                                   n_jobs=self.threads, random_state=self.seed).fit(x, self.y)  # fmt: skip
        ts = [e.tree_ for e in rf.estimators_]
        self.nodes: Arrays = {
            "offset": np.cumsum([0] + [t.node_count for t in ts]).astype(np.int64),
            "left": np.concatenate([t.children_left for t in ts]).astype(np.int64),
            "right": np.concatenate([t.children_right for t in ts]).astype(np.int64),
            "feature": np.concatenate([t.feature for t in ts]).astype(np.int64),
            "threshold": np.concatenate([t.threshold for t in ts]).astype(np.float64),
        }
        self.leaves = np.stack([self._apply(x, t) for t in range(self.trees)])

    def _impute(self, x: np.ndarray) -> np.ndarray:
        return np.where(np.isfinite(x), x, self.fill).astype(np.float32)

    def _apply(self, x: np.ndarray, tree: int) -> np.ndarray:
        n, base = self.nodes, self.nodes["offset"][tree]
        node = np.zeros(len(x), np.int64)
        active = np.arange(len(x))
        while len(active):
            at = base + node[active]
            inner = n["left"][at] >= 0
            active, at = active[inner], at[inner]
            go_left = x[active, n["feature"][at]] <= n["threshold"][at]
            node[active] = np.where(go_left, n["left"][at], n["right"][at])
        return node

    def _predict(self, x: np.ndarray, quantiles: tuple[float, ...]) -> np.ndarray:
        x = self._impute(x)
        w = np.zeros((len(x), len(self.y)))
        for t in range(self.trees):
            same = self._apply(x, t)[:, None] == self.leaves[t][None, :]
            w += same / same.sum(axis=1, keepdims=True)
        order = np.argsort(self.y, kind="stable")
        cdf = np.cumsum(w[:, order], axis=1) / self.trees
        idx = [np.minimum((cdf < q - 1e-12).sum(axis=1), len(order) - 1) for q in quantiles]
        return self.y[order][np.column_stack(idx)]

    def state(self) -> tuple[dict[str, Any], Arrays]:
        return {"trees": self.trees}, self.nodes | {
            "y": self.y, "fill": self.fill, "leaves": self.leaves}  # fmt: skip

    def restore(
        self, history: History, max_lead: int, meta: dict[str, Any], arrays: Arrays
    ) -> None:
        self.h, self.max_lead, self.trees = history, max_lead, int(meta["trees"])
        self.y, self.fill, self.leaves = arrays["y"], arrays["fill"], arrays["leaves"]
        self.nodes = {k: arrays[k] for k in ("offset", "left", "right", "feature", "threshold")}
