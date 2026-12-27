"""Direct multi-horizon tree models.

One pooled model is trained on (anchor, lead) rows built from the visible history: features read
only data up to the anchor, labels are later visible, uncensored values. Lead is a feature, so a
single model serves every horizon (no recursion).
"""

from datetime import date
from typing import Any

import numpy as np
from sklearn.ensemble import HistGradientBoostingRegressor

from chronos_x.chronos.interfaces import (
    QUANTILES,
    History,
    ModelInfo,
    RefitOnLoad,
    tidy_quantiles,
)
from chronos_x.features.lags import FEATURES, feature_matrix

WARMUP = 56  # days of history before the first training anchor
MAX_ROWS = 20_000  # seeded row sample above this bounds long-horizon training


class DirectTrees:
    info: ModelInfo

    def __init__(self, seed: int = 42):
        self.seed = seed
        self.notes: list[str] = []

    def training_rows(
        self, history: History, max_lead: int, first: int = WARMUP
    ) -> tuple[np.ndarray, np.ndarray]:
        labels, n = history.labels(), len(history.values)
        a, lead = np.meshgrid(np.arange(first, n - 1), np.arange(1, max_lead + 1), indexing="ij")
        anchors, targets = a.ravel(), (a + lead).ravel()
        keep = targets < n
        anchors, targets = anchors[keep], targets[keep]
        keep = ~np.isnan(labels[targets])
        anchors, targets = anchors[keep], targets[keep]
        if len(anchors) > MAX_ROWS:
            pick = np.sort(
                np.random.default_rng(self.seed).choice(len(anchors), MAX_ROWS, replace=False)
            )
            self.notes.append(f"sampled {MAX_ROWS} of {len(anchors)} training rows")
            anchors, targets = anchors[pick], targets[pick]
        x = feature_matrix(history.values, history.start, anchors, targets, history.exog)
        return x, labels[targets]

    def fit(self, history: History, max_lead: int) -> None:
        if len(history.values) < self.info.min_history:
            raise ValueError(f"needs {self.info.min_history} days of history")
        self.h, self.max_lead = history, max_lead
        self.x, self.y = self.training_rows(history, max_lead)
        if len(self.y) < 30:
            raise ValueError("fewer than 30 usable training rows")
        self._reset()

    def rebase(self, history: History) -> None:
        self.h = history

    def _reset(self) -> None:
        """Forget fitted learners; they are trained lazily for the quantiles requested."""

    def _predict(self, x: np.ndarray, quantiles: tuple[float, ...]) -> np.ndarray:
        raise NotImplementedError

    def predict(self, targets: list[date], quantiles: tuple[float, ...]) -> np.ndarray:
        anchor = len(self.h.values) - 1
        leads = [(t - self.h.last).days for t in targets]
        if max(leads) > self.max_lead:
            raise ValueError(f"lead {max(leads)} beyond fitted max_lead {self.max_lead}")
        x = feature_matrix(self.h.values, self.h.start, np.full(len(leads), anchor),
                           anchor + np.array(leads), self.h.exog)  # fmt: skip
        return tidy_quantiles(self._predict(x, quantiles))

    def importance(self, history: History, first: int) -> dict[str, float]:
        """Relative rise in pinball loss when one input is shuffled, on anchors from `first` on.

        Correlated inputs share credit, and none of this says what causes demand."""
        x, y = self.training_rows(history, min(7, self.max_lead), first)
        if len(y) == 0:
            return {}
        rng, tau = np.random.default_rng(self.seed), np.array(QUANTILES)

        def loss(rows: np.ndarray) -> float:
            d = y[:, None] - self._predict(rows, QUANTILES)
            return float(np.maximum(tau * d, (tau - 1) * d).mean())

        base, out = loss(x), {}
        for i, name in enumerate((*FEATURES, *(history.exog.names if history.exog else ()))):
            shuffled = x.copy()
            shuffled[:, i] = rng.permutation(x[:, i])
            out[name] = loss(shuffled) / base - 1 if base > 0 else 0.0
        return out


class DirectQuantileGBT(RefitOnLoad, DirectTrees):
    info = ModelInfo("gbt_quantile", min_history=WARMUP + 28, multi_step="direct, lead feature",
                     uncertainty="quantile loss per level")  # fmt: skip

    def __init__(self, seed: int = 42, max_iter: int = 100, max_depth: int = 4):
        super().__init__(seed)
        self.max_iter, self.max_depth = max_iter, max_depth

    def _reset(self) -> None:
        self.models: dict[float, HistGradientBoostingRegressor] = {}

    def _model(self, q: float) -> HistGradientBoostingRegressor:
        if q not in self.models:
            m = HistGradientBoostingRegressor(
                loss="quantile", quantile=q, max_iter=self.max_iter, max_depth=self.max_depth,
                learning_rate=0.06, min_samples_leaf=20, categorical_features=[1],
                random_state=self.seed,
            )  # fmt: skip
            self.models[q] = m.fit(self.x, self.y)
        return self.models[q]

    def _predict(self, x: np.ndarray, quantiles: tuple[float, ...]) -> np.ndarray:
        return np.column_stack([self._model(q).predict(x) for q in quantiles])


Arrays = dict[str, np.ndarray]


def text_array(text: str) -> np.ndarray:
    return np.frombuffer(text.encode(), np.uint8).copy()


def array_text(a: np.ndarray) -> str:
    return a.astype(np.uint8).tobytes().decode()


State = tuple[dict[str, Any], Arrays]
