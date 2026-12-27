"""Joint demand paths and hierarchical reconciliation.

Marginal quantiles do not add across sites. Paths are drawn with the Schaake shuffle (Clark et al.,
2004): each path takes one block of consecutive past days, the same block for every site, and uses the
ranks of its seasonal differences as probabilities in the forecast quantile functions. Marginals stay
those of the forecast; dependence across sites and leads is the empirical one. Summing paths bottom-up
is coherent by construction.
"""

import numpy as np

from chronos_x.chronos.interfaces import History


def quantile_function(levels: tuple[float, ...], values: np.ndarray, u: np.ndarray) -> np.ndarray:
    """Piecewise-linear between levels, linear beyond the outermost pair, clipped at zero."""
    lv, v = np.asarray(levels), np.asarray(values, float)
    out = np.interp(u, lv, v)
    lo, hi = (v[1] - v[0]) / (lv[1] - lv[0]), (v[-1] - v[-2]) / (lv[-1] - lv[-2])
    out = np.where(u < lv[0], v[0] - (lv[0] - u) * lo, out)
    out = np.where(u > lv[-1], v[-1] + (u - lv[-1]) * hi, out)
    return np.clip(out, 0, None)


def dependence_blocks(histories: list[History], horizon: int) -> np.ndarray:
    """(blocks, sites, horizon) seasonal differences on dates where every site reported.

    Only their ranks are used. Censored days stay in: sales at a stock-out are a lower bound that still
    ranks as a high day, while dropping them would leave almost no complete block.
    """
    start = max(h.start for h in histories)
    last = min(h.last for h in histories)
    n = (last - start).days + 1
    y = np.stack([h.values[h.index(start) : h.index(start) + n] for h in histories])
    d = y[:, 7:] - y[:, :-7]
    if d.shape[1] < horizon:
        return np.empty((0, len(histories), horizon))
    w = np.lib.stride_tricks.sliding_window_view(d, horizon, axis=1).transpose(1, 0, 2)
    return w[np.isfinite(w).all(axis=(1, 2))]


def sample_paths(
    quantiles: np.ndarray, levels: tuple[float, ...], blocks: np.ndarray, n: int, seed: int
) -> np.ndarray:
    """quantiles: (sites, horizon, levels) -> integer paths (n, sites, horizon)."""
    sites, horizon, _ = quantiles.shape
    rng = np.random.default_rng(seed)
    if len(blocks) < 20:
        raise ValueError(f"only {len(blocks)} complete dependence blocks; need 20")
    pick = np.concatenate([rng.permutation(len(blocks)) for _ in range(n // len(blocks) + 1)])[:n]
    draw = blocks[pick] + rng.uniform(-1e-6, 1e-6, (n, sites, horizon))  # break ties
    u = (draw.argsort(axis=0).argsort(axis=0) + rng.random((n, sites, horizon))) / n
    out = np.empty((n, sites, horizon))
    for i in range(sites):
        for h in range(horizon):
            out[:, i, h] = quantile_function(levels, quantiles[i, h], u[:, i, h])
    return np.round(out)


def summing_matrix(regions: list[str]) -> tuple[np.ndarray, list[str]]:
    """Rows: total, each region, then each site."""
    names = sorted(set(regions))
    rows = [np.ones(len(regions))] + [np.array([r == g for r in regions], float) for g in names]
    return np.vstack([*rows, np.eye(len(regions))]), ["total", *(f"region:{g}" for g in names)]


def shrinkage_covariance(residuals: np.ndarray) -> np.ndarray:
    """Schäfer-Strimmer shrinkage of correlations towards zero. residuals: (rows, nodes)."""
    n = len(residuals)
    x = residuals - residuals.mean(axis=0)
    sd = x.std(axis=0, ddof=1)
    sd[sd == 0] = 1e-6
    z = x / sd
    r = z.T @ z / (n - 1)
    w = z[:, :, None] * z[:, None, :]
    var = n / (n - 1) ** 3 * ((w - w.mean(axis=0)) ** 2).sum(axis=0)
    off = ~np.eye(len(sd), dtype=bool)
    denom = (r[off] ** 2).sum()
    lam = float(np.clip(var[off].sum() / denom, 0, 1)) if denom > 0 else 1.0
    shrunk = np.where(off, (1 - lam) * r, 1.0)
    return shrunk * np.outer(sd, sd)


def mint(base: np.ndarray, s: np.ndarray, residuals: np.ndarray) -> np.ndarray:
    """MinT(shrink) reconciliation (Wickramasuriya et al., 2019). base: (nodes, horizon)."""
    if len(residuals) < 2 * s.shape[0]:
        raise ValueError(f"{len(residuals)} residual rows are too few for {s.shape[0]} nodes")
    w_inv = np.linalg.pinv(shrinkage_covariance(residuals))
    g = np.linalg.solve(s.T @ w_inv @ s, s.T @ w_inv)
    return s @ (g @ base)
