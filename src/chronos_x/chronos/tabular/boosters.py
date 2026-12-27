"""XGBoost and LightGBM with native quantile objectives and native (non-pickle) model formats."""

from typing import Any

import numpy as np

from chronos_x.chronos.interfaces import QUANTILES, History, ModelInfo
from chronos_x.chronos.tabular.direct import (
    WARMUP,
    Arrays,
    DirectTrees,
    array_text,
    text_array,
)


class XGBoostQuantile(DirectTrees):
    info = ModelInfo("xgboost", min_history=WARMUP + 28, multi_step="direct, lead feature",
                     uncertainty="joint multi-quantile objective")  # fmt: skip

    def __init__(self, seed: int = 42, rounds: int = 150, threads: int = 2):
        super().__init__(seed)
        self.rounds, self.threads = rounds, threads

    def _reset(self) -> None:
        self.booster: Any = None
        self.levels: tuple[float, ...] = ()

    def _train(self, quantiles: tuple[float, ...]) -> None:
        import xgboost as xgb

        params = {
            "objective": "reg:quantileerror", "quantile_alpha": list(quantiles), "eta": 0.06,
            "max_depth": 4, "min_child_weight": 10, "tree_method": "hist", "subsample": 0.8,
            "nthread": self.threads, "seed": self.seed, "verbosity": 0,
        }  # fmt: skip
        self.booster = xgb.train(params, xgb.DMatrix(self.x, self.y), self.rounds)
        self.levels = quantiles

    def _predict(self, x: np.ndarray, quantiles: tuple[float, ...]) -> np.ndarray:
        import xgboost as xgb

        if not set(quantiles) <= set(self.levels):
            if not hasattr(self, "x"):
                raise ValueError(f"loaded model only has quantiles {self.levels}")
            self._train(tuple(quantiles))
        out = self.booster.predict(xgb.DMatrix(x)).reshape(len(x), len(self.levels))
        return out[:, [self.levels.index(q) for q in quantiles]].astype(float)

    def state(self) -> tuple[dict[str, Any], Arrays]:
        if self.booster is None:
            self._train(QUANTILES)
        raw = np.frombuffer(self.booster.save_raw("json"), np.uint8).copy()
        return {"levels": list(self.levels)}, {"booster": raw}

    def restore(
        self, history: History, max_lead: int, meta: dict[str, Any], arrays: Arrays
    ) -> None:
        import xgboost as xgb

        self.h, self.max_lead, self.levels = history, max_lead, tuple(meta["levels"])
        self.booster = xgb.Booster({"nthread": self.threads})
        self.booster.load_model(bytearray(arrays["booster"].astype(np.uint8).tobytes()))


class LightGBMQuantile(DirectTrees):
    info = ModelInfo("lightgbm", min_history=WARMUP + 28, multi_step="direct, lead feature",
                     uncertainty="quantile loss per level")  # fmt: skip

    def __init__(self, seed: int = 42, rounds: int = 120, threads: int = 2):
        super().__init__(seed)
        self.rounds, self.threads = rounds, threads

    def _reset(self) -> None:
        self.models: dict[float, Any] = {}

    def _model(self, q: float) -> Any:
        import lightgbm as lgb

        if q not in self.models:
            if not hasattr(self, "x"):
                raise ValueError(f"loaded model only has quantiles {sorted(self.models)}")
            params = {
                "objective": "quantile", "alpha": q, "learning_rate": 0.06, "num_leaves": 15,
                "min_data_in_leaf": 20, "num_threads": self.threads, "seed": self.seed,
                "deterministic": True, "force_row_wise": True, "verbosity": -1,
            }  # fmt: skip
            data = lgb.Dataset(self.x, self.y, categorical_feature=[1])
            self.models[q] = lgb.train(params, data, self.rounds)
        return self.models[q]

    def _predict(self, x: np.ndarray, quantiles: tuple[float, ...]) -> np.ndarray:
        return np.column_stack([self._model(q).predict(x) for q in quantiles])

    def state(self) -> tuple[dict[str, Any], Arrays]:
        for q in QUANTILES:
            self._model(q)
        levels = sorted(self.models)
        return {"levels": levels}, {
            f"m{i}": text_array(self.models[q].model_to_string()) for i, q in enumerate(levels)
        }

    def restore(
        self, history: History, max_lead: int, meta: dict[str, Any], arrays: Arrays
    ) -> None:
        import lightgbm as lgb

        self.h, self.max_lead = history, max_lead
        self.models = {
            q: lgb.Booster(model_str=array_text(arrays[f"m{i}"]))
            for i, q in enumerate(meta["levels"])
        }
