"""License review of the installed runtime dependencies. Copyleft or unknown terms need a decision."""

import json
import re
import sys
import tomllib
from importlib import metadata
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
COPYLEFT = re.compile(r"\b(A?GPL|SSPL|EUPL|OSL)|GNU (Affero )?General Public", re.I)
# Packages whose metadata names no licence, with what their bundled licence file says.
REVIEWED = {"huey": "MIT text in huey-3.5.5.dist-info/licenses/LICENSE"}


def norm(name: str) -> str:
    return re.sub(r"[-_.]+", "-", name).lower()


def runtime() -> set[str]:
    lock = {
        norm(p["name"]): p for p in tomllib.loads((ROOT / "uv.lock").read_text("utf-8"))["package"]
    }
    todo, seen = [norm(d["name"]) for d in lock["chronos-x"]["dependencies"]], set()
    while todo:
        if (name := todo.pop()) not in seen:
            seen.add(name)
            todo += [norm(d["name"]) for d in lock[name].get("dependencies", [])]
    return seen


def license_of(dist: metadata.Distribution) -> str:
    m = dist.metadata
    if m.get("License-Expression"):
        return m["License-Expression"]
    classes = [
        c.split(" :: ")[-1] for c in m.get_all("Classifier", []) if c.startswith("License ::")
    ]
    return "; ".join(classes) or (m.get("License") or "unknown").strip().splitlines()[0][:80]


found, flagged = {}, []
for name in sorted(runtime()):
    try:
        dist = metadata.distribution(name)
    except metadata.PackageNotFoundError:
        continue  # another platform's dependency
    text = license_of(dist)
    found[name] = {"version": dist.version, "license": REVIEWED.get(name, text)}
    if (text == "unknown" or COPYLEFT.search(text.replace("LGPL", ""))) and name not in REVIEWED:
        flagged.append(f"{name}: {text}")
web = json.loads((ROOT / "apps/web/package-lock.json").read_text("utf-8"))["packages"]
for path, p in web.items():
    if path and not p.get("dev"):
        text = str(p.get("license", "unknown"))
        found[path.removeprefix("node_modules/")] = {"version": p.get("version"), "license": text}
        if text == "unknown" or COPYLEFT.search(text.replace("LGPL", "")):
            flagged.append(f"{path}: {text}")
Path(sys.argv[1]).write_text(json.dumps(found, indent=1))
print(f"{len(found)} runtime packages; needs review: {flagged or 'none'}")
sys.exit(bool(flagged))
