from datetime import UTC, date, datetime, time, timedelta
from typing import Any

import numpy as np
import pytest

from chronos_x.chronos.interfaces import QUANTILES, History
from chronos_x.chronos.selection.origins import backtest, history_as_of, rolling_origins
from chronos_x.chronos.statistical.naive import SeasonalNaive
from chronos_x.chronos.tabular.direct import DirectQuantileGBT
from chronos_x.core.clock import origin_instant
from chronos_x.evaluation.metrics import evaluate, seasonal_scale
from chronos_x.features.lags import feature_row
from chronos_x.ingestion.revisions import Revision

START = date(2025, 1, 6)
PATTERN = [10, 12, 15, 11, 9, 20, 25]


def weekly_history(weeks: int) -> History:
    v = np.array(PATTERN * weeks, float)
    return History(START, v, np.zeros(len(v), bool))


def test_t04_weekly_naive_is_exact_on_repeating_sequence() -> None:
    h = weekly_history(10)
    m = SeasonalNaive()
    m.fit(h, 14)
    targets = [h.last + timedelta(i) for i in range(1, 15)]
    pred = m.predict(targets, QUANTILES)
    expected = np.array([PATTERN[(len(h.values) + i) % 7] for i in range(14)], float)
    assert np.abs(pred[:, QUANTILES.index(0.5)] - expected).max() == 0
    # zero residual spread -> degenerate interval collapses on the point
    assert np.ptp(pred, axis=1).max() == 0


def test_t04_mase_denominator_zero_is_flagged_undefined() -> None:
    h = weekly_history(4)
    scale = seasonal_scale(h.labels())
    assert scale == 0
    y = np.array([10.0, 12.0])
    q = np.tile(y[:, None], (1, len(QUANTILES)))
    out = evaluate(y, q, QUANTILES, np.full(2, scale))
    assert out["mase"] is None and out["mae"] == 0


def test_wape_undefined_on_all_zero_actuals() -> None:
    y = np.zeros(3)
    q = np.ones((3, len(QUANTILES)))
    assert evaluate(y, q, QUANTILES, np.ones(3))["wape"] is None


def test_metrics_against_hand_values() -> None:
    levels = (0.1, 0.5, 0.9)
    y = np.array([10.0, 20.0])
    q = np.array([[8.0, 12.0, 14.0], [15.0, 18.0, 19.0]])
    out = evaluate(y, q, levels, np.array([2.0, 2.0]))
    assert out["mae"] == pytest.approx(2.0)
    assert out["bias"] == pytest.approx(0.0)  # +2 and -2
    assert out["mase"] == pytest.approx(1.0)
    assert out["coverage_80"] == pytest.approx(0.5)  # 20 is above 19
    # pinball by hand: row1 [0.1*2, 0.5*2, 0.1*4]=[0.2,1,0.4]; row2 [0.5,1,0.9]; mean of 6 = 4.0/6
    assert out["pinball"] == pytest.approx(4.0 / 6)


def test_t02_future_values_do_not_change_features() -> None:
    rng = np.random.default_rng(0)
    v = rng.poisson(50, 200).astype(float)
    anchor = 150
    rows = [feature_row(v, START, anchor, anchor + lead) for lead in range(1, 31)]
    v2 = v.copy()
    v2[anchor + 1 :] = rng.poisson(500, len(v2) - anchor - 1)  # rewrite every future label
    rows2 = [feature_row(v2, START, anchor, anchor + lead) for lead in range(1, 31)]
    np.testing.assert_array_equal(np.array(rows), np.array(rows2))


def _ledger(values: np.ndarray) -> list[Revision]:
    return [
        Revision("s", START + timedelta(i), 1, float(x),
                 visible_at=datetime.combine(START + timedelta(i + 1), datetime.min.time(), UTC)
                 + timedelta(hours=6))
        for i, x in enumerate(values)
    ]  # fmt: skip


def test_t02_backtest_forecasts_ignore_later_data() -> None:
    rng = np.random.default_rng(1)
    v = (100 + 20 * np.sin(np.arange(220) * 2 * np.pi / 7) + rng.normal(0, 5, 220)).round()
    origin = START + timedelta(180)
    models = {
        "seasonal_naive": SeasonalNaive,
        "gbt_quantile": lambda: DirectQuantileGBT(max_iter=30),
    }
    cutoff = origin_instant(START + timedelta(219))
    a, _ = backtest(_ledger(v), cutoff, [origin], 7, models, QUANTILES)
    v2 = v.copy()
    v2[181 + 7 :] += 1000  # change everything after the horizon: forecasts must not move
    b, _ = backtest(_ledger(v2), cutoff, [origin], 7, models, QUANTILES)
    for fa, fb in zip(a, b, strict=True):
        np.testing.assert_array_equal(fa.q, fb.q)


def test_rolling_origins_leave_full_horizon_matured() -> None:
    cutoff = date(2026, 1, 31)
    origins = rolling_origins(cutoff, horizon=7, n=4)
    assert len(origins) == 4 and origins == sorted(origins)
    assert origins[-1] + timedelta(7) < cutoff - timedelta(1)


def test_gbt_emits_all_leads_monotone_nonnegative() -> None:
    rng = np.random.default_rng(2)
    v = rng.poisson(30, 160).astype(float)
    v[[20, 50, 51]] = np.nan
    cens = np.zeros(160, bool)
    cens[[10, 70]] = True
    h = History(START, v, cens)
    m = DirectQuantileGBT(max_iter=30)
    m.fit(h, 14)
    targets = [h.last + timedelta(i) for i in range(1, 15)]
    q = m.predict(targets, QUANTILES)
    assert q.shape == (14, len(QUANTILES))
    assert (np.diff(q, axis=1) >= 0).all() and (q >= 0).all()
    assert len(m.y) > 0 and not np.isnan(m.y).any()


def test_gbt_refuses_short_history() -> None:
    h = weekly_history(4)
    with pytest.raises(ValueError):
        DirectQuantileGBT().fit(h, 7)


def test_t02_training_matrix_equals_prefix_only_features() -> None:
    from chronos_x.features.lags import feature_matrix

    rng = np.random.default_rng(3)
    v = rng.poisson(40, 120).astype(float)
    v[[5, 33, 90]] = np.nan
    anchors = np.array([30, 60, 60, 100, 110])
    targets = anchors + np.array([1, 7, 13, 9, 9])
    full = feature_matrix(v, START, anchors, targets)
    prefix = np.array([feature_row(v, START, a, t) for a, t in zip(anchors, targets, strict=True)])
    np.testing.assert_array_equal(full, prefix)


def test_cqr_hand_values_and_coverage_repair() -> None:
    from chronos_x.chronos.uncertainty.calibrate import fit_cqr

    levels = (0.1, 0.5, 0.9)
    # Ten labels, constant forecast interval [9, 11]; scores max(9 - y, y - 11).
    y = np.array([10, 10, 12, 8, 13, 10, 7, 10, 14, 10], float)
    q = np.tile([9.0, 10.0, 11.0], (10, 1))
    cal = fit_cqr(y, q, levels)
    assert cal is not None and cal.n == 10
    # scores: -1,-1,1,1,2,-1,2,-1,3,-1 ; level min(1, 0.8 * 1.1) = 0.88 -> 'higher' quantile = 2
    assert cal.offsets[(0.1, 0.9)] == 2.0
    widened = cal.apply(q, levels)
    np.testing.assert_array_equal(widened[0], [7.0, 10.0, 13.0])
    assert np.mean((y >= widened[:, 0]) & (y <= widened[:, 2])) >= 0.8


def test_cqr_needs_minimum_scores() -> None:
    from chronos_x.chronos.uncertainty.calibrate import fit_cqr

    assert fit_cqr(np.ones(3), np.ones((3, 3)), (0.1, 0.5, 0.9)) is None


def test_rolling_cqr_ignores_labels_not_visible_at_the_origin() -> None:
    from dataclasses import replace

    from chronos_x.chronos.selection.origins import calibrate_folds

    rng = np.random.default_rng(5)
    v = (100 + 20 * np.sin(np.arange(260) * 2 * np.pi / 7) + rng.normal(0, 8, 260)).round()
    led = _ledger(v)
    cutoff = origin_instant(START + timedelta(259))
    origins = [START + timedelta(d) for d in (150, 157, 164, 171, 178, 185)]
    folds, _ = backtest(led, cutoff, origins, 7, {"seasonal_naive": SeasonalNaive}, QUANTILES)
    base, _ = calibrate_folds(led, folds, QUANTILES)
    # A large correction to a day inside fold 4's horizon, published only after the last origin.
    day = origins[4] + timedelta(3)
    late = datetime.combine(origins[-1] + timedelta(1), datetime.min.time(), UTC)
    corrected = led + [replace(led[(day - START).days], revision=2, value=999.0, visible_at=late)]
    again, _ = calibrate_folds(corrected, folds, QUANTILES)
    for a, b in zip(base, again, strict=True):
        np.testing.assert_array_equal(a.q, b.q)
    assert any(
        not np.array_equal(a.q, f.q) for a, f in zip(base, folds, strict=True)
    )  # it did calibrate


def test_baseline_point_rules_against_hand_values() -> None:
    from chronos_x.chronos.statistical.baselines import croston, drift, last_value, trailing_mean

    past = np.array([10.0, np.nan, 14.0, 16.0])
    assert last_value(past, 3) == 16.0
    assert trailing_mean(past, 1) == pytest.approx(40 / 3)
    # drift: slope (16 - 10) / 3 = 2 per day; lead 2 from the last index -> 16 + 2 * 2 = 20
    assert drift(past, 2) == pytest.approx(20.0)
    # croston alpha 0.1 on 0,3,0,0,6: size 3 -> 3.3; gap 2 -> 2 + 0.1 * (3 - 2) = 2.1
    assert croston(np.array([0, 3, 0, 0, 6.0]), 1) == pytest.approx(3.3 / 2.1)
    assert croston(np.zeros(5), 1) == 0.0


@pytest.mark.parametrize("name", ["last_value", "trailing_mean", "drift", "croston"])
@pytest.mark.parametrize(
    "kind", ["constant", "intermittent", "short", "missing", "zero"]
)  # T05 fixtures
def test_t05_baselines_give_valid_outputs_or_explain(name: str, kind: str) -> None:
    from chronos_x.chronos.statistical.baselines import BASELINES

    rng = np.random.default_rng(7)
    v = {
        "constant": np.full(90, 12.0),
        "intermittent": np.where(rng.random(90) < 0.2, rng.integers(1, 6, 90), 0).astype(float),
        "short": np.array([5.0, 7.0, 6.0]),
        "missing": np.where(rng.random(90) < 0.3, np.nan, rng.poisson(20, 90)).astype(float),
        "zero": np.zeros(90),
    }[kind]
    h = History(START, v, np.zeros(len(v), bool))
    m = BASELINES[name]()
    targets = [h.last + timedelta(i) for i in range(1, 8)]
    try:
        m.fit(h, 7)
    except ValueError as e:  # documented refusal, never a silent bad forecast
        assert kind == "short" and "needs" in str(e)
        return
    q = m.predict(targets, QUANTILES)
    assert q.shape == (7, len(QUANTILES)) and np.isfinite(q).all()
    assert (q >= 0).all() and (np.diff(q, axis=1) >= 0).all()
    if kind in ("constant", "zero") and name != "drift":
        assert np.ptp(q) == 0  # no spread where errors are all zero


def test_row_quantile_matches_numpy() -> None:
    from chronos_x.features.lags import row_quantile

    rng = np.random.default_rng(3)
    w = np.round(rng.normal(100, 30, (4000, 28)), 1)
    w[rng.random(w.shape) < rng.random((4000, 1))] = np.nan
    w[:3] = np.nan
    with pytest.warns(RuntimeWarning, match="All-NaN"):
        np.testing.assert_array_equal(row_quantile(w, 0.9), np.nanquantile(w, 0.9, axis=1))


def test_t05_clock_changes_keep_one_period_per_local_day() -> None:
    """London moves its clocks on 2025-03-30 and 2025-10-26. Local offsets are explicit, so each day
    stays one period, instants are ordered, and the evening cutoff sees the same reports."""
    from zoneinfo import ZoneInfo

    from chronos_x.fixtures.generate import CSV_COLUMNS
    from chronos_x.ingestion.validate import parse_csv

    zone = ZoneInfo("Europe/London")
    days = [date(2025, 1, 6) + timedelta(i) for i in range(330)]
    lines = [",".join(CSV_COLUMNS)]
    for i, d in enumerate(days):
        at = datetime.combine(d, time(10, 30), zone)
        out = datetime.combine(d + timedelta(1), time(6), zone)
        lines.append(f"e{i},dst,{d},{at.isoformat()},{out.isoformat()},1,{100 + 10 * d.weekday()},portions,false,t")  # fmt: skip
    parsed = parse_csv("\n".join(lines).encode(), 1000)
    assert [e.period for e in parsed.events] == days
    assert {e.event_at.astimezone(UTC).hour for e in parsed.events} == {
        9,
        10,
    }  # winter and summer offsets
    ledger = [Revision("dst", e.period, 1, e.value, e.available_at) for e in parsed.events]
    for change in (date(2025, 3, 30), date(2025, 10, 26)):
        h = history_as_of(ledger, origin_instant(change + timedelta(1)))
        assert h.last == change and np.isfinite(h.values).all()
        m = SeasonalNaive()
        m.fit(h, 7)
        q = m.predict([change + timedelta(k) for k in range(1, 8)], (0.1, 0.5, 0.9))
        assert (
            q[:, 1] == [100 + 10 * (change + timedelta(k)).weekday() for k in range(1, 8)]
        ).all()
    naive = "\n".join(lines[:1] + [lines[1].replace("+00:00", "")])
    assert parse_csv(naive.encode(), 10).events == []  # an ambiguous local time is refused


def test_sliding_window_origins_ignore_older_history() -> None:
    ledger = [Revision("s", date(2024, 1, 1) + timedelta(i), 1, 50.0 if i < 200 else 90.0,
                       origin_instant(date(2024, 1, 1) + timedelta(i))) for i in range(420)]  # fmt: skip
    cutoff = origin_instant(date(2024, 1, 1) + timedelta(419))
    origins = rolling_origins(cutoff.date(), 7, 2)
    seen: list[int] = []

    class Spy:
        info = None
        notes: list[str] = []

        def fit(self, h: Any, max_lead: int) -> None:
            seen.append(len(h.values))

        def predict(self, targets: Any, quantiles: Any) -> Any:
            return np.zeros((len(targets), len(quantiles)))

    backtest(ledger, cutoff, origins, 7, {"spy": Spy}, (0.1, 0.5, 0.9), window=150)  # type: ignore[dict-item]
    assert seen == [150, 150]
