# ADR 4: model bundles are signed safetensors, never pickles

**Status:** accepted, 2026-12-26

**Context.** Pickle and joblib run code when loaded. Native tree parsers have had memory-safety bugs.

**Decision.** A bundle is a `tensors.safetensors` file, a canonical JSON manifest and an Ed25519 signature. The
loader checks the signature, the registered digest, file digests, the feature version and a class allowlist
before any model code sees a byte. Deterministic cheap models store their history and refit on load.

**Consequences.** Changed or foreign files are refused, including after a restore. The signing key is a local
file kept out of backups; losing it means retraining and re-approving. LightGBM's CVE-2026-92786 needs a crafted
file, which would have to be signed first.
