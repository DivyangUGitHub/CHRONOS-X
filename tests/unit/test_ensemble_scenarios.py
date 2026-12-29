from datetime import UTC, date, datetime, time, timedelta

import numpy as np
import pytest

from chronos_x.chronos.interfaces import QUANTILES, History
from chronos_x.chronos.selection.ensemble import ensemble_folds, fit_combiner, fit_weights
from chronos_x.chronos.selection.origins import FoldRows
from chronos_x.chronos.uncertainty.scenarios import (
    dependence_blocks,
    mint,
    sample_paths,
    summing_matrix,
)
from chronos_x.ingestion.revisions import Revision

LEVELS = (0.1, 0.5, 0.9)
START = date(2025, 1, 6)


def test_weights_find_the_exact_mixture_and_stay_on_the_simplex() -> None:
    rng = np.random.default_rng(0)
    y = rng.normal(100, 10, 60)
    low, high = np.tile((y - 6)[:, None], 3), np.tile((y + 2)[:, None], 3)
    w = fit_weights(y, np.stack([low, high]), LEVELS)
    np.testing.assert_allclose(w, [0.25, 0.75], atol=1e-6)  # 0.25*(-6) + 0.75*2 = 0


def test_selector_picks_per_lead_bucket_and_thin_evidence_falls_back() -> None:
    y = np.full(40, 50.0)
    leads = np.tile([1, 10], 20)
    good_short = np.where(leads == 1, 50.0, 80.0)
    good_long = np.where(leads == 1, 80.0, 50.0)
    q = np.stack([np.tile(x[:, None], 3) for x in (good_short, good_long)])
    c = fit_combiner(("a", "b"), y, q, leads, LEVELS)
    np.testing.assert_allclose(c.apply("ensemble_selector", q, leads.tolist()), 50.0)
    thin = fit_combiner(("a", "b"), y[:5], q[:, :5], leads[:5], LEVELS)
    assert thin.fallback
    np.testing.assert_allclose(thin.apply("ensemble_weighted", q, leads.tolist()), 65.0)


def test_ensemble_folds_ignore_labels_that_were_not_visible_at_the_origin() -> None:
    def ledger(late: float) -> list[Revision]:
        out = []
        for i in range(60):
            d = START + timedelta(i)
            seen = datetime.combine(d + timedelta(1), time(6), UTC)
            out.append(Revision("s", d, 1, 100.0, seen))
            # A correction of every day, published only after the last origin.
            out.append(Revision("s", d, 2, late, datetime(2025, 6, 1, tzinfo=UTC)))
        return out

    folds = []
    for k in range(4):
        o = START + timedelta(14 + 7 * k)
        t = [o + timedelta(h) for h in range(1, 8)]
        for name, level in (("a", 100.0), ("b", 140.0)):
            folds.append(FoldRows(name, o, t, list(range(1, 8)), np.full(7, 100.0),
                                  np.full((7, 3), level), 1.0, 0))  # fmt: skip
    a, _, _ = ensemble_folds(ledger(100.0), folds, LEVELS)
    b, _, _ = ensemble_folds(ledger(900.0), folds, LEVELS)
    for fa, fb in zip(a, b, strict=True):
        np.testing.assert_array_equal(fa.q, fb.q)
    last = [f for f in a if f.model == "ensemble_weighted"][-1]
    np.testing.assert_allclose(last.q, 100.0)  # all weight on the correct member


def _histories(n: int = 200) -> list[History]:
    """Two strongly dependent sites and one independent site."""
    rng = np.random.default_rng(3)
    shared = rng.normal(0, 10, n)
    v = [100 + shared + rng.normal(0, 1, n), 60 + shared + rng.normal(0, 1, n), 80 + rng.normal(0, 10, n)]  # fmt: skip
    return [History(START, np.asarray(x), np.zeros(n, bool)) for x in v]


def test_t07_paths_keep_marginals_dependence_and_reconcile() -> None:
    blocks = dependence_blocks(_histories(), 7)
    base = np.array([70, 80, 90, 100, 110, 120, 130.0])
    q = np.tile(base, (3, 7, 1))
    paths = sample_paths(q, QUANTILES, blocks, 4000, seed=1)
    assert paths.shape == (4000, 3, 7) and (paths >= 0).all()
    np.testing.assert_allclose(np.quantile(paths[:, 0, 3], [0.1, 0.5, 0.9]), [80, 100, 120], atol=1)
    r = np.corrcoef(paths[:, :, 0].T)
    assert r[0, 1] > 0.85 and abs(r[0, 2]) < 0.2
    s, _ = summing_matrix(["x", "x", "y"])
    nodes = np.einsum("ks,nsh->nkh", s, paths)
    np.testing.assert_array_equal(nodes[:, 0], nodes[:, 1] + nodes[:, 2])  # total = regions
    # Dependent sites: the interval of the sum is narrower than the sum of marginal intervals.
    width = np.ptp(np.quantile(nodes[:, 0, 0], [0.1, 0.9]))
    assert width < 3 * 40
    np.testing.assert_array_equal(paths, sample_paths(q, QUANTILES, blocks, 4000, seed=1))


def test_mint_is_coherent_and_keeps_already_coherent_forecasts() -> None:
    s, names = summing_matrix(["x", "x", "y"])
    assert names == ["total", "region:x", "region:y"]
    rng = np.random.default_rng(0)
    residuals = (s @ rng.normal(0, 5, (3, 100))).T + rng.normal(0, 3, (100, 6))
    bottom = np.array([[10.0], [20.0], [30.0]])
    np.testing.assert_allclose(mint(s @ bottom, s, residuals), s @ bottom, atol=1e-8)
    fixed = mint(s @ bottom + rng.normal(0, 4, (6, 1)), s, residuals)
    np.testing.assert_allclose(fixed, s @ fixed[3:], atol=1e-8)
    with pytest.raises(ValueError, match="too few"):
        mint(s @ bottom, s, residuals[:5])
