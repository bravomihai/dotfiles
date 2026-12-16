"""Plan optional Arch prerequisites separately from executing them."""
from dataclasses import dataclass
from pathlib import Path
import shutil
import subprocess
import tempfile

from apply import run

OPENAI = "https://persistent.oaistatic.com/codex-app-prod/linux/install-arch.sh"
YAY = "https://aur.archlinux.org/yay-bin.git"


@dataclass
class Packages:
    official: set
    aur: set
    build_yay: bool
    setup_chatgpt: bool


def packages(plan, installed):
    official = plan.packages - installed
    aur = plan.aur - installed
    build_yay = bool(aur and not shutil.which("yay"))
    if aur:
        official.update({"git", "base-devel"} - installed)
    setup = False
    if "chatgpt-bin" in official:
        query = subprocess.run(["pacman", "-Si", "chatgpt-bin"], capture_output=True, text=True)
        if query.returncode:
            # Never run the third-party setup path for a broken local pacman DB.
            repos = subprocess.check_output(["pacman-conf", "--repo-list"], text=True).split()
            if "openai-chatgpt" in repos:
                raise ValueError("OpenAI repository already configured. Run sudo pacman -Syu and retry.")
            setup = True
            official.remove("chatgpt-bin")
            official.update({"curl"} - installed)
    return Packages(official, aur, build_yay, setup)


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


def install(request):
    if request.official:
        run("sudo", "pacman", "-Syu", "--needed", *sorted(request.official))
    if request.setup_chatgpt:
        install_chatgpt()
    if request.build_yay:
        install_yay()
    if request.aur:
        run("yay", "-S", "--needed", *sorted(request.aur))
