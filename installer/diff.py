"""--diff: show what drifted and, in a terminal, pick a side per item.

Detection is changes() and system_changes(); this only reports and resolves.
"""
from copy import copy
from dataclasses import dataclass
import difflib
from pathlib import Path
import shutil
import subprocess

from apply import changes, deploy_home, deploy_system, reload_running, run as command, state_dir
from catalog import ROOT
import initramfs
import openrgb


@dataclass
class Drift:
    label: str          # what the user sees, e.g. ".bashrc" or "/etc/foo"
    kind: str           # replaced, missing, other-link, generated, system, system-missing
    text: str           # diff or explanation
    rel: object = None  # home-relative path or /etc path
    src: Path = None    # repo file, when there is one

    @property
    def choices(self):
        """Which sides can win. Generated files have no source to copy back into."""
        if self.kind in ("replaced", "system"):
            return "rls"
        return "rs"


def unified(expected, actual, a, b):
    try:
        old, new = expected.decode().splitlines(True), actual.decode().splitlines(True)
    except UnicodeDecodeError:
        return "binary files differ\n"
    return "".join(difflib.unified_diff(old, new, a, b)) or "only metadata differs\n"


def read_system(path):
    try:
        return path.read_bytes()
    except PermissionError:
        return subprocess.check_output(["sudo", "cat", str(path)])


def collect(plan, home, system):
    drift = []
    for rel in changes(plan, home):
        dest = home / rel
        if rel in plan.generated:
            if dest.is_file() and not dest.is_symlink():
                text = unified(plan.generated[rel].encode(), dest.read_bytes(), f"generated/{rel}", f"~/{rel}")
                drift.append(Drift(str(rel), "generated", text, rel))
            else:
                drift.append(Drift(str(rel), "missing", "missing\n", rel))
            continue
        src = plan.links[rel][0]
        if dest.is_symlink():
            drift.append(Drift(str(rel), "other-link", f"links to {dest.readlink()} instead of the repo\n", rel, src))
        elif dest.is_file():
            text = unified(src.read_bytes(), dest.read_bytes(), f"repo/{src.relative_to(ROOT)}" if src.is_relative_to(ROOT) else str(src), f"~/{rel}")
            drift.append(Drift(str(rel), "replaced", text, rel, src))
        else:
            drift.append(Drift(str(rel), "missing", "missing\n", rel, src))
    for dest, src in system.items():
        # Seed files reach the plan only when missing. Never inspect private seed contents.
        if dest.relative_to("/") not in plan.seed and dest.exists():
            drift.append(Drift(str(dest), "system", unified(src.read_bytes(), read_system(dest), "repo", str(dest)),
                               dest, src))
        else:
            drift.append(Drift(str(dest), "system-missing", "missing\n", dest, src))
    return drift


def keep_repo(item, plan, home):
    sub = copy(plan)
    sub.links = {item.rel: plan.links[item.rel]} if item.rel in plan.links else {}
    sub.generated = {item.rel: plan.generated[item.rel]} if item.rel in plan.generated else {}
    deploy_home(sub, home)


def keep_local(item, plan, home):
    if item.kind == "system":
        item.src.write_bytes(read_system(item.rel))
        return
    # Copy the edited file into the module, then relink; deploy_home backs up the local copy.
    shutil.copy2(home / item.rel, item.src)
    keep_repo(item, plan, home)


def run(plan, home, system, ask=None, out=print, *, image_tool=None, feeds_image=(), reloads=None):
    """Print every drift; with ask, resolve each one. Returns the exit status."""
    drift = collect(plan, home, system)
    migrating = openrgb.UNIT in system and openrgb.legacy_profile()
    linked = {dest for dest in system if dest.relative_to("/") in feeds_image} if migrating else set()
    selected = {}
    left = 0
    for item in drift:
        out(f"── {item.label} ({item.kind})")
        out(item.text.rstrip("\n"))
        if ask is None:
            left += 1
            continue
        names = {"r": "keep repo", "l": "keep local", "s": "skip"}
        # Do not import machine-specific profile names into shared hooks during migration.
        choices = "rs" if item.rel in linked else item.choices
        answer = ask(item, " / ".join(f"[{c}] {names[c]}" for c in choices))
        if answer == "r" and item.kind.startswith("system"):
            selected[item.rel] = item.src
        elif answer == "r":
            keep_repo(item, plan, home)
        elif answer == "l" and "l" in choices:
            keep_local(item, plan, home)
        else:
            left += 1
    if linked.intersection(selected) and not linked.issubset(selected):
        raise ValueError("Select all changed OpenRGB boot files together or skip them all.")
    if selected:
        # Apply the approved subset once, after all prompts. Skipped files have no side effects.
        rebuild = image_tool and any(dest.relative_to("/") in feeds_image for dest in selected)
        owed = initramfs.owed(state_dir(home))
        if rebuild:
            owed.parent.mkdir(parents=True, exist_ok=True)
            owed.touch()
        deploy_system(selected)
        units = {unit for dest in selected for unit in (reloads or {}).get(dest, ())}
        if units:
            reload_running(units)
        if rebuild:
            command(*image_tool.rebuild)
            owed.unlink()
    if ask is not None and left:
        out(f"{left} item(s) left as they are.")
    return 1 if left else 0


def prompt(item, choices):
    return input(f"{item.label}: {choices} > ").strip().lower()[:1]
