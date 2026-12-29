from datetime import UTC, date, datetime, timedelta

import numpy as np
import pytest

from chronos_x.chronos.statistical.naive import SeasonalNaive
from chronos_x.core.clock import origin_instant
from chronos_x.core.config import load_config
from chronos_x.ingestion.revisions import Revision
from chronos_x.janus import states
from chronos_x.janus.drift import Adwin, PageHinkley, calibrate_page_hinkley, psi, psi_threshold
from chronos_x.janus.jobs import analyse
from chronos_x.janus.promotion import compare
from chronos_x.janus.trace import Scored, trace
from chronos_x.mlops.artifacts import as_stored, digest

CFG, RULES = load_config("drift"), load_config("promotion")
D0 = date(2026, 1, 5)


def losses(rng: np.random.Generator, n: int, level: float = 0.8) -> np.ndarray:
    return np.abs(rng.normal(0, level, (n, 3))).mean(axis=1)


def scored(day: int, loss: float, series: str = "a", covered: bool = True) -> Scored:
    t = D0 + timedelta(day)
    at = datetime.combine(t, datetime.min.time(), UTC) + timedelta(1)
    return Scored(series, t - timedelta(1), t, 1, "ok", at, 1.0, 1.0, 1.0, loss, loss, covered)


def test_page_hinkley_false_alarms_stay_rare_and_shifts_are_found() -> None:
    false = found = 0
    for seed in range(60):
        rng = np.random.default_rng(seed)
        ref = losses(rng, 56)
        limit = calibrate_page_hinkley(ref, 0.05, 0.01, 60)
        for shifted in (False, True):
            ph = PageHinkley(limit)
            for x in ref:
                ph.update(float(x))
            ph.total = ph.low = 0.0
            hit = any([ph.update(float(x)) for x in losses(rng, 60, 1.6 if shifted else 0.8)])
            false, found = false + (hit and not shifted), found + (hit and shifted)
    assert false <= 6 and found >= 57


def test_adwin_cuts_on_an_increase_only() -> None:
    rng = np.random.default_rng(3)
    a = Adwin()
    assert not any(a.update(float(x)) for x in rng.normal(0.8, 0.1, 150))
    assert any([a.update(float(x)) for x in rng.normal(2.0, 0.1, 60)])
    b = Adwin()
    fell = [b.update(float(x)) for x in np.r_[rng.normal(2, 0.1, 80), rng.normal(0.8, 0.1, 80)]]
    assert not any(fell) and len(b.window) < 160  # the window adapts, but better is not an alarm


def test_psi_small_windows_do_not_alarm_on_noise() -> None:
    rng = np.random.default_rng(1)
    ref = rng.normal(100, 15, 56)
    limit = psi_threshold(ref, 28, 0.25)
    assert sum(psi(ref, rng.choice(ref, 28)) > limit for _ in range(100)) <= 5
    assert psi(ref, rng.normal(140, 15, 28)) > limit


def test_analyse_needs_reference_then_reports_persistent_loss_increase() -> None:
    rng = np.random.default_rng(5)
    x = np.r_[losses(rng, 80), losses(rng, 40, 2.4)]
    rows = [scored(i, float(v)) for i, v in enumerate(x)]
    assert analyse(rows[:40], CFG, 56)["alarms"] == []
    assert "collecting" in analyse(rows[:40], CFG, 56)["status"]
    out = analyse(rows, CFG, 56)
    assert out["degraded_on"] is not None
    assert date.fromisoformat(out["degraded_on"]) >= D0 + timedelta(80)


def test_unmatured_and_corrected_labels_do_not_leak_into_the_trace() -> None:
    """T10: a loss exists only once its report is visible, and uses the first visible report."""

    def rev(day: int, value: int, visible: datetime, n: int = 1) -> Revision:
        return Revision(
            series_id="a",period=D0 + timedelta(day), revision=n, visible_at=visible, value=value,
                        censored=False)  # fmt: skip

    led = [rev(i, 100, origin_instant(D0 + timedelta(i))) for i in range(30)]
    led[25] = rev(25, 70, origin_instant(D0 + timedelta(25)))
    led.append(rev(25, 100, origin_instant(D0 + timedelta(28)), 2))
    led[27] = rev(27, 500, origin_instant(D0 + timedelta(40)))  # arrives after the cutoff
    m = SeasonalNaive()
    cutoff = origin_instant(D0 + timedelta(29))
    from chronos_x.chronos.selection.origins import history_as_of

    m.fit(history_as_of(led, origin_instant(D0 + timedelta(20)), None), 7)
    out = trace("a", m, led, None, [D0 + timedelta(i) for i in range(20, 29)], cutoff, 1.0)
    by = {r.target: r for r in out}
    assert by[D0 + timedelta(27)].status == "missing"
    assert by[D0 + timedelta(27)].scaled_error is None
    corrected = by[D0 + timedelta(25)]
    assert (corrected.y, corrected.restated, corrected.scaled_error) == (70, 100, 30)


@pytest.mark.parametrize("old", sorted(states.STATES))
def test_only_people_promote_or_resume(old: str) -> None:
    assert not states.permitted(old, "PROMOTED", states.SYSTEM)
    assert states.permitted(old, "PROMOTED", states.REVIEWER) == (old == "REVIEW")
    if old != "PAUSED":
        assert states.permitted(old, "PAUSED", states.SYSTEM)
    assert not any(states.permitted("PAUSED", new, states.SYSTEM) for new in states.STATES)


def pair(n: int, factor: float, seed: int = 0, **kw: bool) -> tuple[list[Scored], list[Scored]]:
    rng = np.random.default_rng(seed)
    base = rng.gamma(4, 0.2, (n, 2))
    champ = [scored(i, base[i, j], "ab"[j]) for i in range(n) for j in range(2)]
    return champ, [
        scored(i, base[i, j] * factor, "ab"[j], **kw) for i in range(n) for j in range(2)
    ]


def test_promotion_protocol() -> None:
    def decision(n: int, factor: float, seconds: float = 1, **kw: bool) -> str:
        return compare(*pair(n, factor, **kw), RULES, seconds)["decision"]

    assert decision(28, 0.8) == "REVIEW"
    assert decision(10, 0.5) == "HOLD"  # too few pairs, however good it looks
    assert decision(28, 0.99) == "HOLD"  # below the minimum effect
    assert decision(28, 1.1) == "REJECT"
    assert decision(28, 0.8, seconds=1e4) == "REJECT"
    assert decision(28, 0.8, covered=False) == "REJECT"  # sharper but uncalibrated


def test_one_bad_segment_blocks_a_good_average() -> None:
    champ, new = pair(28, 0.5)
    worse = [r if r.series == "a" else scored((r.target - D0).days, r.scaled_wis * 2.6, "b") for r in new]  # type: ignore[operator]  # fmt: skip
    out = compare(champ, worse, RULES | {"max_segment_regression": 0.15}, 1)
    assert out["decision"] == "REJECT" and any("b is" in r for r in out["reasons"])


def test_evidence_digest_survives_storage_of_negative_zero() -> None:
    evidence = {"inputs": {"lead": -0.0, "dow": 0.1772}, "pairs": 67, "ci": [-0.2813, -0.0]}
    read_back = {"inputs": {"lead": 0.0, "dow": 0.1772}, "pairs": 67, "ci": [-0.2813, 0.0]}
    assert digest(evidence) != digest(read_back)  # what blocked an approval
    assert digest(as_stored(evidence)) == digest(read_back)
