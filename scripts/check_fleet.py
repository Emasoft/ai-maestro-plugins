#!/usr/bin/env python3
"""Compare every marketplace entry with its plugin repository (read-only).

Checks, per plugin: manifest version against upstream plugin.json, the
`{name}--v{version}` tag that dependency ranges resolve against, and the last
notify-marketplace run. Also lists the ai-maestro-plugin range each one needs,
because mixed major versions cannot be installed at one scope.

Needs an authenticated `gh`. Exit 0: no problem found. Exit 1: problems listed.
Usage: python3 scripts/check_fleet.py
"""
import base64
import json
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

MANIFEST = Path(__file__).resolve().parent.parent / ".claude-plugin" / "marketplace.json"
CORE = "ai-maestro-plugin"


def gh(path, query):
    """Return the gh api result, None when the resource does not exist."""
    done = subprocess.run(["gh", "api", path, "--jq", query], capture_output=True, text=True, timeout=60)
    if done.returncode == 0:
        return done.stdout.strip()
    if "HTTP 404" in done.stderr:
        return None
    # Any other failure must not read as "missing": that would report false drift.
    raise SystemExit(f"gh api {path} failed: {done.stderr.strip()}")


def inspect(entry):
    name, version = entry["name"], entry["version"]
    repo = entry["repository"].rstrip("/").removesuffix(".git").split("github.com/")[1]
    content = gh(f"repos/{repo}/contents/.claude-plugin/plugin.json", ".content")
    upstream = json.loads(base64.b64decode(content)) if content else None
    wanted = f"refs/tags/{name}--v{version}"
    refs = (gh(f"repos/{repo}/git/matching-refs/tags/{name}--v{version}", ".[].ref") or "").split()
    # Completed runs only: a run in progress has no conclusion yet and is no failure.
    run = gh(f"repos/{repo}/actions/workflows/notify-marketplace.yml/runs?status=completed&per_page=1", ".workflow_runs[0].conclusion")
    problems, notes = [], []
    if upstream is None:
        # Only a `strict: false` entry may live without an upstream plugin.json.
        target = notes if entry.get("strict") is False else problems
        target.append("no upstream plugin.json, version not comparable")
    elif upstream.get("version") != version:
        problems.append(f"version drift, upstream has {upstream.get('version')}")
    if wanted not in refs:
        problems.append(f"missing tag {name}--v{version}")
    if run is None:
        notes.append("no notify-marketplace workflow")
    elif not run:
        notes.append("notify-marketplace never completed a run")
    elif run != "success":
        problems.append(f"last notify-marketplace run: {run}")
    for dep in (upstream or {}).get("dependencies") or []:
        dep = {"name": dep} if isinstance(dep, str) else dep
        if dep.get("name") == CORE:
            notes.append(f"needs {CORE} {dep.get('version', '(any)')}")
    return name, version, problems, notes


def main():
    plugins = json.loads(MANIFEST.read_text(encoding="utf-8"))["plugins"]
    with ThreadPoolExecutor(4) as pool:
        rows = list(pool.map(inspect, plugins))
    for name, version, problems, notes in rows:
        print("FAIL" if problems else "ok  ", name, version, "|", "; ".join(problems + notes))
    return 1 if any(row[2] for row in rows) else 0


if __name__ == "__main__":
    sys.exit(main())
