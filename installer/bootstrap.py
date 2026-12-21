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
import progress
from catalog import PACKAGE

YAY = "https://aur.archlinux.org/yay-bin.git"


@dataclass(frozen=True)
class Backend:
    name: str
    ids: tuple
    installed_cmd: tuple
    index_cmd: tuple
    install_cmd: tuple
    # Answers the package manager's own prompt: you already confirmed this exact list.
    yes_flag: str = ""
    # os-release ID, then ID_LIKE entries, then the backend name: lookup order for name maps.
    keys: tuple = ()

    def installed(self, timeout=None):
        lines = subprocess.check_output(self.installed_cmd, text=True, timeout=timeout).splitlines()
        if self.name == "apt":
            # dpkg keeps removed-but-configured packages; only "ii" means installed.
            return {line.split()[1] for line in lines if line.startswith("ii ")}
        return set(lines)

    def index(self, cache_only=False):
        """Installable names, or None when the index can't be read (then nothing is skipped)."""
        try:
            cmd = self.index_cmd
            if cache_only and self.name == "dnf":
                cmd = ("dnf", "--cacheonly", *cmd[1:])
            proc = subprocess.run(cmd, capture_output=True, text=True, timeout=15 if cache_only else 300)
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
        if not packages:
            return
        flags = [self.yes_flag]
        if self.name == "apt":
            flags += ["-o", "APT::Status-Fd=1"]
        parse = {"pacman": progress.parse_pacman, "apt": progress.parse_apt, "dnf": progress.parse_dnf}.get(self.name, progress.parse_lines)
        step = progress.current.step
        if step:
            step.want(packages)
        run(*self.install_cmd, *flags, *sorted(packages), parse=parse)
        if step:
            # A request met under another name (a provides) never shows by name; success means all in.
            step.count(len(step.wanted), len(step.wanted))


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

    @property
    def helper(self):
        """An AUR helper has to be built first."""
        return self.build_yay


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


def installable(backend, package, names, installed, index):
    """Whether a common package name can be had here: mapped, and installed or in the index."""
    name = backend.name_for(package, names)
    return name is not None and (name in installed or index is None or name in index)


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
        if shutil.which("yay"):
            aur.discard("yay-bin")  # any yay will do; don't swap a source build for the binary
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


def review_helper(tmp):
    """Fetch the yay-bin recipe and show it; nothing is built until you say yes."""
    source = Path(tmp) / "yay-bin"
    subprocess.run(["git", "clone", "--quiet", "--depth", "1", YAY, str(source)], check=True)
    subprocess.run(["git", "--no-pager", "show", "--format=short", "HEAD"], cwd=source, check=True)
    if input("Build and install this AUR recipe as your user? [y/N] ").strip().lower() != "y":
        raise SystemExit("Cancelled before makepkg.")
    return source


def build_helper(source=None):
    """Build yay-bin from a reviewed recipe (or fetch and review it now)."""
    if source is None:
        with tempfile.TemporaryDirectory(prefix="dotfiles-yay-") as tmp:
            build_helper(review_helper(tmp))
        return
    flags = ["--noconfirm"]
    run("makepkg", "-si", *flags, cwd=source, parse=progress.parse_lines)


def install_aur(names):
    # These were listed in the plan you confirmed, so yay's review menus are skipped.
    flags = ["--noconfirm", "--answerclean", "None", "--answerdiff", "None", "--answeredit", "None"]
    run("yay", "-S", "--needed", *flags, *sorted(names), parse=progress.parse_lines)


def install(request, backend):
    backend.install(request.official)
    if request.build_yay:
        build_helper()
    if request.aur:
        install_aur(request.aur)
