#!/usr/bin/env bash
# Secret, dependency, licence, image-definition and workflow checks. Needs Docker and network access
# for the vulnerability database. Writes data/security/{sbom.cdx.json,*.json}; exits non-zero on findings.
set -uo pipefail
cd "$(dirname "$0")/.."
export MSYS_NO_PATHCONV=1
BIN=.venv/bin; [ -x "$BIN/ruff" ] || BIN=.venv/Scripts
TRIVY=aquasec/trivy:0.77.0 GITLEAKS=ghcr.io/gitleaks/gitleaks:v8.30.1 ACTIONLINT=rhysd/actionlint:1.7.7
OUT=data/security; mkdir -p "$OUT/cache"; rm -rf "$OUT/tree"; mkdir "$OUT/tree"
# Only files that would be committed: the ignored .env and data/ hold local secrets by design.
git ls-files -co --exclude-standard -z | tar --null -T - -cf - | tar -xf - -C "$OUT/tree"
ROOT="$(pwd -W 2>/dev/null || pwd)"; fail=0
check() { local name=$1; shift; if "$@"; then echo "PASS  $name"; else echo "FAIL  $name"; fail=1; fi; }
trivy() { docker run --rm -v "$ROOT/$OUT:/out" -v "$ROOT/$OUT/tree:/src:ro" $TRIVY --cache-dir /out/cache --quiet "$@"; }
secrets() { docker run --rm -v "$ROOT/$OUT/tree:/src:ro" $GITLEAKS dir /src --redact --no-banner --log-level warn --config /src/infra/gitleaks.toml; }
workflows() { docker run --rm -v "$ROOT/$OUT/tree:/repo:ro" -w /repo $ACTIONLINT .github/workflows/ci.yml .github/workflows/security.yml .github/workflows/research.yml; }
npm_audit() { (cd apps/web && npm audit --audit-level=high); }
check "secret detection" secrets
check "static security rules" "$BIN/ruff" check --quiet --select S --ignore S101,S311 src
check "python and npm vulnerabilities (high, critical)" trivy fs /src --scanners vuln --severity HIGH,CRITICAL --exit-code 1 --ignorefile /src/infra/trivyignore
check "image definition" trivy config /src --severity HIGH,CRITICAL --exit-code 1
check "npm audit" npm_audit
check "software bill of materials" trivy fs /src --format cyclonedx --output /out/sbom.cdx.json
check "workflow lint" workflows
check "licences" "$BIN/python" scripts/licenses.py "$OUT/licenses.json"
rm -rf "$OUT/tree"
exit $fail
