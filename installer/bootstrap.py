"""Package backends. The only installer module that knows package managers.

Each backend is a peer: detect it from /etc/os-release, ask it what is
installed and installable, translate common package names, install.
"""
from dataclasses import dataclass, field
from pathlib import Path
import os
import platform
import shutil
import subprocess
import tempfile

from apply import run

OPENAI = "https://persistent.oaistatic.com/codex-app-prod/linux/install-arch.sh"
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
        return set(proc.stdout.split()) or None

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
    setup_chatgpt: bool
    skipped: set = field(default_factory=set)

    @property
    def pending(self):
        return bool(self.official or self.aur or self.setup_chatgpt)


def describe(request, backend):
    """Plan summary lines for the package part of a run."""
    lines = []
    if request.official:
        lines.append((f"Missing packages ({' '.join(backend.install_cmd[1:])}):", *sorted(request.official)))
    if request.skipped:
        lines.append(("Skipped packages:", *sorted(request.skipped)))
    if request.setup_chatgpt:
        lines.append(("OpenAI repository + chatgpt-bin (sudo, full upgrade):", OPENAI))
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
    setup = False
    for package in plan.packages:
        name = backend.name_for(package, plan.package_names)
        if name is None:
            skipped.add(f"{package} (none on {backend.keys[0]})")
        elif name in installed:
            continue
        elif backend.name == "pacman" and name == "chatgpt-bin":
            setup = _chatgpt_needs_setup()
            official.add("curl" if setup else name)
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
    return Packages(official, aur, build_yay, setup, skipped)


def _chatgpt_needs_setup():
    if not subprocess.run(["pacman", "-Si", "chatgpt-bin"], capture_output=True, text=True).returncode:
        return False
    # Never run the third-party setup path for a broken local pacman DB.
    repos = subprocess.check_output(["pacman-conf", "--repo-list"], text=True).split()
    if "openai-chatgpt" in repos:
        raise ValueError("OpenAI repository already configured. Run sudo pacman -Syu and retry.")
    return True


def install_yay():
    with tempfile.TemporaryDirectory(prefix="dotfiles-yay-") as tmp:
        source = Path(tmp) / "yay-bin"
        run("git", "clone", "--depth", "1", YAY, source)
        run("git", "--no-pager", "show", "--format=short", "HEAD", cwd=source)
        if input("Build and install this AUR recipe as your user? [y/N] ").strip().lower() != "y":
            raise SystemExit("Cancelled before makepkg.")
        run("makepkg", "-si", cwd=source)


def install_chatgpt():
    with tempfile.TemporaryDirectory(prefix="dotfiles-openai-") as tmp:
        script = Path(tmp) / "install-arch.sh"
        run("curl", "--proto", "=https", "--proto-redir", "=https", "--tlsv1.2",
            "-fsSL", "-o", script, OPENAI)
        print(f"Review the OpenAI script at {script}")
        if input("Run it with sudo and perform a full system upgrade? [y/N] ").strip().lower() != "y":
            raise SystemExit("Cancelled before OpenAI setup.")
        run("sudo", "bash", script, cwd=tmp)
        run("pacman", "-Q", "chatgpt-bin")


def install(request, backend):
    backend.install(request.official)
    if request.setup_chatgpt:
        install_chatgpt()
    if request.build_yay:
        install_yay()
    if request.aur:
        run("yay", "-S", "--needed", *sorted(request.aur))
