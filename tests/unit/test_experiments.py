"""T16: null and positive controls, and the validity gates of the A/B laboratory."""

from dataclasses import replace

import numpy as np
import pytest

from chronos_x.oracle.experiments import Design, clusters_needed, holm, run

SMALL = Design(clusters_per_arm=20, days=14, missing_rate=0.0)


def test_sample_size_matches_the_textbook_value() -> None:
    # 2 * ((1.95996 + 0.84162) * 1 / 0.5)^2 = 62.8 -> 63, plus one for the t distribution
    assert clusters_needed(1.0, 0.5, 0.05, 0.8) == 64


def test_null_control_keeps_the_false_positive_rate_near_alpha() -> None:
    null = replace(SMALL, treatment_policy="median")
    results = [run(replace(null, seed=s)) for s in range(200)]
    hits = np.mean([r["primary"]["p"] < 0.05 for r in results])
    assert 0.01 <= hits <= 0.10  # binomial(200, 0.05): 99.9% range is about 0.01 to 0.105
    covered = np.mean([r["primary"]["low"] <= 0 <= r["primary"]["high"] for r in results])
    assert covered >= 0.90


def test_positive_control_is_detected_with_correct_sign() -> None:
    results = [run(replace(SMALL, seed=s, clusters_per_arm=40)) for s in range(30)]
    assert np.mean([r["primary"]["effect"] for r in results]) < 0
    assert all(r["paired_replay"]["high"] < 0 for r in results)  # pairing removes cluster noise
    assert np.mean([r["decision"] == "RECOMMEND_TREATMENT" for r in results]) > 0.5


def test_broken_assignment_gates_the_recommendation() -> None:
    r = run(replace(SMALL, clusters_per_arm=60, broken_assignment=0.6))
    assert r["validity"]["srm_p"] < 0.001
    assert r["decision"] == "HOLD" and "mismatch" in r["blocked_by"][0]


def test_peeking_is_refused_and_holm_is_monotone() -> None:
    with pytest.raises(ValueError, match="fixed-horizon"):
        run(replace(SMALL, looks=3))
    assert holm({"a": 0.01, "b": 0.04}) == {"a": 0.02, "b": 0.04}
    assert holm({"a": 0.03, "b": 0.031}) == {"a": 0.06, "b": 0.06}
