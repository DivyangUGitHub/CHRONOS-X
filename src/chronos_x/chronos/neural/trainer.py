"""Windowing, chronological training and the forecaster wrapper shared by all four networks.

Leakage controls: gaps are filled from earlier same-weekday values only; mean and scale come from the
training block; validation is the latest block of anchors and training windows whose labels reach into
it are purged; covariates are read as published at each window's anchor.
"""

import copy
from datetime import date
from typing import Any

import numpy as np
import torch
from torch import Tensor

from chronos_x.chronos.interfaces import QUANTILES, History, ModelInfo, tidy_quantiles
from chronos_x.chronos.neural.networks import NETWORKS

LOOKBACK = 56
MIN_TRAIN_WINDOWS = 32


def causal_fill(v: np.ndarray, default: float) -> np.ndarray:
    out = v.copy()
    for i in np.flatnonzero(np.isnan(out)):
        out[i] = out[i - 7] if i >= 7 else default
    return out


def calendar(h: History, idx: np.ndarray) -> np.ndarray:
    dow = 2 * np.pi * ((h.start.weekday() + idx) % 7) / 7
    doy = 2 * np.pi * ((h.start.timetuple().tm_yday + idx) % 365.25) / 365.25
    return np.stack([np.sin(dow), np.cos(dow), np.sin(doy), np.cos(doy)], axis=-1)


def pinball(pred: Tensor, y: Tensor, mask: Tensor, levels: Tensor) -> Tensor:
    d = y[..., None] - pred
    loss = torch.maximum(levels * d, (levels - 1) * d).mean(-1)
    return (loss * mask).sum() / mask.sum().clamp(min=1)


class NeuralForecaster:
    def __init__(self, kind: str, seed: int = 42, epochs: int = 20, threads: int = 2):
        self.kind, self.seed, self.epochs, self.threads = kind, seed, epochs, threads
        self.info = ModelInfo(kind, LOOKBACK + 84, "direct multi-output", "joint pinball loss")
        self.notes: list[str] = []
        self.levels = QUANTILES
        self.history_loss: list[float] = []

    # ---- windows -------------------------------------------------------------------------
    def _windows(self, h: History, anchors: np.ndarray) -> tuple[Tensor, Tensor]:
        """Inputs for windows ending at each anchor (inclusive)."""
        v = (causal_fill(h.values, self.mean) - self.mean) / self.scale
        seen = np.isfinite(h.values).astype(float)
        past_i = anchors[:, None] + np.arange(1 - LOOKBACK, 1)
        fut_i = anchors[:, None] + np.arange(1, self.max_lead + 1)
        past = np.concatenate(
            [v[past_i][..., None], seen[past_i][..., None], calendar(h, past_i)[..., :2]], -1
        )
        future = calendar(h, fut_i)
        if self.exog_names:
            assert h.exog is not None
            rows = np.repeat(anchors, self.max_lead)
            m = h.exog.matrix(h.start, rows, fut_i.ravel())
            m = (np.where(np.isnan(m), self.exog_mean, m) - self.exog_mean) / self.exog_scale
            future = np.concatenate([future, m.reshape(len(anchors), self.max_lead, -1)], -1)
        return torch.tensor(past, dtype=torch.float32), torch.tensor(future, dtype=torch.float32)

    def _labels(self, h: History, anchors: np.ndarray) -> tuple[Tensor, Tensor]:
        padded = np.concatenate([h.labels(), np.full(self.max_lead, np.nan)])
        y = (padded[anchors[:, None] + np.arange(1, self.max_lead + 1)] - self.mean) / self.scale
        mask = np.isfinite(y)
        return (torch.tensor(np.where(mask, y, 0), dtype=torch.float32),
                torch.tensor(mask, dtype=torch.float32))  # fmt: skip

    def _build(self) -> None:
        future = 4 + len(self.exog_names)
        self.net = NETWORKS[self.kind](LOOKBACK, self.max_lead, 4, future, len(self.levels))

    # ---- training ------------------------------------------------------------------------
    def fit(self, history: History, max_lead: int) -> None:
        n = len(history.values)
        self.h, self.max_lead = history, max_lead
        anchors = np.arange(LOOKBACK - 1, n - 1)
        n_val = max(7, int(0.15 * len(anchors)))
        val = anchors[-n_val:]
        train = anchors[anchors + max_lead <= val[0]]  # purge labels that overlap validation
        if n < self.info.min_history or len(train) < MIN_TRAIN_WINDOWS:
            raise ValueError(f"only {max(len(train), 0)} training windows for horizon {max_lead}")
        block = history.values[: val[0] + 1]
        if not np.isfinite(block).any():
            raise ValueError("no observed values in the training block")
        self.mean, self.scale = float(np.nanmean(block)), float(np.nanstd(block)) or 1.0
        self.exog_names = history.exog.names if history.exog else ()
        self.exog_mean = np.zeros(len(self.exog_names))
        self.exog_scale = np.ones(len(self.exog_names))
        if history.exog:
            i = np.arange(1, val[0] + 1)
            m = history.exog.matrix(history.start, i - 1, i)
            ok = np.isfinite(m).any(axis=0)
            self.exog_mean[ok] = np.nanmean(m[:, ok], axis=0)
            self.exog_scale[ok] = np.nanstd(m[:, ok], axis=0)
            self.exog_scale[self.exog_scale < 1e-9] = 1.0
        torch.manual_seed(self.seed)
        self._build()
        self._train(history, train, val, self.epochs, lr=3e-3)

    def _train(self, h: History, train: np.ndarray, val: np.ndarray, epochs: int, lr: float,
               patience: int = 6) -> None:  # fmt: skip
        torch.set_num_threads(self.threads)
        rng = torch.Generator().manual_seed(self.seed)
        levels = torch.tensor(self.levels, dtype=torch.float32)
        x, f = self._windows(h, train)
        y, m = self._labels(h, train)
        vx, vf = self._windows(h, val)
        vy, vm = self._labels(h, val)
        opt = torch.optim.AdamW(self.net.parameters(), lr=lr, weight_decay=1e-3)
        best, best_state, stale = float("inf"), copy.deepcopy(self.net.state_dict()), 0
        for _ in range(epochs):
            self.net.train()
            for b in torch.randperm(len(x), generator=rng).split(32):
                opt.zero_grad()
                pinball(self.net(x[b], f[b]), y[b], m[b], levels).backward()
                torch.nn.utils.clip_grad_norm_(self.net.parameters(), 1.0)
                opt.step()
            self.net.eval()
            with torch.no_grad():
                loss = float(pinball(self.net(vx, vf), vy, vm, levels))
            self.history_loss.append(loss)
            if loss < best - 1e-5:
                best, best_state, stale = loss, copy.deepcopy(self.net.state_dict()), 0
            elif (stale := stale + 1) >= patience:
                break
        self.net.load_state_dict(best_state)
        self.net.eval()

    def update(self, history: History, reservoir: np.ndarray, recent_days: int = 56,
               epochs: int = 5) -> None:  # fmt: skip
        """Continual update: fine-tune on recent windows mixed with a bounded historical reservoir.

        `reservoir` holds anchor indices into `history` drawn earlier with a fixed seed. Scaling
        stays at its original values so old and new regimes share one representation.
        """
        self.h = history
        last = len(history.values) - 2
        val = np.arange(last - 6, last + 1)
        recent = np.arange(max(LOOKBACK - 1, last - recent_days), val[0] - self.max_lead + 1)
        old = reservoir[reservoir + self.max_lead <= val[0]]
        mix = np.concatenate([recent, old]).astype(int)
        if len(recent) < 7:
            raise ValueError("too few matured recent windows for an update")
        self._train(history, mix, val, epochs, lr=1e-3)

    # ---- inference and persistence -------------------------------------------------------
    def rebase(self, history: History) -> None:
        self.h = history

    def predict(self, targets: list[date], quantiles: tuple[float, ...]) -> np.ndarray:
        if not set(quantiles) <= set(self.levels):
            raise ValueError(f"trained for quantiles {self.levels}")
        leads = np.array([(t - self.h.last).days for t in targets])
        if leads.max() > self.max_lead:
            raise ValueError(f"lead {leads.max()} beyond fitted max_lead {self.max_lead}")
        with torch.no_grad():
            out = self.net(*self._windows(self.h, np.array([len(self.h.values) - 1])))[0].numpy()
        q = out[leads - 1][:, [self.levels.index(x) for x in quantiles]]
        return tidy_quantiles(q.astype(float) * self.scale + self.mean)

    def state(self) -> tuple[dict[str, Any], dict[str, np.ndarray]]:
        arrays = {f"net.{k}": v.numpy().copy() for k, v in self.net.state_dict().items()}
        arrays |= {"exog_mean": self.exog_mean, "exog_scale": self.exog_scale}
        return {"mean": self.mean, "scale": self.scale, "exog_names": list(self.exog_names)}, arrays

    def restore(
        self, history: History, max_lead: int, meta: dict[str, Any], arrays: dict[str, np.ndarray]
    ) -> None:
        self.h, self.max_lead = history, max_lead
        self.mean, self.scale = meta["mean"], meta["scale"]
        self.exog_names = tuple(meta["exog_names"])
        self.exog_mean, self.exog_scale = arrays["exog_mean"], arrays["exog_scale"]
        self._build()
        weights = {k[4:]: torch.tensor(v) for k, v in arrays.items() if k.startswith("net.")}
        self.net.load_state_dict(weights)
        self.net.eval()
