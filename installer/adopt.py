"""--unmanaged lists config this repo doesn't know about; --adopt pulls one in.

Adopt copies into a new module and relinks through deploy_home (which backs the
originals up). It never commits, and it refuses anything that looks secret.
"""
import fnmatch
from pathlib import Path
import re
import shutil
import tomllib

from catalog import NAME, ROOT, catalog, files

SECRET_NAMES = ("*token*", "*credential*", "*secret*", "*password*", "*.key", "*.pem", "*.p12",
                "auth*.json", "id_rsa*", "id_ed25519*", "id_ecdsa*", ".netrc", "*.kdbx")
SECRET_CONTENT = re.compile(
    rb"-----BEGIN [A-Z ]*PRIVATE KEY-----|\bgh[pousr]_[A-Za-z0-9]{20,}|\bxox[abprs]-[A-Za-z0-9-]{10,}"
    rb"|\bAKIA[0-9A-Z]{16}\b|\bsk-[A-Za-z0-9_-]{20,}|(?i:(api[_-]?key|access[_-]?token|client[_-]?secret)\s*[=:]\s*\S{8,})")
MAX_FILES, MAX_BYTES = 200, 1 << 20


def ignored(root=ROOT):
    with (root / "ignore.toml").open("rb") as stream:
        return tomllib.load(stream)["patterns"]


def matches(rel, patterns):
    rel = str(rel)
    return any(fnmatch.fnmatch(rel, p) or fnmatch.fnmatch(rel, p.rstrip("/") + "/*") for p in patterns)


def known(items, root=ROOT):
    """Top-level home entries (".bashrc", ".config/nvim") any module ships or names."""
    result = set()
    for key, item in items.items():
        base = root / "modules" / key
        folders = [base, *(base / "variants").glob("*")]
        rels = [rel for folder in folders for rel, _ in files(folder / "home")]
        rels += [Path(item[t]) for t in ("settings", "layout") if t in item]
        rels += [Path(r) for r in item.get("local_files", [])]
        for rel in rels:
            result.add(entry(rel))
    return result


def entry(rel):
    parts = Path(rel).parts
    return str(Path(*parts[:2])) if parts[0] == ".config" and len(parts) > 1 else parts[0]


def unmanaged(home, items, root=ROOT):
    patterns = ignored(root)
    seen = known(items, root)
    found = []
    candidates = [p for p in home.iterdir() if p.name.startswith(".") and p.name != ".config"]
    if (home / ".config").is_dir() and not (home / ".config").is_symlink():
        candidates += list((home / ".config").iterdir())
    for path in sorted(candidates):
        rel = str(path.relative_to(home))
        if rel in seen or matches(rel, patterns):
            continue
        if path.is_symlink() and path.resolve().is_relative_to(root):
            continue
        found.append(rel)
    return found


def module_name(rel):
    name = re.sub(r"\.(conf|toml|ini|json|ya?ml)$", "", Path(rel).name.lstrip(".").lower())
    name = re.sub(r"[^a-z0-9_-]+", "-", name).strip("-")
    if not re.fullmatch(NAME, name or ""):
        raise ValueError(f"Can't derive a module name from {rel}")
    return name


def refusals(home, rel, items, root=ROOT):
    """Every reason not to adopt. Any reason is a hard stop."""
    reasons = []
    if matches(rel, ignored(root)):
        reasons.append(f"{rel} is in ignore.toml")
    local = {r for item in items.values() for r in item.get("local_files", [])}
    source = home / rel
    paths = [source] if source.is_file() else sorted(p for p in source.rglob("*"))
    regular = [p for p in paths if p.is_file() and not p.is_symlink()]
    if len(regular) > MAX_FILES:
        reasons.append(f"{len(regular)} files: looks like app state, not config")
    for path in paths:
        sub = path.relative_to(home)
        if path.is_symlink():
            reasons.append(f"{sub} is a symlink")
            continue
        if not path.is_file():
            continue
        if str(sub) in local:
            reasons.append(f"{sub} is a local-only file")
        if any(fnmatch.fnmatch(path.name.lower(), p) for p in SECRET_NAMES):
            reasons.append(f"{sub} has a secret-looking name")
        size = path.stat().st_size
        if size > MAX_BYTES:
            reasons.append(f"{sub} is {size} bytes")
        elif SECRET_CONTENT.search(path.read_bytes()):
            reasons.append(f"{sub} contains what looks like key material")
    return reasons


def adopt(home, rel, root=ROOT):
    """Copy home/rel into modules/<name>/home/rel and write a minimal manifest. Returns the module name."""
    items = catalog(root)
    source = home / rel
    if not (source.is_file() or source.is_dir()) or source.is_symlink():
        raise ValueError(f"~/{rel} is not a regular file or directory")
    reasons = refusals(home, rel, items, root)
    if reasons:
        raise ValueError("Refusing to adopt:\n  " + "\n  ".join(reasons))
    name = module_name(rel)
    module = root / "modules" / name
    if module.exists():
        raise ValueError(f"modules/{name} already exists")
    target = module / "home" / rel
    target.parent.mkdir(parents=True)
    if source.is_dir():
        shutil.copytree(source, target, symlinks=True)
    else:
        shutil.copy2(source, target)
    (module / "module.toml").write_text(f'name = "{name}"\ncategory = "Other"\npackages = []\n')
    return name
