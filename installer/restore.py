"""Undo the home changes of one earlier run, using the manifest it left behind."""
import json
from pathlib import Path
import shutil

from apply import digest, guard, link_matches, present, save_manifest, state_dir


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
        if record and not data.get("restored") and str(rel) not in data.get("undone", ()):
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
    undone = set(data.get("undone", ()))
    for rel, record in data["created"].items():
        if rel in undone:
            continue
        if rel in data["replaced"] and not present(run / data["replaced"][rel]):
            conflicts.append(f"{rel} has no backup copy any more")
            continue
        dest = guard(home, Path(rel))
        if unchanged(dest, record):
            remove.append(rel)
        elif present(dest):
            conflicts.append(f"{rel} changed after that run")
    for rel, copy in data["replaced"].items():
        if rel not in undone and present(run / copy) and (rel in remove or not present(home / rel)):
            put_back.append((rel, run / copy))
    return remove, put_back, conflicts


def apply(home, run, remove, put_back):
    """Undo what plan() listed. Returns the paths that changed since then and were kept."""
    data = json.loads((run / "manifest.json").read_text())
    copies = dict(put_back)
    undone, kept = set(data.get("undone", ())), []
    for rel in dict.fromkeys([*remove, *copies]):
        dest = guard(home, Path(rel))
        # The question may have been open for a while.
        if present(dest):
            if rel not in remove or not unchanged(dest, data["created"][rel]):
                kept.append(rel)
                continue
            dest.unlink()
        if rel in copies:
            dest.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(copies[rel], dest, follow_symlinks=False)
        undone.add(rel)
    # What was kept can still be restored later.
    data["undone"] = sorted(undone)
    data["restored"] = all(rel in undone or not present(home / rel) for rel in data["created"])
    save_manifest(run, data)
    return kept
