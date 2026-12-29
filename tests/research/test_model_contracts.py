"""T06 and the covariate half of T02: every named model, on small CPU fixtures."""

from datetime import date, timedelta
from pathlib import Path

import numpy as np
import pytest

from chronos_x.chronos.interfaces import QUANTILES, CovariateBook, History
from chronos_x.chronos.registry import MODEL_NAMES, models
from chronos_x.core.clock import origin_instant
from chronos_x.mlops.artifacts import ArtifactRejected, load_bundle, save_bundle

START = date(2025, 1, 6)
COVARIATE_MODELS = (
    "sarimax",
    "gbt_quantile",
    "random_forest",
    "xgboost",
    "lightgbm",
    "lstm",
    "tft",
)


def fixture(n: int = 200, realized_shift: float = 0.0) -> History:
    """Weekly pattern with noise, gaps, censoring and two covariates. `realized_shift` perturbs only
    covariate values published on or after their own target day."""
    rng = np.random.default_rng(5)
    t = np.arange(n)
    event = rng.random(n + 30) < 0.08
    v = 100 + 20 * np.sin(2 * np.pi * t / 7) + 30 * event[:n] + rng.normal(0, 4, n)
    v[[40, 41, 90]] = np.nan
    v[rng.choice(n - 7, n // 10, replace=False)] = np.nan  # gaps as dense as in the demo data
    censored = np.zeros(n, bool)
    censored[[60, 120]] = True
    rows = []
    for i in range(n + 30):
        d = START + timedelta(i)
        rows.append(("planned_event", d, float(event[i]), origin_instant(d - timedelta(35))))
        rows.append(("temperature", d, 15.0 + rng.normal(), origin_instant(d - timedelta(35))))
        rows.append(("temperature", d, 15.0 + realized_shift, origin_instant(d)))
    return History(START, v.round(), censored, CovariateBook.from_rows(rows))


@pytest.fixture(autouse=True)
def _data_dir(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from chronos_x.core.settings import get_settings

    monkeypatch.setattr(get_settings(), "data_dir", tmp_path)


@pytest.mark.parametrize("name", MODEL_NAMES)
def test_t06_fit_emit_all_leads_save_and_reload(name: str, tmp_path: Path) -> None:
    h = fixture()
    m = models("smoke")[name](42)
    m.fit(h, 8)
    targets = [h.last + timedelta(i) for i in range(1, 9)]
    q = m.predict(targets, QUANTILES)
    assert q.shape == (8, len(QUANTILES)) and np.isfinite(q).all()
    assert (np.diff(q, axis=1) >= 0).all() and (q >= 0).all()

    digest = save_bundle(tmp_path / "bundle", {"s": m}, {"test": True})
    again = load_bundle(tmp_path / "bundle", digest)["s"]
    np.testing.assert_allclose(again.predict(targets, QUANTILES), q, rtol=1e-5, atol=1e-4)

    # Fixed parameters, newer history: the forecast origin moves without a refit.
    longer = fixture(203)
    again.rebase(longer)
    moved = again.predict([longer.last + timedelta(1)], QUANTILES)
    assert np.isfinite(moved).all()


def test_t06_corrupted_or_resigned_artifacts_never_load(tmp_path: Path) -> None:
    m = models()["seasonal_naive"](42)
    m.fit(fixture(), 8)
    path = tmp_path / "bundle"
    digest = save_bundle(path, {"s": m}, {})
    good_tensors, good_manifest = (path / "tensors.safetensors").read_bytes(), (path / "manifest.json").read_bytes()  # fmt: skip

    flipped = bytearray(good_tensors)
    flipped[-1] ^= 1
    (path / "tensors.safetensors").write_bytes(flipped)
    with pytest.raises(ArtifactRejected, match="recorded digest"):
        load_bundle(path, digest)

    (path / "tensors.safetensors").write_bytes(good_tensors)
    (path / "manifest.json").write_bytes(
        good_manifest.replace(b"seasonal_naive", b"seasonal_naivf")
    )
    with pytest.raises(ArtifactRejected, match="signature"):
        load_bundle(path, digest)

    (path / "manifest.json").write_bytes(good_manifest)
    with pytest.raises(ArtifactRejected, match="registered version"):
        load_bundle(path, "0" * 64)
    assert load_bundle(path, digest)


def test_t15_changed_feature_version_is_detected(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:  # fmt: skip
    m = models()["seasonal_naive"](42)
    m.fit(fixture(), 8)
    save_bundle(tmp_path / "bundle", {"s": m}, {})
    monkeypatch.setattr("chronos_x.mlops.artifacts.FEATURE_VERSION", "999")
    with pytest.raises(ArtifactRejected, match="feature version"):
        load_bundle(tmp_path / "bundle")


@pytest.mark.parametrize("name", COVARIATE_MODELS)
def test_t02_realized_covariates_after_the_origin_are_never_read(name: str) -> None:
    """Realized weather is published on the target day, i.e. after every anchor that forecasts it."""
    out = []
    for shift in (0.0, 500.0):
        h = fixture(realized_shift=shift)
        m = models("smoke")[name](42)
        m.fit(h, 7)
        out.append(m.predict([h.last + timedelta(i) for i in range(1, 8)], QUANTILES))
    np.testing.assert_array_equal(out[0], out[1])


def test_covariate_lookup_uses_the_vintage_published_by_the_as_of_instant() -> None:
    d = START + timedelta(10)
    first, second = origin_instant(d - timedelta(5)), origin_instant(d - timedelta(1))
    book = CovariateBook.from_rows([("w", d, 2.0, second), ("w", d, 1.0, first)])
    assert np.isnan(book.value("w", d, first - timedelta(seconds=1)))
    assert book.value("w", d, first) == 1.0  # inclusive boundary
    assert book.value("w", d, second - timedelta(seconds=1)) == 1.0
    assert book.value("w", d, second) == 2.0


def test_neural_scaling_uses_the_training_block_only() -> None:
    from chronos_x.chronos.neural.trainer import NeuralForecaster

    h = fixture()
    a = NeuralForecaster("nbeats", epochs=1)
    a.fit(h, 7)
    v = h.values.copy()
    v[-15:] *= 10  # validation block only
    b = NeuralForecaster("nbeats", epochs=1)
    b.fit(History(h.start, v, h.censored, h.exog), 7)
    assert (a.mean, a.scale) == (b.mean, b.scale)
