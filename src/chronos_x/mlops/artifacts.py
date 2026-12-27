"""Signed, pickle-free model artifacts.

An artifact is a directory with `tensors.safetensors` (fitted state and the training history) and
`manifest.json` (class name, versions, per-file SHA-256). The manifest is signed with an Ed25519
release key. Loading verifies signature, digests, feature version and the model allowlist before any
array is read; anything else raises ArtifactRejected.
"""

import hashlib
import json
from datetime import UTC, date, datetime
from pathlib import Path
from typing import Any

import numpy as np
from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

from chronos_x.chronos.interfaces import CovariateBook, Forecaster, History
from chronos_x.chronos.registry import models
from chronos_x.core.settings import get_settings
from chronos_x.features.lags import FEATURE_VERSION

FORMAT = 1


class ArtifactRejected(Exception):
    pass


def release_key() -> Ed25519PrivateKey:
    """Local release key, generated once outside Git. Deployments should inject a managed key."""
    path = get_settings().data_dir / "keys" / "release_ed25519.pem"
    if not path.is_file():
        path.parent.mkdir(parents=True, exist_ok=True)
        pem = Ed25519PrivateKey.generate().private_bytes(
            serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
            serialization.NoEncryption())  # fmt: skip
        path.write_bytes(pem)
        path.chmod(0o600)
    key = serialization.load_pem_private_key(path.read_bytes(), None)
    assert isinstance(key, Ed25519PrivateKey)
    return key


def canonical(obj: Any) -> bytes:
    return json.dumps(obj, sort_keys=True, separators=(",", ":"), default=str).encode()


def digest(obj: Any) -> str:
    return hashlib.sha256(canonical(obj)).hexdigest()


def as_stored(obj: Any) -> Any:
    """The value JSONB gives back: it drops the sign of -0.0, which would change the digest."""
    return json.loads(json.dumps(obj), parse_float=lambda x: float(x) + 0.0)


def _history_arrays(h: History) -> dict[str, np.ndarray]:
    out = {"h.values": h.values.astype(float), "h.censored": h.censored.astype(np.uint8)}
    if h.exog:
        rows = h.exog.rows()
        out |= {
            "x.name": np.array([h.exog.names.index(r[0]) for r in rows], np.int64),
            "x.target": np.array([r[1].toordinal() for r in rows], np.int64),
            "x.value": np.array([r[2] for r in rows], float),
            "x.at": np.array([r[3].timestamp() for r in rows], float),
        }
    return out


def _history(meta: dict[str, Any], a: dict[str, np.ndarray]) -> History:
    exog = None
    if meta["exog"] is not None:
        names = meta["exog"]
        exog = CovariateBook.from_rows(
            (names[int(n)], date.fromordinal(int(t)), float(v), datetime.fromtimestamp(float(at), UTC))
            for n, t, v, at in zip(a["x.name"], a["x.target"], a["x.value"], a["x.at"], strict=True)
        )  # fmt: skip
    return History(
        date.fromisoformat(meta["start"]), a["h.values"], a["h.censored"].astype(bool), exog
    )


def save_bundle(path: Path, fitted: dict[str, Forecaster], provenance: dict[str, Any]) -> str:
    """Write one model per series into a signed bundle. Returns the manifest digest."""
    from safetensors.numpy import save_file

    path.mkdir(parents=True, exist_ok=False)
    tensors: dict[str, np.ndarray] = {}
    members = {}
    for i, (series, m) in enumerate(sorted(fitted.items())):
        meta, arrays = m.state()
        h: History = m.h  # type: ignore[attr-defined]
        arrays = arrays | _history_arrays(h)
        tensors |= {f"{i}/{k}": np.ascontiguousarray(v) for k, v in arrays.items()}
        members[series] = {"slot": i, "model": m.info.name, "state": meta,
                           "seed": getattr(m, "seed", 0), "max_lead": getattr(m, "max_lead", None),
                           "start": h.start.isoformat(), "last": h.last.isoformat(),
                           "exog": list(h.exog.names) if h.exog else None}  # fmt: skip
    save_file(tensors, path / "tensors.safetensors")
    manifest = {
        "format": FORMAT, "feature_version": FEATURE_VERSION, "members": members,
        "provenance": provenance,
        "files": {"tensors.safetensors": hashlib.sha256((path / "tensors.safetensors").read_bytes()).hexdigest()},
    }  # fmt: skip
    body = canonical(manifest)
    (path / "manifest.json").write_bytes(body)
    (path / "manifest.sig").write_bytes(release_key().sign(body))
    return hashlib.sha256(body).hexdigest()


def read_manifest(path: Path, expected_digest: str | None = None) -> dict[str, Any]:
    try:
        body = (path / "manifest.json").read_bytes()
        sig = (path / "manifest.sig").read_bytes()
    except OSError as e:
        raise ArtifactRejected("artifact files are missing") from e
    try:
        release_key().public_key().verify(sig, body)
    except InvalidSignature:
        raise ArtifactRejected("manifest signature is invalid") from None
    if expected_digest and hashlib.sha256(body).hexdigest() != expected_digest:
        raise ArtifactRejected("manifest digest differs from the registered version")
    manifest = json.loads(body)
    if manifest["format"] != FORMAT:
        raise ArtifactRejected("unsupported artifact format")
    for name, want in manifest["files"].items():
        if hashlib.sha256((path / name).read_bytes()).hexdigest() != want:
            raise ArtifactRejected(f"{name} does not match its recorded digest")
    if manifest["feature_version"] != FEATURE_VERSION:
        raise ArtifactRejected(
            f"built with feature version {manifest['feature_version']}, runtime has {FEATURE_VERSION}"
        )
    return manifest


def load_bundle(path: Path, expected_digest: str | None = None) -> dict[str, Forecaster]:
    from safetensors.numpy import load_file

    manifest = read_manifest(path, expected_digest)
    registry, tensors = models(), load_file(path / "tensors.safetensors")
    out: dict[str, Forecaster] = {}
    for series, m in manifest["members"].items():
        if m["model"] not in registry:
            raise ArtifactRejected(f"model class {m['model']!r} is not on the allowlist")
        prefix = f"{m['slot']}/"
        arrays = {k[len(prefix):]: v for k, v in tensors.items() if k.startswith(prefix)}  # fmt: skip
        model = registry[m["model"]](int(m["seed"]))
        model.restore(_history(m, arrays), int(m["max_lead"]), m["state"], arrays)
        out[series] = model
    return out
