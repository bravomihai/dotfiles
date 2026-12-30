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
    r"-----BEGIN [A-Z ]*PRIVATE KEY-----|\bgh[pousr]_[A-Za-z0-9]{20,}|\bgithub_pat_\w{20,}|\bglpat-[\w-]{16,}"
    r"|\bxox[abprs]-[A-Za-z0-9-]{10,}|\bAKIA[0-9A-Z]{16}\b|\bsk-(?!ssh-|ecdsa-)[A-Za-z0-9_-]{20,}")
# name = value, "name": "value", name: value, <name>value</name>. The name may have a prefix (imap_pass,
# DB_PASSWORD) but no suffix: password_command or tokens = 4096 are ordinary settings.
ASSIGNED = re.compile(
    r"(?i)(?<![a-z0-9])(?:[a-z0-9]+[_.-]){0,6}(?P<name>pass(?:word|wd|phrase)?|pwd|psk|secret|token|(?:api|access|secret|private)[_-]?key"
    r"|(?:access|auth|api|refresh|bearer)[_-]?token|client[_-]?secret|authtoken)"
    r"(?:[\"']?\]?\s*(?:=>|:=|[=:])\s*|>)(?P<value>\"[^\"]*\"|'[^']*'|[^\s,;<]+)(?P<rest>.*)")
# msmtp and netrc write "password VALUE" with nothing in between.
SPACED = re.compile(r"(?i)^\s*(?:(?:machine|login|user)\s+\S+\s+)*(?P<name>pass(?:word|wd|phrase)?)\s+(?P<value>\"[^\"]*\"|\S+)(?P<rest>)\s*$")
IN_URL = re.compile(r"(?i)\b[a-z][a-z0-9+.-]{0,20}://[^/\s:@\"']*:(?P<value>[^/\s@\"']+)@")
# Settings and placeholders that stand where a password could.
ORDINARY = frozenset("""true false yes no on off none null nil undefined function required optional prompt ask through
    hover focus active checked disabled enabled default string comment keyword password passwd passphrase pass secret
    token changeme example user username auto never always""".split())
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
        rels += [Path(item[t]) for t in ("values", "layout") if t in item]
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


def ordinary(value, name=""):
    """Whether a value only says where the secret comes from, or is no secret at all."""
    bare = value.strip("\"'")
    if len(bare) < 4 or bare.lower().rstrip(".:!?") in ORDINARY or re.fullmatch(r"[*x.•_-]+", bare, re.I):
        return True
    # $VAR, ${VAR}, %(var)s, {{ var }}, <your password>, `command`, !command, a path, or a list or block.
    if re.match(r"\$|%[({]|[{(\[<`!]|~?/|@", bare):
        return True
    # Code that reads it: getenv("X"), config.password, "Password: " + input
    if value == bare and re.match(r"[A-Za-z_][\w.:]*(\(|\[|\.[A-Za-z_]\w*$)", bare):
        return True
    # "token" also names pieces of syntax, like keyword.operator. A real one is long or has digits in it.
    if name.lower().endswith("token") or name.lower() == "secret":
        return not (len(bare) >= 16 or len(bare) >= 8 and re.search(r"\d", bare)) or " " in bare \
            or re.fullmatch(r"[a-z]+([.-][a-z]+)+", bare) is not None
    return False


def holds_secret(line):
    if SECRET_CONTENT.search(line) or any(not ordinary(found["value"]) for found in IN_URL.finditer(line)):
        return True
    comment = re.match(r"\s*(#|;|//|--|/?\*|\")", line)
    for pattern in (ASSIGNED, SPACED):
        for found in pattern.finditer(line):
            prose = comment and not found["value"].startswith(("'", '"')) and found["rest"].strip()
            # input:hover { is CSS.
            if not prose and not line.rstrip().endswith("{") and not ordinary(found["value"], found["name"]):
                return True
    return False


def pieces(line, size=1000, overlap=200):
    """A minified file can be one huge line. Searching it in overlapping pieces keeps that fast."""
    return [line] if len(line) <= size else [line[i:i + size] for i in range(0, len(line), size - overlap)]


def secret_line(data):
    """The number of the first line that looks like it holds a secret, or None."""
    for number, line in enumerate(data.decode("utf-8", "replace").splitlines(), 1):
        if any(holds_secret(piece) for piece in pieces(line)):
            return number
    return None


def refusals(home, rel, items, root=ROOT):
    """Every reason not to adopt. Any reason is a hard stop."""
    reasons = []
    patterns = ignored(root)
    if linked := [p for p in rel.parents if (home / p).is_symlink()]:
        return [f"{linked[0]} is a symlink"]
    if matches(rel, patterns):
        reasons.append(f"{rel} is in ignore.toml")
    source = home / rel
    paths = [source] if source.is_file() else sorted(p for p in source.rglob("*"))
    regular = [p for p in paths if p.is_file() and not p.is_symlink()]
    if len(regular) > MAX_FILES:
        reasons.append(f"{len(regular)} files: looks like app state, not config")
    for path in paths:
        sub = path.relative_to(home)
        if path != source and matches(sub, patterns):
            # Naming the folder is enough, its files don't need a line each.
            if not matches(sub.parent, patterns):
                reasons.append(f"{sub} is in ignore.toml")
            continue
        if path.is_symlink():
            reasons.append(f"{sub} is a symlink")
            continue
        if not path.is_file():
            continue
        if any(fnmatch.fnmatch(path.name.lower(), p) for p in SECRET_NAMES):
            reasons.append(f"{sub} has a secret-looking name")
        size = path.stat().st_size
        if size > MAX_BYTES:
            reasons.append(f"{sub} is {size} bytes")
        elif number := secret_line(path.read_bytes()):
            reasons.append(f"{sub}:{number} looks like it holds a password or key")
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
