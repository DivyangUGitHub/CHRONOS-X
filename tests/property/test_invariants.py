"""Properties that must hold for any input, not only for chosen examples."""

from datetime import UTC, date, datetime, timedelta

import numpy as np
from hypothesis import given, settings
from hypothesis import strategies as st

from chronos_x.chronos.interfaces import QUANTILES, History, tidy_quantiles
from chronos_x.chronos.tabular.direct import DirectTrees
from chronos_x.features.lags import FEATURES, feature_matrix
from chronos_x.ingestion.revisions import Revision, latest_as_of, snapshot_digest
from chronos_x.oracle.allocation import Problem, allocate, violations

T0 = datetime(2026, 1, 1, tzinfo=UTC)
revisions = st.lists(
    st.builds(
        lambda s, d, r, v, h: Revision(s, date(2026, 1, 1) + timedelta(d), r, v, T0 + timedelta(hours=h)),
        st.sampled_from("ab"), st.integers(0, 3), st.integers(1, 4),
        st.none() | st.integers(0, 50).map(float), st.integers(0, 100),
    ),
    max_size=30, unique_by=lambda r: (r.series_id, r.period, r.revision),
)  # fmt: skip


@given(revisions, st.integers(0, 100), st.randoms(use_true_random=False))
def test_a_snapshot_ignores_arrival_order_and_everything_later(rows, hour, rnd):
    cutoff = T0 + timedelta(hours=hour)
    want = latest_as_of(rows, cutoff)
    known = [r for r in rows if r.visible_at <= cutoff]
    rnd.shuffle(known)
    assert latest_as_of(known, cutoff) == want
    cells = {k: (r.revision, r.value) for k, r in want.items()}
    assert snapshot_digest(cells) == snapshot_digest(dict(reversed(cells.items())))


@given(st.lists(st.floats(-1e6, 1e6), min_size=7, max_size=7))
def test_tidy_quantiles_never_cross_and_stay_nonnegative(raw):
    q = tidy_quantiles(np.array(raw))
    assert (np.diff(q) >= 0).all() and (q >= 0).all()


@given(st.lists(st.integers(0, 500), min_size=30, max_size=90), st.integers(1, 90),
       st.integers(0, 2**32 - 1))  # fmt: skip
def test_features_read_nothing_after_the_anchor(past, lead, seed):
    a = len(past) - 1
    rng = np.random.default_rng(seed)
    rows = [feature_matrix(np.append(np.array(past, float), rng.normal(size=100)), date(2025, 1, 1),
                           np.array([a]), np.array([a + lead])) for _ in range(2)]  # fmt: skip
    np.testing.assert_array_equal(*rows)


@settings(max_examples=25, deadline=None)
@given(st.lists(st.tuples(st.integers(0, 9), st.integers(0, 9)), min_size=1, max_size=4),
       st.integers(0, 12), st.tuples(st.integers(0, 5), st.integers(0, 5)))  # fmt: skip
def test_a_returned_plan_is_always_feasible(demand, capacity, minimum):
    p = Problem(np.array(demand), (4, 1), (1, 1), capacity=capacity, min_qty=minimum)
    plan = allocate(p)
    if sum(minimum) > capacity:
        assert plan.status == "INFEASIBLE" and plan.quantities is None and plan.reasons
    else:
        assert plan.quantities is not None and not violations(p, np.array(plan.quantities))


def test_importance_finds_the_only_input_that_matters():
    class WeekdayOnly(DirectTrees):
        def _predict(self, x, quantiles):
            return np.repeat((x[:, [1]] - 2) % 7 + 0.5, len(quantiles), axis=1)

    h = History(date(2025, 1, 1), np.tile(np.arange(7.0), 30), np.zeros(210, bool))
    m = WeekdayOnly()
    m.max_lead = 7
    effect = m.importance(h, 100)
    assert set(effect) == set(FEATURES) and len(QUANTILES) == 7
    assert effect.pop("dow") > 1 and not any(effect.values())
