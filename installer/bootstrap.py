"""Package backends. The only installer module that knows package managers.

Each backend is a peer: detect it from /etc/os-release, ask it what is
installed and installable, translate common package names, install.
"""
from dataclasses import dataclass, field
from pathlib import Path
import os
import platform
import re
import shutil
import subprocess
import tempfile

from apply import run
from catalog import PACKAGE

YAY = "https://aur.archlinux.org/yay-bin.git"


@dataclass(frozen=True)
class Backend:
    name: str
    ids: tuple
    installed_cmd: tuple
    index_cmd: tuple
    install_cmd: tuple
    # Answer the package manager's own prompt; only for unattended test VMs (DOTFILES_ASSUME_YES=1).
    yes_flag: str = ""
    # os-release ID, then ID_LIKE entries, then the backend name: lookup order for name maps.
    keys: tuple = ()

    def installed(self):
        lines = subprocess.check_output(self.installed_cmd, text=True).splitlines()
        if self.name == "apt":
            # dpkg keeps removed-but-configured packages; only "ii" means installed.
            return {line.split()[1] for line in lines if line.startswith("ii ")}
        return set(lines)

    def index(self):
        """Installable names, or None when the index can't be read (then nothing is skipped)."""
        try:
            proc = subprocess.run(self.index_cmd, capture_output=True, text=True, timeout=300)
        except (OSError, subprocess.TimeoutExpired):
            return None
        if proc.returncode:
            return None
        names = set(proc.stdout.split())
        if self.name == "apt":
            names -= _apt_backports_only()
        return names or None

    def name_for(self, package, names):
        """names: {key: {package: name or False}} merged from manifests."""
        for key in self.keys:
            mapped = names.get(key, {}).get(package)
            if mapped is not None:
                return mapped or None
        return package

    def install(self, packages):
        if packages:
            flags = [self.yes_flag] if os.environ.get("DOTFILES_ASSUME_YES") == "1" else []
            run(*self.install_cmd, *flags, *sorted(packages))


def _apt_backports_only():
    """Names only a *-backports suite has (e.g. Hyprland on Debian 13).

    apt-cache lists them, but installing one pulls backports dependencies
    that apt-get won't select by itself, so the whole transaction fails.
    They are skipped and reported like any other missing package.
    """
    try:
        targets = subprocess.run(
            ("apt-get", "indextargets", "--format", "$(SUITE)\t$(FILENAME)", "Created-By: Packages"),
            capture_output=True, text=True, timeout=60, check=True).stdout
    except (OSError, subprocess.SubprocessError):
        return set()
    stable, backports = set(), set()
    for line in targets.splitlines():
        suite, _, filename = line.partition("\t")
        try:
            text = subprocess.run(("/usr/lib/apt/apt-helper", "cat-file", filename),
                                  capture_output=True, text=True, timeout=60, check=True).stdout
        except (OSError, subprocess.SubprocessError):
            return set()
        names = {l[9:].strip() for l in text.splitlines() if l.startswith("Package: ")}
        (backports if suite.endswith("-backports") else stable).update(names)
    return backports - stable


BACKENDS = (
    Backend("pacman", ("arch",), ("pacman", "-Qq"), ("pacman", "-Slq"),
            ("sudo", "pacman", "-Syu", "--needed"), "--noconfirm"),
    Backend("apt", ("debian", "ubuntu", "raspbian"),
            ("dpkg-query", "-W", "-f", "${db:Status-Abbrev} ${Package}\n"),
            ("apt-cache", "pkgnames"), ("sudo", "apt-get", "install"), "-y"),
    Backend("dnf", ("fedora", "rhel"), ("rpm", "-qa", "--qf", "%{NAME}\n"),
            ("dnf", "repoquery", "-q", "--qf", "%{name}\n"), ("sudo", "dnf", "install"), "-y"),
)
NAMES = tuple(b.name for b in BACKENDS)


def detect(release=None):
    """Match os-release ID first, then each ID_LIKE entry. None means configs-only."""
    if release is None:
        try:
            release = platform.freedesktop_os_release()
        except OSError:
            return None
    ids = [release.get("ID", "")] + release.get("ID_LIKE", "").split()
    for candidate in ids:
        for backend in BACKENDS:
            if candidate in backend.ids:
                keys = tuple(dict.fromkeys(i for i in ids if i)) + (backend.name,)
                return Backend(backend.name, backend.ids, backend.installed_cmd,
                               backend.index_cmd, backend.install_cmd, backend.yes_flag, keys)
    return None


@dataclass
class Packages:
    official: set
    aur: set
    build_yay: bool
    skipped: set = field(default_factory=set)

    @property
    def pending(self):
        return bool(self.official or self.aur)


def describe(request, backend):
    """Plan summary lines for the package part of a run."""
    lines = []
    if request.official:
        lines.append((f"Missing packages ({' '.join(backend.install_cmd[1:])}):", *sorted(request.official)))
    if request.skipped:
        lines.append(("Skipped packages:", *sorted(request.skipped)))
    if request.build_yay:
        lines.append(("Build yay-bin as regular user from", YAY))
    if request.aur:
        lines.append(("Missing AUR:", *sorted(request.aur)))
    return lines


def packages(plan, installed, backend, index=None):
    """Translate, filter and split the plan's packages for one backend.

    Packages a distro doesn't have are skipped and reported, never fatal.
    """
    official, skipped = set(), set()
    for package in plan.packages:
        name = backend.name_for(package, plan.package_names)
        if name is None:
            skipped.add(f"{package} (none on {backend.keys[0]})")
        elif name in installed:
            continue
        elif index is not None and name not in index:
            skipped.add(f"{name} (not in {backend.name} index)")
        else:
            official.add(name)
    official -= installed
    aur, build_yay = set(), False
    for (owner, source), names in plan.extra.items():
        if owner != backend.name:
            skipped.update(f"{n} ({owner} {source} only)" for n in names)
    if backend.name == "pacman":
        aur = plan.extra.get(("pacman", "aur"), set()) - installed
        build_yay = bool(aur and not shutil.which("yay"))
        if aur:
            official.update({"git", "base-devel"} - installed)
    return Packages(official, aur, build_yay, skipped)


def parse_extra(text, path="extra-packages.txt"):
    """One package per line, # comments. "aur:name" is an AUR package (pacman only).

    Returns (common names, {(backend, source): names}) in the same shape modules use.
    """
    plain, extra = set(), {}
    for number, line in enumerate(text.splitlines(), 1):
        line = line.split("#", 1)[0].strip()
        if not line:
            continue
        source, _, name = line.rpartition(":")
        if source not in ("", "aur") or not re.fullmatch(PACKAGE, name):
            raise ValueError(f"{path}:{number}: not a package name: {line}")
        if source:
            extra.setdefault(("pacman", source), set()).add(name)
        else:
            plain.add(name)
    return plain, extra


def install_yay():
    with tempfile.TemporaryDirectory(prefix="dotfiles-yay-") as tmp:
        source = Path(tmp) / "yay-bin"
        run("git", "clone", "--depth", "1", YAY, source)
        run("git", "--no-pager", "show", "--format=short", "HEAD", cwd=source)
        if input("Build and install this AUR recipe as your user? [y/N] ").strip().lower() != "y":
            raise SystemExit("Cancelled before makepkg.")
        run("makepkg", "-si", cwd=source)


def install(request, backend):
    backend.install(request.official)
    if request.build_yay:
        install_yay()
    if request.aur:
        run("yay", "-S", "--needed", *sorted(request.aur))
