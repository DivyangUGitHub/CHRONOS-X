"""Allowlist of model families. Jobs and artifact loading can only construct names listed here."""

from collections.abc import Callable

from chronos_x.chronos.interfaces import Forecaster
from chronos_x.chronos.statistical.baselines import BASELINES
from chronos_x.chronos.statistical.naive import SeasonalNaive
from chronos_x.chronos.statistical.state_space import STATE_SPACE
from chronos_x.chronos.tabular.boosters import LightGBMQuantile, XGBoostQuantile
from chronos_x.chronos.tabular.direct import DirectQuantileGBT
from chronos_x.chronos.tabular.random_forest import QuantileForest
from chronos_x.core.settings import get_settings

NEURAL = ("lstm", "nbeats", "tft", "patchtst")
NEURAL_EPOCHS = {"smoke": 2, "local": 25}  # smoke is a wiring check, not a trained model


def _neural(kind: str, budget: str) -> Callable[[int], Forecaster]:
    def make(seed: int) -> Forecaster:
        from chronos_x.chronos.neural.trainer import NeuralForecaster  # torch loads only if used

        return NeuralForecaster(kind, seed, NEURAL_EPOCHS[budget], get_settings().worker_threads)

    return make


def models(budget: str = "local") -> dict[str, Callable[[int], Forecaster]]:
    return {
        "seasonal_naive": lambda seed: SeasonalNaive(),
        **{name: (lambda seed, make=make: make()) for name, make in BASELINES.items()},  # type: ignore[misc]
        **{name: (lambda seed, make=make: make()) for name, make in STATE_SPACE.items()},  # type: ignore[misc]
        "gbt_quantile": lambda seed: DirectQuantileGBT(seed=seed),
        "random_forest": lambda seed: QuantileForest(seed, threads=get_settings().worker_threads),
        "xgboost": lambda seed: XGBoostQuantile(seed, threads=get_settings().worker_threads),
        "lightgbm": lambda seed: LightGBMQuantile(seed, threads=get_settings().worker_threads),
        **{k: _neural(k, budget) for k in NEURAL},
    }


MODEL_NAMES = tuple(models())
