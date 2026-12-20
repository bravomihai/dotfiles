"""Undo the home changes of one earlier run, using the manifest it left behind."""
import json
import os
from pathlib import Path
import shutil

from apply import digest, guard, link_matches, present, state_dir


def runs(home):
    """Backup directories, oldest first. Names sort by time."""
    base = state_dir(home) / "backups"
    return sorted(p for p in base.glob("install-*") if p.is_dir()) if base.is_dir() else []


def managed_generated(home, rel):
    """Only refresh a generated file whose last installed content is still intact."""
    for run in reversed(runs(home)):
        manifest = run / "manifest.json"
        if not manifest.is_file():
            return False
        data = json.loads(manifest.read_text())
        record = data["created"].get(str(rel))
        if record and not data.get("restored"):
            return "sha256" in record and unchanged(home / rel, record)
    return False


def describe(run):
    manifest = run / "manifest.json"
    if not manifest.is_file():
        return f"{run.name}  (older format, restore by hand)"
    data = json.loads(manifest.read_text())
    done = "  restored" if data.get("restored") else ""
    return f"{run.name}  {len(data['created'])} created, {len(data['replaced'])} replaced{done}"


def pick(home, name=None):
    available = runs(home)
    if not available:
        raise ValueError("No earlier runs to restore.")
    if name in (None, "latest"):
        return available[-1]
    for run in available:
        if run.name == name or run.name.startswith(f"install-{name}"):
            return run
    raise ValueError(f"No run named {name}. See --restore --list.")


def unchanged(dest, record):
    """Is this still exactly what the run put there?"""
    if "link" in record:
        return link_matches(dest, Path(record["link"]))
    return dest.is_file() and not dest.is_symlink() and digest(dest.read_bytes()) == record["sha256"]


def plan(home, run):
    """(remove, put_back, conflicts) without touching anything."""
    manifest = run / "manifest.json"
    if not manifest.is_file():
        raise ValueError(f"{run.name} has no manifest. Copy files back by hand from {run}.")
    data = json.loads(manifest.read_text())
    remove, put_back, conflicts = [], [], []
    if data.get("restored"):
        return remove, put_back, conflicts
    for rel, record in data["created"].items():
        dest = guard(home, Path(rel))
        if unchanged(dest, record):
            remove.append(rel)
        elif present(dest):
            conflicts.append(f"{rel} changed after that run")
    for rel, copy in data["replaced"].items():
        if rel in remove or not present(home / rel):
            put_back.append((rel, run / copy))
    return remove, put_back, conflicts


def apply(home, run, remove, put_back):
    for rel in remove:
        guard(home, Path(rel)).unlink()
    for rel, copy in put_back:
        dest = guard(home, Path(rel))
        dest.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(copy, dest, follow_symlinks=False)
    manifest = run / "manifest.json"
    data = json.loads(manifest.read_text())
    data["restored"] = True
    tmp = manifest.with_suffix(".tmp")
    tmp.write_text(json.dumps(data, indent=2) + "\n")
    os.replace(tmp, manifest)
